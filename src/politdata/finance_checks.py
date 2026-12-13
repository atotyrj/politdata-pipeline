"""Financial consistency of the analysed reports (QA warnings, never blockers).

These checks look for gaps and double counting from the money side, which
row counts cannot see:

* continuity - an account's closing balance in one quarter equals its opening
  balance in the next quarter;
* account identity - opening + income - spent = closing within one report;
* payments vs accounts - the payments listed in a report add up to the income
  and spending its accounts declare.

Breaks are expected in real filings (errors in the reports themselves), so the
result is a rate plus the largest examples; the QA gate compares the rates
with the previous release and warns when they jump.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

TOLERANCE = 1.0  # UAH
INCOMING_MONEY = (
    "monetary_contributions",
    "state_funding",
    "other_incomes",
)  # other_contributions are in kind and never pass through an account
OUTGOING_MONEY = (
    "budget_expenses",
    "outgoing_expenses",
    "return_expenses",
    "transfer_expenses",
)


def _number(series):
    return pd.to_numeric(series, errors="coerce")


def _examples(frame: pd.DataFrame, column: str, limit: int = 10) -> list[dict]:
    top = frame.reindex(frame[column].abs().sort_values(ascending=False).index).head(limit)
    return top.astype(object).where(top.notna(), None).to_dict("records")


def _moneys(normalized_root: Path, quarterly_reports: set[str]) -> pd.DataFrame:
    frame = pd.read_parquet(
        normalized_root / "properties/property_moneys.parquet",
        columns=[
            "source_report_id", "organization_id", "report_year", "report_quarter",
            "party_account_iban", "source__account_number",
            "source__begin_period_balance", "source__end_period_balance",
            "source__report_period_income", "source__report_period_used_funds",
        ],
    )
    frame = frame[frame["source_report_id"].isin(quarterly_reports)].copy()
    frame["account"] = frame["party_account_iban"].fillna(frame["source__account_number"]).astype(str).str.strip()
    for name in ("begin", "end"):
        frame[name] = _number(frame[f"source__{name}_period_balance"])
    frame["income"] = _number(frame["source__report_period_income"])
    frame["spent"] = _number(frame["source__report_period_used_funds"])
    return frame


def balance_continuity(moneys: pd.DataFrame) -> dict:
    per_report = (
        moneys.groupby(["organization_id", "account", "report_year", "report_quarter"], as_index=False)
        .agg(begin=("begin", "sum"), end=("end", "sum"))
    )
    per_report["index"] = per_report["report_year"].astype(int) * 4 + per_report["report_quarter"].astype(int) - 1
    following = per_report.rename(columns={"begin": "next_begin", "index": "next_index"})[
        ["organization_id", "account", "next_index", "next_begin"]
    ]
    per_report["next_index"] = per_report["index"] + 1
    pairs = per_report.merge(following, on=["organization_id", "account", "next_index"])
    pairs["difference"] = pairs["next_begin"] - pairs["end"]
    breaks = pairs[pairs["difference"].abs() > TOLERANCE]
    return {
        "pairs_checked": int(len(pairs)),
        "breaks": int(len(breaks)),
        "break_rate": round(len(breaks) / len(pairs), 4) if len(pairs) else 0.0,
        "examples": _examples(
            breaks[["organization_id", "account", "report_year", "report_quarter", "end", "next_begin", "difference"]],
            "difference",
        ),
    }


def account_identity(moneys: pd.DataFrame) -> dict:
    rows = moneys.dropna(subset=["begin", "end", "income", "spent"]).copy()
    rows["difference"] = rows["begin"] + rows["income"] - rows["spent"] - rows["end"]
    breaks = rows[rows["difference"].abs() > TOLERANCE]
    return {
        "rows_checked": int(len(rows)),
        "breaks": int(len(breaks)),
        "break_rate": round(len(breaks) / len(rows), 4) if len(rows) else 0.0,
        "examples": _examples(
            breaks[["source_report_id", "organization_id", "account", "report_year", "report_quarter",
                    "begin", "income", "spent", "end", "difference"]],
            "difference",
        ),
    }


def payments_vs_accounts(normalized_root: Path, moneys: pd.DataFrame) -> dict:
    def payment_totals(names):
        parts = [
            pd.read_parquet(normalized_root / f"payments/{name}.parquet", columns=["source_report_id", "payment_amount"])
            for name in names
        ]
        frame = pd.concat(parts, ignore_index=True)
        frame["payment_amount"] = _number(frame["payment_amount"])
        return frame.groupby("source_report_id")["payment_amount"].sum()

    accounts = moneys.groupby("source_report_id").agg(income=("income", "sum"), spent=("spent", "sum"))
    result = {}
    for label, names, column in (
        ("incoming", INCOMING_MONEY, "income"),
        ("outgoing", OUTGOING_MONEY, "spent"),
    ):
        payments = payment_totals(names).rename("payments")
        joined = accounts[[column]].join(payments, how="left").fillna({"payments": 0.0})
        joined = joined[(joined[column].abs() > TOLERANCE) | (joined["payments"].abs() > TOLERANCE)]
        joined["difference"] = joined["payments"] - joined[column]
        relative = joined["difference"].abs() / joined[[column, "payments"]].abs().max(axis=1)
        breaks = joined[(joined["difference"].abs() > TOLERANCE) & (relative > 0.01)]
        result[label] = {
            "reports_checked": int(len(joined)),
            "breaks": int(len(breaks)),
            "break_rate": round(len(breaks) / len(joined), 4) if len(joined) else 0.0,
            "examples": _examples(
                breaks.reset_index().rename(columns={column: "accounts"}), "difference"
            ),
        }
    return result


def run_finance_checks(normalized_root, instances: pd.DataFrame) -> dict:
    normalized_root = Path(normalized_root)
    quarterly = set(instances.loc[instances["period_type"] == "quarterly", "report_id"].astype(str))
    moneys = _moneys(normalized_root, quarterly)
    return {
        "balance_continuity": balance_continuity(moneys),
        "account_identity": account_identity(moneys),
        "payments_vs_accounts": payments_vs_accounts(normalized_root, moneys),
    }
