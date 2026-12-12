"""Publication gate: a build is published only if it is complete and does not
silently lose data compared with the previously published build.

Three independent checks:

1. Internal consistency: every analysed report reaches the report-level
   workbook, nothing was dropped between raw sections, normalized tables and
   the workbooks.
2. Regression against the previous published build: rows, distinct reports,
   distinct organizations and payment sums may not fall by more than
   ``max_drop`` (2 % by default) in any workbook.
3. Basic sanity: all 17 workbooks exist and are non-trivial.

The gate returns a report; the caller decides to publish only when
``report["passed"]`` is true.
"""

from __future__ import annotations

from .analytical_excel import PAYMENT_OUTPUTS, REPORT_OUTPUTS

PARTY_INFORMATION = "01_party_information.xlsx"
REPORTING_HISTORY = "17_organizations__reporting_history.xlsx"
EXPECTED_WORKBOOKS = {
    PARTY_INFORMATION,
    REPORTING_HISTORY,
    *(f"{number}_{group}__{section}.xlsx" for number, group, section in REPORT_OUTPUTS),
    *(f"{number}_payments__{name}.xlsx" for number, name in PAYMENT_OUTPUTS),
}
# workbook -> normalized table it is built from (one row in, one row out)
SECTION_WORKBOOKS = {
    f"{number}_{group}__{section}.xlsx": f"{group}/{section}"
    for number, group, section in REPORT_OUTPUTS
}
# Workbooks whose size legitimately does not track the data volume.
EMPTY_ALLOWED = {"06_properties__paper.xlsx"}
METRICS = ("rows", "reports", "organizations", "payment_amount_sum")


def check_consistency(summary: dict) -> list[str]:
    errors = []
    workbooks = summary["workbooks"]
    missing = EXPECTED_WORKBOOKS - set(workbooks)
    if missing:
        errors.append(f"Missing workbooks: {sorted(missing)}")
    for name, item in workbooks.items():
        if item.get("rows", 0) == 0 and name not in EMPTY_ALLOWED:
            errors.append(f"{name} is empty")

    analysed = summary["analysed_reports"]
    party = workbooks.get(PARTY_INFORMATION, {})
    if party.get("rows") != analysed:
        errors.append(
            f"{PARTY_INFORMATION} has {party.get('rows')} rows for {analysed} analysed reports"
        )

    normalized = summary["normalized_rows"]
    raw = summary["raw_section_rows"]
    for table, raw_rows in raw.items():
        if normalized.get(table, 0) != raw_rows:
            errors.append(
                f"{table}: {raw_rows} rows in raw reports but {normalized.get(table, 0)} normalized"
            )
    for workbook, table in SECTION_WORKBOOKS.items():
        if workbook in workbooks and table in normalized:
            if workbooks[workbook]["rows"] != normalized[table]:
                errors.append(
                    f"{workbook}: {workbooks[workbook]['rows']} rows but {normalized[table]} in {table}"
                )
    payment_tables = [table for table in normalized if table.startswith("payments/")]
    normalized_payments = sum(normalized[table] for table in payment_tables)
    workbook_payments = sum(
        workbooks.get(f"{number}_payments__{name}.xlsx", {}).get("rows", 0)
        for number, name in PAYMENT_OUTPUTS
    )
    if workbook_payments != normalized_payments:
        errors.append(
            f"Payment workbooks hold {workbook_payments} rows, normalized payments {normalized_payments}"
        )
    return errors


def warnings_for(summary: dict) -> list[str]:
    warnings = []
    if summary.get("invalid_overrides"):
        warnings.append(
            "Manual analysis overrides no longer apply (official selection used instead): "
            f"{summary['invalid_overrides']}"
        )
    if summary.get("payment_identity_mismatches"):
        warnings.append(f"Payment reference identity mismatches: {summary['payment_identity_mismatches']}")
    return warnings


def check_regression(summary: dict, previous: dict | None, *, max_drop: float) -> list[str]:
    if not previous:
        return []
    errors = []

    def compare(label, new, old):
        if old is None or new is None or old <= 0:
            return
        if new < old * (1 - max_drop):
            errors.append(f"{label}: {old} -> {new} ({(new - old) / old:+.1%})")

    compare("analysed_reports", summary.get("analysed_reports"), previous.get("analysed_reports"))
    compare("organizations", summary.get("organizations"), previous.get("organizations"))
    for name, old in previous.get("workbooks", {}).items():
        new = summary["workbooks"].get(name)
        if new is None:
            errors.append(f"{name} disappeared")
            continue
        for metric in METRICS:
            compare(f"{name} {metric}", new.get(metric), old.get(metric))
    return errors


def evaluate(summary: dict, previous: dict | None, *, max_drop: float = 0.02) -> dict:
    consistency = check_consistency(summary)
    regression = check_regression(summary, previous, max_drop=max_drop)
    return {
        "passed": not consistency and not regression,
        "consistency_errors": consistency,
        "regression_errors": regression,
        "warnings": warnings_for(summary),
        "compared_with": (previous or {}).get("release_tag"),
        "max_drop": max_drop,
    }
