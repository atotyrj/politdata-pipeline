"""Thin, thread-safe client for the public PolitData (NAZK) API.

Every request goes through one retry helper.  Each worker thread keeps its own
``requests.Session`` so TCP/TLS connections are reused without sharing a
session between threads.
"""

from __future__ import annotations

import random
import threading
import time

import requests

BASE_URL = "https://politdata.nazk.gov.ua/api/v2"
RETRYABLE_STATUS = {408, 425, 429, 500, 502, 503, 504}
PAGE_SIZE = 100
MAX_PAGES = 100


class SourceError(RuntimeError):
    """The API answered, but not with what we asked for."""


class Source:
    def __init__(
        self,
        base_url: str = BASE_URL,
        *,
        timeout: float = 120,
        attempts: int = 5,
        backoff: float = 2.0,
        user_agent: str = "politdata-pipeline",
    ):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.attempts = attempts
        self.backoff = backoff
        self.user_agent = user_agent
        self._local = threading.local()

    # -- transport ---------------------------------------------------------

    def _session(self) -> requests.Session:
        session = getattr(self._local, "session", None)
        if session is None:
            session = requests.Session()
            session.headers["User-Agent"] = self.user_agent
            self._local.session = session
        return session

    def _request(self, method: str, path: str, *, json_body=None) -> dict:
        url = f"{self.base_url}{path}"
        last_error = None
        for attempt in range(1, self.attempts + 1):
            try:
                response = self._session().request(
                    method, url, json=json_body, timeout=self.timeout
                )
                if response.status_code in RETRYABLE_STATUS:
                    raise requests.HTTPError(
                        f"HTTP {response.status_code} for {path}", response=response
                    )
                response.raise_for_status()
                return response.json()
            except requests.HTTPError as error:
                status = getattr(error.response, "status_code", None)
                if status is not None and status not in RETRYABLE_STATUS:
                    raise
                last_error = error
            except (requests.ConnectionError, requests.Timeout, ValueError) as error:
                # ValueError covers truncated/invalid JSON bodies.
                last_error = error
                # A broken connection can poison the pooled session.
                self._local.session = None
            if attempt < self.attempts:
                delay = self.backoff * 2 ** (attempt - 1)
                time.sleep(delay + random.uniform(0, delay / 2))
        raise last_error

    # -- endpoints ---------------------------------------------------------

    def _pages(self, path: str, *, order):
        """Yield (rows, declared_count) for every page of a list endpoint.

        PolitData counts records it does not return (hidden reports), so a
        short page does not mean the end of the list.  Paging continues until
        the declared count is covered or a page comes back empty.  An explicit
        order keeps the pages deterministic.
        """

        for page in range(1, MAX_PAGES + 1):
            payload = self._request(
                "POST",
                path,
                json_body={
                    "filters": {},
                    "order": order,
                    "pager": {"page": page, "size": PAGE_SIZE},
                },
            )
            results = payload.get("results")
            if not isinstance(results, dict) or not isinstance(results.get("list"), list):
                raise SourceError(f"Unexpected list payload for {path}")
            rows = results["list"]
            declared = results.get("count")
            yield rows, declared
            if not rows or not isinstance(declared, int) or page * PAGE_SIZE >= declared:
                return
        raise SourceError(f"More than {MAX_PAGES} pages for {path}")

    def parties(self) -> list[dict]:
        rows, counts = [], []
        for page_rows, count in self._pages("/parties", order={"created_at": "asc"}):
            rows.extend(page_rows)
            counts.append(count)
        ids = [row.get("id") for row in rows]
        if any(value is None for value in ids) or len(ids) != len(set(ids)):
            raise SourceError("/parties returned missing or duplicate IDs")
        if counts and counts[0] is not None and len(rows) != counts[0]:
            raise SourceError(f"/parties declared {counts[0]} rows, got {len(rows)}")
        return rows

    def organization_card(self, organization_id: str) -> dict:
        payload = self._request("GET", f"/party/{organization_id}")
        record = payload.get("results")
        if not isinstance(record, dict) or str(record.get("id")) != str(organization_id):
            raise SourceError(f"Invalid organization card for {organization_id}")
        return payload

    def report_list(self, organization_id: str) -> dict:
        """All reports of one organization plus fetch metadata."""

        rows, counts = [], []
        for page_rows, count in self._pages(
            f"/party/{organization_id}/reports", order={"created_date": "asc"}
        ):
            rows.extend(page_rows)
            counts.append(count)
        unique, seen, duplicates = [], set(), []
        for row in rows:
            report_id = row.get("id")
            if report_id is None:
                raise SourceError(f"Report without id for {organization_id}")
            if report_id in seen:
                duplicates.append(report_id)
                continue
            seen.add(report_id)
            unique.append(row)
        declared = counts[0] if counts else 0
        return {
            "organization_id": organization_id,
            "reports": unique,
            "fetch_metadata": {
                "declared_count": declared,
                "fetched_count": len(unique),
                "count_mismatch": declared is not None and declared != len(unique),
                "duplicate_report_ids": duplicates,
                "count_changed_during_fetch": len(set(counts)) > 1,
            },
        }

    def report_detail(self, report_id: str) -> dict:
        payload = self._request("GET", f"/party/report/{report_id}")
        code = payload.get("code")
        if code not in (None, 0):
            raise SourceError(f"API code {code} for report {report_id}")
        results = payload.get("results")
        if not isinstance(results, dict) or str(results.get("id")) != str(report_id):
            raise SourceError(f"Invalid report detail for {report_id}")
        return payload
