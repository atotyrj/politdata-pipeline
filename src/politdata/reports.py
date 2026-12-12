"""Report-list records -> report manifest rows, with period flags."""

from datetime import datetime, timezone

import pandas as pd

def classify_period_type(
    quarter
):
    """
    Interpret PolitData quarter codes.

    Source value is preserved separately.

    1-4 = quarterly
    5   = annual
    """

    if quarter in {
        1,
        2,
        3,
        4,
    }:
        return "quarterly"

    if quarter == 5:
        return "annual"

    if quarter is None:
        return "missing"

    return "other"


def reports_to_manifest(
    organization_row,
    reports,
    discovered_at_utc=None,
):
    """
    Convert report-list records into lightweight
    report-manifest rows.
    """

    if discovered_at_utc is None:

        discovered_at_utc = (
            datetime.now(
                timezone.utc
            ).isoformat()
        )

    rows = []

    organization_id = (
        organization_row[
            "organization_id"
        ]
    )

    root_party_id = (
        organization_row[
            "root_party_id"
        ]
    )

    entity_type = (
        organization_row[
            "entity_type"
        ]
    )

    for report in reports:

        public_summary = (
            report.get(
                "public_summary"
            )
            or {}
        )

        rows.append({
            "report_id":
                report.get("id"),

            "organization_id":
                organization_id,

            "root_party_id":
                root_party_id,

            "entity_type":
                entity_type,

            "source_party_id":
                report.get(
                    "party_id"
                ),

            "party_id_matches_organization":
                (
                    report.get(
                        "party_id"
                    )
                    == organization_id
                ),

            "is_party_office":
                report.get(
                    "is_party_office"
                ),

            "schema_version":
                report.get(
                    "schema_version"
                ),

            "report_type":
                report.get(
                    "report_type"
                ),

            "year":
                report.get(
                    "year"
                ),

            # Original PolitData value.
            "quarter":
                report.get(
                    "quarter"
                ),

            # Derived interpretation.
            "period_type":
                classify_period_type(
                    report.get(
                        "quarter"
                    )
                ),

            "signed_date":
                report.get(
                    "signed_date"
                ),

            "created_date":
                report.get(
                    "created_date"
                ),

            "signatory_id":
                report.get(
                    "signatory_id"
                ),

            "special_status":
                report.get(
                    "special_status"
                ),

            "public_summary_version":
                public_summary.get(
                    "v"
                ),

            "public_summary_generated_at":
                public_summary.get(
                    "generated_at"
                ),

            "discovered_at_utc":
                discovered_at_utc,
        })

    return pd.DataFrame(
        rows
    )


def add_periodicity_flags(
    reports_df,
):
    """
    Add organization-year periodicity diagnostics.

    Annual-preference rule:

    If an annual report exists for an organization-year,
    quarterly reports from that organization-year are
    excluded from annualized aggregation.

    Nothing is physically deleted.
    """

    df = reports_df.copy()

    if df.empty:
        return df

    periodicity = (
        df.groupby(
            [
                "organization_id",
                "year",
            ],
            dropna=False,
        )
        .agg(
            has_annual_report=(
                "period_type",
                lambda x:
                    (
                        x
                        == "annual"
                    ).any(),
            ),

            has_quarterly_reports=(
                "period_type",
                lambda x:
                    (
                        x
                        == "quarterly"
                    ).any(),
            ),

            annual_report_count=(
                "period_type",
                lambda x:
                    (
                        x
                        == "annual"
                    ).sum(),
            ),

            quarterly_report_count=(
                "period_type",
                lambda x:
                    (
                        x
                        == "quarterly"
                    ).sum(),
            ),

            report_count=(
                "report_id",
                "count",
            ),
        )
        .reset_index()
    )

    periodicity[
        "has_mixed_periodicity"
    ] = (
        periodicity[
            "has_annual_report"
        ]
        &
        periodicity[
            "has_quarterly_reports"
        ]
    )

    df = df.merge(
        periodicity,
        on=[
            "organization_id",
            "year",
        ],
        how="left",
    )

    df[
        "include_by_annual_preference"
    ] = False

    annual_exists = (
        df[
            "has_annual_report"
        ]
    )

    # Annual exists -> prefer annual.
    df.loc[
        annual_exists
        &
        (
            df[
                "period_type"
            ]
            == "annual"
        ),
        "include_by_annual_preference",
    ] = True

    # No annual -> retain quarterlies.
    df.loc[
        (~annual_exists)
        &
        (
            df[
                "period_type"
            ]
            == "quarterly"
        ),
        "include_by_annual_preference",
    ] = True

    return df
