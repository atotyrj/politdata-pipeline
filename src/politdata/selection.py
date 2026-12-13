"""Which reports are analysed: organizations -> report instances -> selection.

Pure functions over the raw store; shared by ingest (to know which report
details to download) and build (to know which reports to normalize).
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib import resources
import json

import pandas as pd

from .discovery import build_organization_manifest
from .reports import add_periodicity_flags, reports_to_manifest
from .report_selection import (
    analysis_detail_manifest,
    merge_analysis_overrides,
    select_official_reports,
)


def load_overrides() -> pd.DataFrame:
    """Manual, reviewed analysis overrides kept under version control."""

    text = resources.files("politdata").joinpath("config/analysis_overrides.json").read_text(
        encoding="utf-8"
    )
    rows = json.loads(text)
    frame = pd.DataFrame(rows)
    if frame.empty:
        return frame
    frame["year"] = frame["year"].astype(int)
    frame["quarter"] = frame["quarter"].astype(int)
    frame["analysis_override"] = frame["analysis_override"].astype(bool)
    return frame


def detail_fingerprint(report: dict) -> str:
    """Fields of a report-list entry whose change requires a fresh detail."""

    return "|".join(
        str(report.get(field))
        for field in ("signed_date", "created_date", "schema_version", "special_status")
    )


@dataclass
class Selection:
    organizations: pd.DataFrame
    instances: pd.DataFrame
    profile: pd.DataFrame
    analysis: pd.DataFrame
    invalid_overrides: pd.DataFrame
    details: pd.DataFrame  # one row per analysed report, with context columns
    fingerprints: dict  # report_id -> detail_fingerprint
    missing_lists: list  # organizations without a stored report list
    source_discrepancies: dict  # what the source itself leaves out (QA warnings)


def organizations_from_store(store) -> pd.DataFrame:
    parties = store.parties()
    if not parties:
        raise RuntimeError("Raw store has no /parties snapshot.")
    record = store.get("parties", "parties")
    return build_organization_manifest(parties, discovered_at_utc=record.fetched_at)


def select_reports(store, organizations: pd.DataFrame | None = None) -> Selection:
    if organizations is None:
        organizations = organizations_from_store(store)
    frames, fingerprints, missing = [], {}, []
    count_mismatches, without_reports = [], 0
    for row in organizations.to_dict("records"):
        record = store.get("report_lists", row["organization_id"])
        if record is None:
            missing.append(row["organization_id"])
            continue
        snapshot = record.json()
        reports = snapshot.get("reports") or []
        metadata = snapshot.get("fetch_metadata") or {}
        if metadata.get("count_mismatch"):
            count_mismatches.append({
                "organization_id": row["organization_id"],
                "organization_code": row.get("code"),
                "organization_name": row.get("name"),
                "declared_reports": metadata.get("declared_count"),
                "listed_reports": metadata.get("fetched_count"),
            })
        if not reports:
            without_reports += 1
        for report in reports:
            fingerprints[str(report["id"])] = detail_fingerprint(report)
        if reports:
            frames.append(reports_to_manifest(row, reports, discovered_at_utc=record.fetched_at))
    if not frames:
        raise RuntimeError("No report lists in the raw store.")
    all_reports = add_periodicity_flags(pd.concat(frames, ignore_index=True))
    if all_reports["report_id"].duplicated().any():
        duplicates = all_reports.loc[all_reports["report_id"].duplicated(), "report_id"]
        raise RuntimeError(f"Report IDs listed under several organizations: {duplicates.head(5).tolist()}")

    instances, profile = select_official_reports(all_reports)
    analysis, invalid = merge_analysis_overrides(instances, load_overrides())
    details = analysis_detail_manifest(instances, analysis)
    unsigned_only = instances.loc[
        instances["selection_status"] == "no_signed",
        ["organization_id", "year", "quarter", "period_type", "report_id", "created_date"],
    ].merge(
        organizations[["organization_id", "code", "name"]].rename(
            columns={"code": "organization_code", "name": "organization_name"}
        ),
        on="organization_id",
        how="left",
    )
    source_discrepancies = {
        "organizations_without_reports": without_reports,
        "report_list_count_mismatches": count_mismatches,
        "unsigned_only_periods": unsigned_only.astype(str).to_dict("records"),
    }
    return Selection(
        organizations=organizations,
        instances=instances,
        profile=profile,
        analysis=analysis,
        invalid_overrides=invalid,
        details=details,
        fingerprints=fingerprints,
        missing_lists=missing,
        source_discrepancies=source_discrepancies,
    )
