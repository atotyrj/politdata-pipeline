"""Local store of raw API responses.

Everything the pipeline ever downloaded lives in four Parquet tables plus one
small JSON state file.  The directory is what gets persisted between runs
(see ``github.py``), so a run that stops halfway keeps all of its progress.

    parties.parquet         one row: the latest full /parties response
    cards.parquet           organization_id -> organization card
    report_lists.parquet    organization_id -> report list snapshot
    report_details.parquet  report_id       -> report detail
    state.json              cycle bookkeeping (see ingest.py)

Payloads are stored as JSON text exactly as received.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import threading
import uuid

import pyarrow as pa
import pyarrow.parquet as pq

TABLES = ("parties", "cards", "report_lists", "report_details")
_SCHEMA = pa.schema(
    [
        ("key", pa.string()),
        ("fetched_at", pa.string()),
        ("fingerprint", pa.string()),
        ("payload", pa.large_string()),
    ]
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class Record:
    fetched_at: str
    fingerprint: str | None
    payload: str  # JSON text

    def json(self):
        return json.loads(self.payload)


def _atomic_write(path: Path, write) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        write(temporary)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


class RawStore:
    def __init__(self, root):
        self.root = Path(root)
        self.tables: dict[str, dict[str, Record]] = {name: {} for name in TABLES}
        self.state: dict = {}
        self._lock = threading.Lock()
        self._dirty: set[str] = set()

    # -- persistence ---------------------------------------------------------

    @classmethod
    def open(cls, root) -> "RawStore":
        store = cls(root)
        for name in TABLES:
            path = store.root / f"{name}.parquet"
            if not path.exists():
                continue
            table = pq.read_table(path)
            columns = table.to_pydict()
            store.tables[name] = {
                key: Record(fetched_at, fingerprint, payload)
                for key, fetched_at, fingerprint, payload in zip(
                    columns["key"],
                    columns["fetched_at"],
                    columns["fingerprint"],
                    columns["payload"],
                )
            }
        state_path = store.root / "state.json"
        if state_path.exists():
            store.state = json.loads(state_path.read_text(encoding="utf-8"))
        return store

    def save(self, *, force: bool = False) -> None:
        """Write changed tables and the state file atomically."""

        with self._lock:
            names = set(TABLES) if force else set(self._dirty)
            snapshot = {name: dict(self.tables[name]) for name in names}
            state = json.loads(json.dumps(self.state))
            self._dirty.clear()
        for name, records in snapshot.items():
            keys = sorted(records)
            table = pa.Table.from_pydict(
                {
                    "key": keys,
                    "fetched_at": [records[key].fetched_at for key in keys],
                    "fingerprint": [records[key].fingerprint for key in keys],
                    "payload": [records[key].payload for key in keys],
                },
                schema=_SCHEMA,
            )
            _atomic_write(
                self.root / f"{name}.parquet",
                lambda path, table=table: pq.write_table(
                    table, path, compression="zstd", compression_level=9
                ),
            )
        _atomic_write(
            self.root / "state.json",
            lambda path: path.write_text(
                json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
            ),
        )

    # -- access --------------------------------------------------------------

    def put(self, table: str, key: str, payload, *, fingerprint=None, fetched_at=None):
        text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        record = Record(fetched_at or utc_now(), fingerprint, text)
        with self._lock:
            self.tables[table][str(key)] = record
            self._dirty.add(table)

    def get(self, table: str, key: str) -> Record | None:
        return self.tables[table].get(str(key))

    def keys(self, table: str) -> set[str]:
        return set(self.tables[table])

    def remove(self, table: str, keys) -> int:
        removed = 0
        with self._lock:
            for key in keys:
                if self.tables[table].pop(str(key), None) is not None:
                    removed += 1
            if removed:
                self._dirty.add(table)
        return removed

    def parties(self) -> list[dict]:
        record = self.get("parties", "parties")
        return record.json() if record else []
