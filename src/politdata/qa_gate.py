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


FINANCE_LABELS = {
    "balance_continuity": "closing balance differs from the next quarter's opening balance",
    "account_identity": "opening + income - spent differs from closing balance",
    "payments_vs_accounts.incoming": "listed incoming payments differ from account income",
    "payments_vs_accounts.outgoing": "listed outgoing payments differ from account spending",
}
FINANCE_JUMP = 0.02  # absolute increase of a break rate that deserves a warning


def _finance_rates(checks: dict | None) -> dict:
    if not checks:
        return {}
    rates = {
        "balance_continuity": checks["balance_continuity"],
        "account_identity": checks["account_identity"],
        "payments_vs_accounts.incoming": checks["payments_vs_accounts"]["incoming"],
        "payments_vs_accounts.outgoing": checks["payments_vs_accounts"]["outgoing"],
    }
    return {name: item for name, item in rates.items()}


def finance_warnings(checks: dict | None, previous: dict | None) -> list[str]:
    current, before = _finance_rates(checks), _finance_rates(previous)
    warnings = []
    for name, item in current.items():
        old = before.get(name)
        if old is not None and item["break_rate"] > old["break_rate"] + FINANCE_JUMP:
            warnings.append(
                f"Finance: {FINANCE_LABELS[name]} - break rate rose from "
                f"{old['break_rate']:.1%} to {item['break_rate']:.1%} ({item['breaks']} cases)"
            )
    return warnings


def audit_warnings(audit: dict | None) -> list[str]:
    if audit is None:
        return ["Independent sample audit did not run"]
    if audit.get("error"):
        return [f"Independent sample audit failed: {audit['error']}"]
    if not audit["mismatches"]:
        return []
    examples = "; ".join(
        f"{item['organization_code']} {item['report_year']} {item['report_period']} {item['workbook']}: "
        f"API {item['expected']} vs published {item['published']}"
        for item in audit["mismatch_examples"][:5]
    )
    return [
        f"Independent sample audit: {audit['mismatches']} mismatches in {audit['reports_checked']} "
        f"reports of {audit['organizations_sampled']} organizations, e.g. {examples}"
    ]


def warnings_for(summary: dict, previous_finance: dict | None = None) -> list[str]:
    warnings = []
    if summary.get("invalid_overrides"):
        warnings.append(
            "Manual analysis overrides no longer apply (official selection used instead): "
            f"{summary['invalid_overrides']}"
        )
    source = summary.get("source_discrepancies") or {}
    mismatches = source.get("report_list_count_mismatches") or []
    if mismatches:
        missing = sum(item["declared_reports"] - item["listed_reports"] for item in mismatches)
        names = ", ".join(f"{item['organization_name']} ({item['organization_code']})" for item in mismatches[:10])
        warnings.append(
            f"API declares {missing} more reports than it lists for {len(mismatches)} organizations "
            f"(not retrievable from the source): {names}"
        )
    unsigned = source.get("unsigned_only_periods") or []
    if unsigned:
        periods = ", ".join(
            f"{item.get('organization_name') or item['organization_id']} ({item.get('organization_code')}) "
            f"{item['year']} Q{item['quarter']}"
            for item in unsigned[:10]
        )
        warnings.append(f"{len(unsigned)} periods have only unsigned reports and are not analysed: {periods}")
    warnings += finance_warnings(summary.get("finance_checks"), previous_finance)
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


def evaluate(summary: dict, previous: dict | None, *, max_drop: float = 0.02, audit=False) -> dict:
    """``audit``: the audit report dict, None if it did not run, False to skip."""

    consistency = check_consistency(summary)
    regression = check_regression(summary, previous, max_drop=max_drop)
    warnings = warnings_for(summary, (previous or {}).get("finance_checks"))
    if audit is not False:
        warnings += audit_warnings(audit)
    return {
        "passed": not consistency and not regression,
        "consistency_errors": consistency,
        "regression_errors": regression,
        "warnings": warnings,
        "finance": {name: item["break_rate"] for name, item in _finance_rates(summary.get("finance_checks")).items()},
        "audit": None if not audit else {k: v for k, v in audit.items() if k != "mismatch_examples"},
        "compared_with": (previous or {}).get("release_tag"),
        "max_drop": max_drop,
    }
