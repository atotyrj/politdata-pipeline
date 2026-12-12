from politdata.ingest import run_ingest
from politdata.rawstore import RawStore

from fake_source import FakeSource


def _ingest(path, source, **kwargs):
    store = RawStore.open(path)
    result = run_ingest(store, source=source, workers=2, **kwargs)
    return RawStore.open(path), result


def test_first_cycle_downloads_everything_and_completes(tmp_path):
    source = FakeSource()
    store, result = _ingest(tmp_path, source)

    assert result["complete"] is True
    assert store.keys("cards") == {"party-1", "office-1"}
    assert store.keys("report_lists") == {"party-1", "office-1"}
    assert store.keys("report_details") == {"report-1", "report-2"}
    assert store.state["last_complete_cycle"]["completed_at"]


def test_next_cycle_refreshes_lists_but_only_new_details(tmp_path):
    source = FakeSource()
    _ingest(tmp_path, source)
    source.add_report("report-3", "office-1", 2025, 2)
    source.calls["detail"].clear()

    store, result = _ingest(tmp_path, source)

    assert result["complete"] is True
    assert source.calls["detail"] == ["report-3"]
    assert source.calls["list"].count("party-1") == 2  # refreshed every cycle
    assert "report-3" in store.keys("report_details")


def test_changed_report_list_entry_refetches_detail(tmp_path):
    source = FakeSource()
    _ingest(tmp_path, source)
    source.reports["party-1"][0]["signed_date"] = "2025-05-05"
    source.calls["detail"].clear()

    _ingest(tmp_path, source)

    assert source.calls["detail"] == ["report-1"]


def test_failed_detail_keeps_cycle_open_and_next_run_resumes(tmp_path):
    source = FakeSource()
    source.fail_details = {"report-2"}
    store, result = _ingest(tmp_path, source)

    assert result["complete"] is False
    assert "report-1" in store.keys("report_details")
    assert not store.state.get("last_complete_cycle")

    source.fail_details = set()
    source.calls["card"].clear()
    source.calls["detail"].clear()
    store, result = _ingest(tmp_path, source)

    assert result["complete"] is True
    assert source.calls["card"] == []  # already fetched in this cycle
    assert source.calls["detail"] == ["report-2"]


def test_exhausted_budget_saves_progress_without_completing(tmp_path):
    source = FakeSource()
    store, result = _ingest(tmp_path, source, budget_minutes=0)

    assert result["complete"] is False
    assert store.get("parties", "parties") is not None
    assert store.state["cycle"]["completed_at"] is None


def test_rawstore_roundtrip(tmp_path):
    store = RawStore(tmp_path)
    store.put("cards", "a", {"results": {"id": "a", "name": "Ї"}}, fingerprint="f")
    store.save()
    reopened = RawStore.open(tmp_path)
    assert reopened.get("cards", "a").json()["results"]["name"] == "Ї"
    assert reopened.get("cards", "a").fingerprint == "f"
