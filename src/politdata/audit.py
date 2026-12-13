"""Independent end-to-end sample audit against the live PolitData API.

Deliberately shares no code with ingest, selection or normalization: a fresh
random sample of organizations is downloaded with plain ``requests``, the
report for every period is chosen with the documented rule (signed reports
only; the latest signed one when there are several), the rows of every section
are counted straight from the JSON, and the counts are compared with the
workbooks that are about to be published.

A mismatch is reported as a QA warning, not a blocker: the source can change
between the ingest and the audit.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
import random
import threading
import time

import pandas as pd
import requests

API = "https://politdata.nazk.gov.ua/api/v2"

# workbook -> path of the list inside a report detail's "results"
SECTION_FILES = {
    "02_properties__intangible.xlsx": ("properties", "property_intangible_asset"),
    "03_properties__movable.xlsx": ("properties", "property_movable"),
    "04_properties__property_moneys.xlsx": ("properties", "property_moneys"),
    "05_properties__realty.xlsx": ("properties", "property_object"),
    "06_properties__paper.xlsx": ("properties", "property_paper"),
    "07_properties__transport.xlsx": ("properties", "property_transport"),
    "16_obligations__obligations.xlsx": ("obligations",),
}
# Payments can be reclassified between payment workbooks, so they are
# compared as one total per report.
PAYMENT_FILES = tuple(
    f"{number}_payments__{name}.xlsx"
    for number, name in (
        ("08", "other_contributions"), ("09", "monetary_contributions"), ("10", "state_funding"),
        ("11", "other_incomes"), ("12", "budget_expenses"), ("13", "outgoing_expenses"),
        ("14", "return_expenses"), ("15", "transfer_expenses"),
    )
)
REPORTS_FILE = "01_party_information.xlsx"
KEY = ["organization_code", "report_year", "report_period"]


class _Client:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers["User-Agent"] = "politdata-pipeline-audit"

    def call(self, method, path, body=None):
        for attempt in range(5):
            try:
                response = self.session.request(method, API + path, json=body, timeout=120)
                if response.status_code < 500 and response.status_code != 429:
                    response.raise_for_status()
                    return response.json()
            except (requests.ConnectionError, requests.Timeout):
                self.session = requests.Session()
            time.sleep(2 * (attempt + 1))
        raise RuntimeError(f"Audit request failed: {method} {path}")

    def listing(self, path, order_by):
        rows, page = [], 1
        while True:
            results = self.call(
                "POST", path,
                {"filters": {}, "order": {order_by: "asc"}, "pager": {"page": page, "size": 100}},
            )["results"]
            rows += results["list"]
            if not results["list"] or page * 100 >= (results.get("count") or 0):
                return rows
            page += 1


def _period(quarter) -> str:
    return "annual" if quarter == 5 else f"Q{quarter}"


def _length(value) -> int:
    if isinstance(value, list):
        return len(value)
    return 0


def expected_rows(client: _Client, organization: dict) -> dict:
    """{(code, year, period): Counter(workbook -> rows)} for one organization."""

    reports = client.listing(f"/party/{organization['id']}/reports", "created_date")
    chosen = {}
    for report in reports:
        if not report.get("signed_date"):
            continue
        period = (report["year"], _period(report["quarter"]))
        if period not in chosen or str(report["signed_date"]) > str(chosen[period]["signed_date"]):
            chosen[period] = report
    expected = {}
    for (year, period), report in chosen.items():
        detail = client.call("GET", f"/party/report/{report['id']}")["results"]
        counts = Counter({REPORTS_FILE: 1})
        for workbook, path in SECTION_FILES.items():
            value = detail
            for part in path:
                value = (value or {}).get(part) if isinstance(value, dict) else None
            counts[workbook] = _length(value)
        payment_info = detail.get("payment_info") or {}
        counts["payments"] = sum(
            _length(rows)
            for direction in ("incoming", "outgoing")
            for rows in (payment_info.get(direction) or {}).values()
        )
        expected[(str(organization["code"]), int(year), period)] = counts
    return expected


def _published_counts(outputs_dir: Path, codes: set[str]) -> dict:
    published = defaultdict(Counter)
    for workbook in (REPORTS_FILE, *SECTION_FILES, *PAYMENT_FILES):
        frame = pd.read_excel(outputs_dir / workbook, usecols=KEY, dtype={"organization_code": str})
        frame = frame[frame["organization_code"].isin(codes)]
        target = "payments" if workbook in PAYMENT_FILES else workbook
        for key, rows in frame.groupby(KEY).size().items():
            published[(key[0], int(key[1]), key[2])][target] += int(rows)
    return published


def run_audit(outputs_dir, *, sample: int = 200, seed: str | None = None, workers: int = 4) -> dict:
    client = _Client()
    seed = seed or date.today().isoformat()
    parties = client.listing("/parties", "created_at")
    organizations = [
        {"id": item["id"], "code": item.get("code")}
        for party in parties
        for item in [party, *(party.get("regional_offices") or [])]
        if item.get("code")
    ]
    chosen = random.Random(seed).sample(organizations, min(sample, len(organizations)))

    local = threading.local()

    def audit_one(organization):
        if not hasattr(local, "client"):
            local.client = _Client()
        return expected_rows(local.client, organization)

    expected = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for rows in pool.map(audit_one, chosen):
            expected.update(rows)
    published = _published_counts(Path(outputs_dir), {str(item["code"]) for item in chosen})

    mismatches = []
    for key in sorted(set(expected) | set(published), key=str):
        want, have = expected.get(key, Counter()), published.get(key, Counter())
        for workbook in sorted(set(want) | set(have)):
            if want[workbook] != have[workbook]:
                mismatches.append({
                    "organization_code": key[0], "report_year": key[1], "report_period": key[2],
                    "workbook": workbook, "expected": want[workbook], "published": have[workbook],
                })
    return {
        "seed": seed,
        "organizations_sampled": len(chosen),
        "reports_checked": len(expected),
        "rows_expected": sum(sum(item.values()) for item in expected.values()),
        "mismatches": len(mismatches),
        "mismatch_examples": mismatches[:50],
    }
