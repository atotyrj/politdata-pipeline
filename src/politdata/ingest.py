"""Download everything the build needs, resumably and in parallel.

A *cycle* is one complete refresh of the source:

1. the /parties index;
2. every organization card;
3. every organization's report list;
4. the detail of every analysed report that is missing or whose report-list
   entry changed (signed/created date, schema version, special status).
   Report details that did not change are never downloaded again.

Steps 2-4 only touch items that were not yet fetched in the current cycle, so
a run that hits its time budget simply stops, saves, and the next run
continues where it left off.  A cycle is complete when nothing is pending;
only then may a build use the store.
"""

from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
import logging
import time

from .rawstore import RawStore, utc_now
from .selection import organizations_from_store, select_reports
from .source import Source

log = logging.getLogger(__name__)


@dataclass
class Budget:
    deadline: float  # time.monotonic() value
    checkpoint_seconds: float = 600

    def exhausted(self) -> bool:
        return time.monotonic() >= self.deadline


@dataclass
class StageResult:
    name: str
    pending: int
    fetched: int = 0
    failed: dict = field(default_factory=dict)  # key -> error text
    stopped_by_budget: bool = False


def _run_parallel(name, keys, fetch_one, store: RawStore, budget: Budget, workers: int) -> StageResult:
    """Fetch ``keys`` with ``workers`` threads; save every checkpoint interval."""

    keys = list(keys)
    result = StageResult(name=name, pending=len(keys))
    if not keys:
        return result
    log.info("%s: %d to fetch with %d workers", name, len(keys), workers)
    started = last_checkpoint = last_report = time.monotonic()
    iterator = iter(keys)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        running = {}

        def submit_next():
            if budget.exhausted():
                return False
            key = next(iterator, None)
            if key is None:
                return False
            running[pool.submit(fetch_one, key)] = key
            return True

        for _ in range(workers * 2):
            if not submit_next():
                break
        while running:
            done, _ = wait(running, return_when=FIRST_COMPLETED)
            for future in done:
                key = running.pop(future)
                error = future.exception()
                if error is None:
                    result.fetched += 1
                    result.failed.pop(key, None)
                else:
                    result.failed[key] = f"{type(error).__name__}: {error}"[:500]
                submit_next()
            now = time.monotonic()
            if now - last_checkpoint >= budget.checkpoint_seconds:
                store.save()
                last_checkpoint = now
            if now - last_report >= 60:
                done_count = result.fetched + len(result.failed)
                rate = done_count / max(now - started, 1e-9)
                eta = (len(keys) - done_count) / rate / 60 if rate else float("inf")
                log.info(
                    "%s: %d/%d done, %d failed, %.1f/s, ETA %.0f min",
                    name, done_count, len(keys), len(result.failed), rate, eta,
                )
                last_report = now
    result.stopped_by_budget = result.fetched + len(result.failed) < len(keys)
    store.save()
    log.info(
        "%s: fetched %d, failed %d, not attempted %d",
        name, result.fetched, len(result.failed),
        len(keys) - result.fetched - len(result.failed),
    )
    return result


def _cycle(store: RawStore) -> dict:
    cycle = store.state.get("cycle")
    if not cycle or cycle.get("completed_at"):
        cycle = {"started_at": utc_now(), "completed_at": None}
        store.state["cycle"] = cycle
        log.info("Starting a new ingest cycle at %s", cycle["started_at"])
    else:
        log.info("Resuming ingest cycle started at %s", cycle["started_at"])
    return cycle


def _fetched_in_cycle(store, table, key, cycle) -> bool:
    record = store.get(table, key)
    return record is not None and record.fetched_at >= cycle["started_at"]


def run_ingest(
    store: RawStore,
    *,
    source: Source | None = None,
    budget_minutes: float = 320,
    workers: int = 6,
    checkpoint_minutes: float = 10,
) -> dict:
    source = source or Source()
    budget = Budget(
        deadline=time.monotonic() + budget_minutes * 60,
        checkpoint_seconds=checkpoint_minutes * 60,
    )
    cycle = _cycle(store)
    stages = []

    # 1. /parties ------------------------------------------------------------
    if not _fetched_in_cycle(store, "parties", "parties", cycle):
        store.put("parties", "parties", source.parties())
        store.save()
    organizations = organizations_from_store(store)
    organization_ids = organizations["organization_id"].astype(str).tolist()
    log.info("Organizations in /parties: %d", len(organization_ids))

    # 2. organization cards ----------------------------------------------------
    def fetch_card(organization_id):
        store.put("cards", organization_id, source.organization_card(organization_id))

    stages.append(_run_parallel(
        "cards",
        [key for key in organization_ids if not _fetched_in_cycle(store, "cards", key, cycle)],
        fetch_card, store, budget, workers,
    ))

    # 3. report lists ----------------------------------------------------------
    def fetch_list(organization_id):
        snapshot = source.report_list(organization_id)
        snapshot["retrieved_at_utc"] = utc_now()
        store.put("report_lists", organization_id, snapshot)

    stages.append(_run_parallel(
        "report_lists",
        [key for key in organization_ids if not _fetched_in_cycle(store, "report_lists", key, cycle)],
        fetch_list, store, budget, workers,
    ))

    # 4. report details (only once every list is current) --------------------
    lists_pending = any(
        not _fetched_in_cycle(store, "report_lists", key, cycle) for key in organization_ids
    )
    details_pending = None
    if not lists_pending:
        selection = select_reports(store, organizations)
        wanted = {
            str(report_id): selection.fingerprints.get(str(report_id))
            for report_id in selection.details["report_id"]
        }

        def needs_detail(report_id):
            record = store.get("report_details", report_id)
            return record is None or record.fingerprint != wanted[report_id]

        def fetch_detail(report_id):
            store.put(
                "report_details", report_id, source.report_detail(report_id),
                fingerprint=wanted[report_id],
            )

        detail_stage = _run_parallel(
            "report_details",
            [key for key in sorted(wanted) if needs_detail(key)],
            fetch_detail, store, budget, workers,
        )
        stages.append(detail_stage)
        details_pending = sum(1 for key in wanted if needs_detail(key))

    complete = (
        not lists_pending
        and details_pending == 0
        and all(not stage.failed and not stage.stopped_by_budget for stage in stages)
    )
    if complete:
        current = set(organization_ids)
        removed_cards = store.remove("cards", store.keys("cards") - current)
        removed_lists = store.remove("report_lists", store.keys("report_lists") - current)
        cycle["completed_at"] = utc_now()
        store.state["last_complete_cycle"] = dict(cycle)
        log.info(
            "Cycle complete; dropped %d cards and %d lists of organizations no longer listed",
            removed_cards, removed_lists,
        )
    store.state["last_run"] = {
        "finished_at": utc_now(),
        "complete": complete,
        "stages": [
            {
                "name": stage.name,
                "pending": stage.pending,
                "fetched": stage.fetched,
                "failed": len(stage.failed),
                "stopped_by_budget": stage.stopped_by_budget,
                "failures_sample": dict(list(stage.failed.items())[:20]),
            }
            for stage in stages
        ],
    }
    store.save(force=True)
    return {"complete": complete, "cycle": dict(cycle), **store.state["last_run"]}
