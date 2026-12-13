from collections import Counter

import pandas as pd

from politdata import audit
from politdata.finance_checks import account_identity, balance_continuity
from politdata.qa_gate import audit_warnings, finance_warnings
from politdata.source import Source


# -- source paging ------------------------------------------------------------

class _PagedSource(Source):
    """Declares 250 rows but hides some of them, like PolitData does."""

    def __init__(self, pages):
        super().__init__(attempts=1)
        self.pages = pages
        self.requests = []

    def _request(self, method, path, *, json_body=None):
        page = json_body["pager"]["page"]
        self.requests.append(json_body)
        rows = self.pages.get(page, [])
        return {"results": {"count": 250, "list": rows}}


def test_short_page_does_not_end_the_listing():
    pages = {
        1: [{"id": f"a{i}"} for i in range(97)],  # 3 hidden rows on page 1
        2: [{"id": f"b{i}"} for i in range(100)],
        3: [{"id": f"c{i}"} for i in range(50)],
    }
    source = _PagedSource(pages)
    snapshot = source.report_list("org-1")
    assert len(snapshot["reports"]) == 247
    assert snapshot["fetch_metadata"]["count_mismatch"] is True
    assert all(body["order"] == {"created_date": "asc"} for body in source.requests)


# -- finance checks -----------------------------------------------------------

def _moneys(rows):
    return pd.DataFrame(rows, columns=[
        "source_report_id", "organization_id", "account", "report_year", "report_quarter",
        "begin", "end", "income", "spent",
    ])


def test_balance_continuity_finds_a_break_between_quarters():
    moneys = _moneys([
        ("r1", "o", "UA1", 2025, 1, 0, 100, 100, 0),
        ("r2", "o", "UA1", 2025, 2, 100, 150, 50, 0),
        ("r3", "o", "UA1", 2025, 3, 999, 999, 0, 0),  # opening should be 150
        ("r4", "o", "UA1", 2026, 1, 0, 0, 0, 0),  # not consecutive with 2025 Q3
    ])
    result = balance_continuity(moneys)
    assert result["pairs_checked"] == 2
    assert result["breaks"] == 1
    assert result["examples"][0]["difference"] == 849


def test_account_identity():
    moneys = _moneys([
        ("r1", "o", "UA1", 2025, 1, 10, 60, 100, 50),
        ("r2", "o", "UA1", 2025, 2, 60, 70, 100, 50),  # 60+100-50 = 110, not 70
    ])
    result = account_identity(moneys)
    assert (result["rows_checked"], result["breaks"]) == (2, 1)


def test_finance_warning_only_when_the_rate_jumps():
    def checks(rate):
        item = {"break_rate": rate, "breaks": 1}
        return {
            "balance_continuity": item, "account_identity": item,
            "payments_vs_accounts": {"incoming": item, "outgoing": item},
        }

    assert finance_warnings(checks(0.10), checks(0.09)) == []
    assert len(finance_warnings(checks(0.20), checks(0.09))) == 4
    assert finance_warnings(checks(0.20), None) == []


# -- independent audit --------------------------------------------------------

class _FakeClient:
    def __init__(self):
        self.lists = {"org": [
            {"id": "old", "year": 2025, "quarter": 1, "signed_date": "2025-04-01"},
            {"id": "new", "year": 2025, "quarter": 1, "signed_date": "2025-05-01"},
            {"id": "draft", "year": 2025, "quarter": 2, "signed_date": None},
            {"id": "year", "year": 2025, "quarter": 5, "signed_date": "2026-02-01"},
        ]}
        self.details = {
            "new": {"properties": {"property_moneys": [{}, {}]}, "obligations": [{}],
                    "payment_info": {"incoming": {"monetary_contributions": [{}, {}, {}]},
                                     "outgoing": {"outgoing_expenses": [{}]}}},
            "year": {"properties": {}, "payment_info": {}},
        }

    def listing(self, path, order_by):
        return self.lists[path.split("/")[2]]

    def call(self, method, path, body=None):
        return {"results": self.details[path.rsplit("/", 1)[1]]}


def test_audit_counts_rows_of_the_latest_signed_report_per_period():
    expected = audit.expected_rows(_FakeClient(), {"id": "org", "code": "123"})
    assert set(expected) == {("123", 2025, "Q1"), ("123", 2025, "annual")}
    q1 = expected[("123", 2025, "Q1")]
    assert q1["04_properties__property_moneys.xlsx"] == 2
    assert q1["16_obligations__obligations.xlsx"] == 1
    assert q1["payments"] == 4
    assert q1[audit.REPORTS_FILE] == 1
    assert expected[("123", 2025, "annual")]["payments"] == 0


def test_audit_warnings():
    assert audit_warnings(None) == ["Independent sample audit did not run"]
    assert audit_warnings({"mismatches": 0}) == []
    report = {
        "mismatches": 1, "reports_checked": 5, "organizations_sampled": 2,
        "mismatch_examples": [{
            "organization_code": "123", "report_year": 2025, "report_period": "Q1",
            "workbook": "payments", "expected": 4, "published": 3,
        }],
    }
    assert "API 4 vs published 3" in audit_warnings(report)[0]
