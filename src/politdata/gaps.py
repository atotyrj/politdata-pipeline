"""Find reporting periods that are missing for an organization although the
rest of the picture says a report should exist.

Coverage is tracked per quarter: a quarter is covered by a quarterly report
for it or by the annual report of its year (2022-2023 were annual-only for
most parties).  Every listed report counts, signed or not, because the
question is whether the source shows a report at all.

Gap types:

* ``internal`` - the organization has reports both before and after the
  missing quarter.  Strongest signal of a report the API does not show (or
  one that was never filed).
* ``leading`` - the quarter is before the organization's first report while
  most of its party structure reported for it.
* ``party_wide`` - nobody in the party structure has a report for a quarter
  that lies between the structure's reported quarters.

Trailing gaps (reports up to some period, nothing afterwards) are ignored:
they usually mean the organization was liquidated.
"""

from __future__ import annotations

from collections import defaultdict

import pandas as pd

FIRST_YEAR = 2021
LEADING_PEER_SHARE = 0.5  # share of the structure that must have reported


def _quarter_index(year: int, quarter: int) -> int:
    return year * 4 + quarter - 1


def _label(index: int) -> tuple[int, int]:
    return index // 4, index % 4 + 1


def _coverage(reports: list[dict]) -> set[int]:
    covered = set()
    for report in reports:
        year, quarter = report.get("year"), report.get("quarter")
        if not isinstance(year, int) or year < FIRST_YEAR:
            continue
        if quarter == 5:
            covered.update(_quarter_index(year, q) for q in (1, 2, 3, 4))
        elif quarter in (1, 2, 3, 4):
            covered.add(_quarter_index(year, quarter))
    return covered


def find_reporting_gaps(store) -> pd.DataFrame:
    rows = []
    for party in store.parties():
        members = [party, *(party.get("regional_offices") or [])]
        coverage = {}
        for member in members:
            record = store.get("report_lists", member["id"])
            reports = record.json().get("reports", []) if record else []
            coverage[member["id"]] = _coverage(reports)
        reported = [member for member in members if coverage[member["id"]]]
        if not reported:
            continue
        per_quarter = defaultdict(set)
        for member in reported:
            for index in coverage[member["id"]]:
                per_quarter[index].add(member["id"])
        structure_first = min(per_quarter)
        structure_last = max(per_quarter)

        for index in range(structure_first, structure_last + 1):
            if not per_quarter.get(index):
                year, quarter = _label(index)
                rows.append({
                    "gap_type": "party_wide", "party_code": party.get("code"), "party_name": party["name"],
                    "organization_code": None, "organization_name": None, "year": year, "quarter": quarter,
                    "structure_reported": 0, "structure_expected": len(reported),
                })

        for member in reported:
            covered = coverage[member["id"]]
            first, last = min(covered), max(covered)
            for index in range(structure_first, last + 1):
                if index in covered or not per_quarter.get(index):
                    continue
                present = per_quarter[index]
                if index > first:
                    gap_type = "internal"
                else:
                    later = [m for m in reported if max(coverage[m["id"]]) >= index]
                    if len(present) < LEADING_PEER_SHARE * len(later):
                        continue
                    gap_type = "leading"
                year, quarter = _label(index)
                rows.append({
                    "gap_type": gap_type, "party_code": party.get("code"), "party_name": party["name"],
                    "organization_code": member.get("code"), "organization_name": member["name"],
                    "year": year, "quarter": quarter,
                    "structure_reported": len(present),
                    "structure_expected": len(present) + 1,
                })
    return pd.DataFrame(rows)
