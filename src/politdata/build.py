"""Full, deterministic rebuild: raw store -> normalized -> enriched -> 17 Excel.

Nothing here is incremental.  Every build recomputes every table from the raw
store, so there is no state to drift, no delta to merge and no tombstone to
get wrong.  The domain logic (normalization, enrichment, Excel layout) is the
same code the project has always used.
"""

from __future__ import annotations

from dataclasses import dataclass
import gc
import json
import logging
import os
from pathlib import Path
import shutil
import time
import uuid

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from .analytical_excel import export_analytical_workbooks
from .finance_checks import run_finance_checks
from .normalization.organizations import (
    ORGANIZATION_ADDRESS_SCHEMA,
    ORGANIZATION_HEAD_SCHEMA,
    ORGANIZATION_SCHEMA,
    normalize_organization_card,
)
from .normalization.payments import NORMALIZED_PAYMENT_SCHEMA, PAYMENT_PATHS, normalize_report_payments
from .normalization.property_moneys import extract_property_moneys, normalize_property_money_row
from .normalization.report_sections import (
    SECTION_PATHS,
    extract_section_rows,
    normalize_employee_counts,
    normalize_source_row,
)
from .pipeline import rebuild_processed_analytics
from .rawstore import RawStore
from .schema_contracts import load_normalized_schemas
from .selection import Selection, select_reports

log = logging.getLogger(__name__)

# normalized output path (without .parquet) for each report-level section
SECTION_OUTPUTS = {
    "realty": "properties/realty",
    "transport": "properties/transport",
    "movable": "properties/movable",
    "intangible": "properties/intangible",
    "paper": "properties/paper",
    "obligations": "obligations/obligations",
    "head_info": "report_state/head_info",
    "organizations": "report_state/organizations",
    "regional_offices": "report_state/regional_offices",
}
EMPLOYEE_COUNTS_OUTPUT = "report_state/employee_counts"
PROPERTY_MONEYS_OUTPUT = "properties/property_moneys"
# Datasets that may legitimately be empty in the whole registry.
MAY_BE_EMPTY = {"properties/paper"}


class _Collector:
    """Stream per-report rows into one Parquet file per dataset.

    Rows are cast to the versioned contract per report (the same conversion
    the previous fragment writer used) and flushed to disk in batches, so
    memory stays flat however large the registry grows.
    """

    BATCH_ROWS = 20_000

    def __init__(self, schemas, root: Path):
        self.schemas = schemas
        self.root = root
        self.buffers: dict[str, list[pa.Table]] = {}
        self.buffered: dict[str, int] = {}
        self.writers: dict[str, pq.ParquetWriter] = {}
        self.counts: dict[str, int] = {}

    def add(self, output: str, rows: list[dict], *, schema: pa.Schema | None = None):
        if not rows:
            return
        if schema is not None:
            table = pa.Table.from_pylist(rows, schema=schema)
        else:
            table = pa.Table.from_pandas(pd.DataFrame(rows), preserve_index=False)
        table = self._conform(output, table)
        self.buffers.setdefault(output, []).append(table)
        self.buffered[output] = self.buffered.get(output, 0) + table.num_rows
        if self.buffered[output] >= self.BATCH_ROWS:
            self._flush(output)

    def _conform(self, output: str, table: pa.Table) -> pa.Table:
        schema = self.schemas.get(output)
        if schema is None:
            raise ValueError(f"No schema contract for {output}")
        extras = set(table.column_names) - set(schema.names)
        if extras:
            raise ValueError(f"{output}: fields outside the schema contract: {sorted(extras)}")
        arrays = [
            table[field.name].cast(field.type)
            if field.name in table.column_names
            else pa.nulls(table.num_rows, type=field.type)
            for field in schema
        ]
        return pa.Table.from_arrays(arrays, schema=schema)

    def _writer(self, output: str) -> pq.ParquetWriter:
        if output not in self.writers:
            path = self.root / f"{output}.parquet"
            path.parent.mkdir(parents=True, exist_ok=True)
            self.writers[output] = pq.ParquetWriter(path, self.schemas[output], compression="zstd")
        return self.writers[output]

    def _flush(self, output: str):
        parts = self.buffers.pop(output, [])
        if parts:
            table = pa.concat_tables(parts)
            self._writer(output).write_table(table)
            self.counts[output] = self.counts.get(output, 0) + table.num_rows
        self.buffered[output] = 0

    def close(self, outputs) -> dict:
        for output in outputs:
            self._flush(output)
            if output not in self.counts and output not in MAY_BE_EMPTY:
                # Allowed here (small test stores); the QA gate rejects an
                # empty workbook before anything is published.
                log.warning("Normalization produced no rows for %s", output)
            self._writer(output).close()
        return {output: self.counts.get(output, 0) for output in outputs}


def _context(row: dict, detail: dict) -> dict:
    report_id = str(row["report_id"])
    year, quarter = row.get("year"), row.get("quarter")
    if pd.isna(year) or pd.isna(quarter):
        raise ValueError(f"Report context missing year/quarter: {report_id}")
    method = row.get("selection_method")
    return {
        "source_report_id": report_id,
        "official_selected_report_id": report_id,
        "analysis_selected_report_id": report_id,
        "organization_id": str(row["organization_id"]),
        "root_party_id": str(row["root_party_id"]),
        "year": int(year),
        "quarter": int(quarter),
        "period_label": f"{int(year)} Q{int(quarter)}",
        "report_type": detail.get("report_type"),
        "analysis_override": False,
        "analysis_selection_method": None if pd.isna(method) else method,
    }


def normalize(store: RawStore, selection: Selection, normalized_root: Path) -> dict:
    schemas = load_normalized_schemas()
    collector = _Collector(schemas, normalized_root)

    cards_missing = []
    for organization_id in selection.organizations["organization_id"].astype(str):
        record = store.get("cards", organization_id)
        if record is None:
            cards_missing.append(organization_id)
            continue
        normalized = normalize_organization_card(record.json()["results"])
        collector.add("organizations", normalized["organizations"], schema=ORGANIZATION_SCHEMA)
        collector.add("organization_heads", normalized["organization_heads"], schema=ORGANIZATION_HEAD_SCHEMA)
        collector.add(
            "organization_addresses", normalized["organization_addresses"], schema=ORGANIZATION_ADDRESS_SCHEMA
        )
    if cards_missing:
        raise RuntimeError(f"{len(cards_missing)} organization cards missing, e.g. {cards_missing[:5]}")

    details_missing = []
    raw_counts: dict[str, int] = {}
    for row in selection.details.to_dict("records"):
        report_id = str(row["report_id"])
        record = store.get("report_details", report_id)
        if record is None:
            details_missing.append(report_id)
            continue
        detail = record.json()["results"]
        context = _context(row, detail)
        organization_id = context["organization_id"]

        payments = normalize_report_payments(detail, context)
        for section in PAYMENT_PATHS:
            collector.add(f"payments/{section}", payments[section], schema=NORMALIZED_PAYMENT_SCHEMA)
            raw_counts[f"payments/{section}"] = raw_counts.get(f"payments/{section}", 0) + len(payments[section])

        moneys = [
            normalize_property_money_row(
                money,
                source_report_id=report_id,
                organization_id=organization_id,
                root_party_id=context["root_party_id"],
                report_year=context["year"],
                report_quarter=context["quarter"],
            )
            for money in extract_property_moneys(detail)
            if isinstance(money, dict)
        ]
        collector.add(PROPERTY_MONEYS_OUTPUT, moneys)

        signed_date = detail.get("signed_date")
        common = dict(
            source_report_id=report_id,
            organization_id=organization_id,
            root_party_id=context["root_party_id"],
            report_year=context["year"],
            report_quarter=context["quarter"],
            source_is_signed=signed_date not in (None, ""),
            source_signed_date=signed_date,
            report_schema_version_source=detail.get("schema_version"),
            report_type_source=detail.get("report_type"),
            is_party_office_source=row.get("entity_type") == "office",
        )
        for section in SECTION_PATHS:
            source_rows = extract_section_rows(detail, section)
            raw_counts[SECTION_OUTPUTS[section]] = raw_counts.get(SECTION_OUTPUTS[section], 0) + len(source_rows)
            collector.add(
                SECTION_OUTPUTS[section],
                [
                    normalize_source_row(
                        source_row, source_section=section, source_row_index=index, **common
                    )
                    for index, source_row in enumerate(source_rows)
                ],
            )
        collector.add(EMPLOYEE_COUNTS_OUTPUT, normalize_employee_counts(detail, **common))

    if details_missing:
        raise RuntimeError(f"{len(details_missing)} report details missing, e.g. {details_missing[:5]}")

    outputs = [
        "organizations",
        "organization_heads",
        "organization_addresses",
        PROPERTY_MONEYS_OUTPUT,
        EMPLOYEE_COUNTS_OUTPUT,
        *(f"payments/{section}" for section in PAYMENT_PATHS),
        *SECTION_OUTPUTS.values(),
    ]
    counts = collector.close(outputs)
    return {"normalized_rows": counts, "raw_section_rows": raw_counts}


def _write_parquet(frame: pd.DataFrame, path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(path, index=False)


@dataclass
class BuildResult:
    outputs_dir: Path
    summary: dict


def build(store: RawStore, workdir, *, require_complete_cycle: bool = True) -> BuildResult:
    """Rebuild everything into ``workdir``; returns the 17 workbooks + metrics.

    The store's raw payloads are released after normalization to keep the
    peak memory down, so the store cannot be used again afterwards.
    """

    started = time.monotonic()
    if require_complete_cycle and not store.state.get("last_complete_cycle"):
        raise RuntimeError("The raw store has never completed an ingest cycle.")
    workdir = Path(workdir)
    staging = workdir / f".build-{uuid.uuid4().hex[:8]}"
    normalized_root = staging / "normalized"
    interim_root = staging / "interim"
    processed_root = staging / "processed"
    outputs_dir = staging / "outputs"

    try:
        selection = select_reports(store)
        if selection.missing_lists:
            raise RuntimeError(f"{len(selection.missing_lists)} organizations have no report list")
        reports_dir = interim_root / "reports"
        _write_parquet(selection.instances, reports_dir / "all_reports_manifest.parquet")
        _write_parquet(selection.profile, reports_dir / "report_selection_profile.parquet")
        _write_parquet(selection.analysis, reports_dir / "analysis_selected_reports_manifest.parquet")
        log.info(
            "Selection: %d organizations, %d report instances, %d analysed reports",
            len(selection.organizations), len(selection.instances), len(selection.analysis),
        )

        normalization = normalize(store, selection, normalized_root)
        log.info("Normalized in %.0fs", time.monotonic() - started)
        ingest_cycle = store.state.get("last_complete_cycle")
        # The raw payloads are not needed any more; enrichment needs the memory.
        for table in store.tables.values():
            table.clear()
        gc.collect()
        finance = run_finance_checks(normalized_root, selection.instances)
        log.info("Finance checks done in %.0fs", time.monotonic() - started)
        processed = rebuild_processed_analytics(
            normalized_root, interim_root, processed_root,
            overwrite=True, enforce_regression_baseline=False,
        )
        log.info("Enriched in %.0fs", time.monotonic() - started)

        workbook_metrics: dict = {}
        workbooks = export_analytical_workbooks(
            enriched_root=processed_root,
            normalized_root=normalized_root,
            output_dir=outputs_dir,
            progress=log.info,
            metrics=workbook_metrics,
        )
        log.info("Excel written in %.0fs", time.monotonic() - started)

        summary = {
            "schema_version": 1,
            "ingest_cycle": ingest_cycle,
            "organizations": len(selection.organizations),
            "report_instances": len(selection.instances),
            "analysed_reports": len(selection.analysis),
            "analysed_report_ids_sha256": _ids_hash(selection.analysis["analysis_selected_report_id"]),
            "invalid_overrides": selection.invalid_overrides.to_dict("records"),
            "source_discrepancies": selection.source_discrepancies,
            "payment_identity_mismatches": int(
                processed["qa"]["payment_reference_identity"]["mismatches"].sum()
            ),
            "workbooks": {
                item["file"]: {**item, **workbook_metrics.get(item["file"], {})} for item in workbooks
            },
            **normalization,
            "finance_checks": finance,
            "build_seconds": round(time.monotonic() - started),
        }
        (outputs_dir / "build_summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
        )
        final = workdir / "build"
        if final.exists():
            shutil.rmtree(final)
        os.replace(staging, final)
        return BuildResult(outputs_dir=final / "outputs", summary=summary)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _ids_hash(values) -> str:
    import hashlib

    digest = hashlib.sha256()
    for value in sorted(str(item) for item in values):
        digest.update(value.encode())
        digest.update(b"\n")
    return digest.hexdigest()
