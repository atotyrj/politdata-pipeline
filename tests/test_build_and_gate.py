import copy

import pytest

from politdata.build import build
from politdata.ingest import run_ingest
from politdata.qa_gate import evaluate
from politdata.rawstore import RawStore

from fake_source import FakeSource


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    root = tmp_path_factory.mktemp("pipeline")
    source = FakeSource()
    source.add_report("report-3", "office-1", 2025, 2, payments=3)
    store = RawStore.open(root / "store")
    assert run_ingest(store, source=source, workers=2)["complete"]
    return build(RawStore.open(root / "store"), root / "work")


def test_build_writes_all_17_workbooks_and_summary(built):
    names = {path.name for path in built.outputs_dir.glob("*.xlsx")}
    assert len(names) == 17
    assert (built.outputs_dir / "build_summary.json").exists()
    summary = built.summary
    assert summary["analysed_reports"] == 3
    assert summary["workbooks"]["01_party_information.xlsx"]["rows"] == 3
    monetary = summary["workbooks"]["09_payments__monetary_contributions.xlsx"]
    assert monetary["rows"] == 5  # 1 + 1 + 3 payments
    assert monetary["reports"] == 3
    assert monetary["payment_amount_sum"] == 500.0


def test_gate_passes_a_consistent_first_build(built):
    report = evaluate(built.summary, None)
    assert report["consistency_errors"] == []
    assert report["passed"] is True


def test_gate_blocks_a_silent_data_loss(built):
    # The 11 November failure: same build shape, ~93 % of payment rows gone.
    previous = copy.deepcopy(built.summary)
    shrunk = copy.deepcopy(built.summary)
    for name, item in shrunk["workbooks"].items():
        if "payments" in name:
            item["rows"] = max(1, int(item["rows"] * 0.07))
            item["reports"] = 1
    report = evaluate(shrunk, previous)
    assert report["passed"] is False
    assert any("09_payments__monetary_contributions.xlsx rows" in line for line in report["regression_errors"])


def test_gate_tolerates_small_fluctuation_and_growth(built):
    previous = copy.deepcopy(built.summary)
    grown = copy.deepcopy(built.summary)
    for item in grown["workbooks"].values():
        item["rows"] += 10
    assert evaluate(grown, previous)["regression_errors"] == []


def test_gate_detects_rows_lost_between_layers(built):
    broken = copy.deepcopy(built.summary)
    broken["workbooks"]["16_obligations__obligations.xlsx"]["rows"] -= 1
    report = evaluate(broken, None)
    assert report["passed"] is False
    assert any("16_obligations" in line for line in report["consistency_errors"])


def test_build_refuses_a_store_without_a_complete_cycle(tmp_path):
    store = RawStore.open(tmp_path / "store")
    with pytest.raises(RuntimeError, match="never completed"):
        build(store, tmp_path / "work")
