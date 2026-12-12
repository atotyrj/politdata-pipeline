"""GitHub Releases as storage.

Two kinds of release:

* ``raw-store`` - one fixed pre-release holding the raw store files
  (``*.parquet`` + ``state.json``).  It is overwritten in place after every
  ingest run, including partial ones, and is never marked "latest".
* ``data-YYYY-MM-DD-<run>`` - one release per published build with the 17
  workbooks, ``build_summary.json`` and ``qa_report.json``.  The newest one is
  marked "latest", so README links of the form
  ``releases/latest/download/<file>.xlsx`` keep working.

The token is read from ``GITHUB_TOKEN`` only.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import time
from urllib.parse import quote

import requests

log = logging.getLogger(__name__)

API = "https://api.github.com"
UPLOADS = "https://uploads.github.com"
RAW_TAG = "raw-store"
DATA_PREFIX = "data-"
# Releases of the previous incremental pipeline (4-8 GB each).  They are
# removed once a release of this pipeline is the published "latest".
LEGACY_PREFIX = "politdata-data-"


def releases_to_prune(releases: list[dict], *, keep: int, latest_tag: str | None) -> list[dict]:
    """Old data releases to delete: all legacy ones and all but ``keep`` new ones.

    Nothing is pruned unless the current "latest" is a release of this
    pipeline, so a failed publish can never leave the repository without data.
    """

    if not latest_tag or not latest_tag.startswith(DATA_PREFIX):
        return []
    legacy = [item for item in releases if item["tag_name"].startswith(LEGACY_PREFIX)]
    current = sorted(
        (
            item for item in releases
            if item["tag_name"].startswith(DATA_PREFIX) and not item["draft"]
            and item["tag_name"] != latest_tag
        ),
        key=lambda item: item["published_at"] or "",
        reverse=True,
    )
    return legacy + (current[max(keep - 1, 0):] if keep else [])


class GitHub:
    def __init__(self, repository: str, token: str | None = None, *, attempts: int = 5):
        owner, _, name = repository.partition("/")
        if not owner or not name:
            raise ValueError("repository must look like OWNER/REPO")
        token = token or os.environ.get("GITHUB_TOKEN")
        if not token:
            raise RuntimeError("GITHUB_TOKEN is not set")
        self.repo = f"{owner}/{name}"
        self.attempts = attempts
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "politdata-pipeline",
            }
        )

    # -- transport -------------------------------------------------------------

    def _call(self, method, url, *, ok=(200,), stream=False, **kwargs):
        last = None
        for attempt in range(1, self.attempts + 1):
            try:
                response = self.session.request(method, url, timeout=600, stream=stream, **kwargs)
                if response.status_code in ok:
                    return response
                if response.status_code not in (429, 500, 502, 503, 504):
                    raise RuntimeError(f"{method} {url}: HTTP {response.status_code} {response.text[:300]}")
                last = RuntimeError(f"{method} {url}: HTTP {response.status_code}")
            except (requests.ConnectionError, requests.Timeout) as error:
                last = error
            # Uploads send a file object; rewind it before retrying.
            data = kwargs.get("data")
            if hasattr(data, "seek"):
                data.seek(0)
            if attempt < self.attempts:
                time.sleep(5 * attempt)
        raise last

    # -- releases --------------------------------------------------------------

    def release_by_tag(self, tag: str) -> dict | None:
        response = self._call(
            "GET", f"{API}/repos/{self.repo}/releases/tags/{quote(tag, safe='')}", ok=(200, 404)
        )
        return None if response.status_code == 404 else response.json()

    def latest_release(self) -> dict | None:
        response = self._call("GET", f"{API}/repos/{self.repo}/releases/latest", ok=(200, 404))
        return None if response.status_code == 404 else response.json()

    def create_release(self, tag: str, *, name: str, body: str = "", draft=True, prerelease=False) -> dict:
        return self._call(
            "POST",
            f"{API}/repos/{self.repo}/releases",
            ok=(201,),
            json={
                "tag_name": tag,
                "name": name,
                "body": body,
                "draft": draft,
                "prerelease": prerelease,
                "make_latest": "false",
            },
        ).json()

    def update_release(self, release_id: int, **fields) -> dict:
        return self._call("PATCH", f"{API}/repos/{self.repo}/releases/{release_id}", json=fields).json()

    def delete_release(self, release: dict) -> None:
        self._call("DELETE", f"{API}/repos/{self.repo}/releases/{release['id']}", ok=(204, 404))
        self._call(
            "DELETE",
            f"{API}/repos/{self.repo}/git/refs/tags/{quote(release['tag_name'], safe='')}",
            ok=(204, 404, 422),
        )

    def list_releases(self) -> list[dict]:
        releases, page = [], 1
        while True:
            batch = self._call(
                "GET", f"{API}/repos/{self.repo}/releases", params={"per_page": 100, "page": page}
            ).json()
            releases.extend(batch)
            if len(batch) < 100:
                return releases
            page += 1

    # -- assets ----------------------------------------------------------------

    def upload_asset(self, release: dict, path: Path, *, name: str | None = None) -> dict:
        name = name or path.name
        for asset in release.get("assets", []):
            if asset["name"] == name:
                self._call("DELETE", f"{API}/repos/{self.repo}/releases/assets/{asset['id']}", ok=(204, 404))
        with path.open("rb") as stream:
            return self._call(
                "POST",
                f"{UPLOADS}/repos/{self.repo}/releases/{release['id']}/assets",
                ok=(201,),
                params={"name": name},
                headers={"Content-Type": "application/octet-stream"},
                data=stream,
            ).json()

    def download_asset(self, asset: dict, destination: Path) -> Path:
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(f".{destination.name}.part")
        response = self._call(
            "GET", asset["url"], stream=True, headers={"Accept": "application/octet-stream"}
        )
        with temporary.open("wb") as stream:
            for chunk in response.iter_content(1024 * 1024):
                stream.write(chunk)
        if temporary.stat().st_size != asset["size"]:
            raise RuntimeError(f"Truncated download of {asset['name']}")
        os.replace(temporary, destination)
        return destination

    # -- raw store -------------------------------------------------------------

    def restore_raw(self, destination: Path) -> bool:
        release = self.release_by_tag(RAW_TAG)
        if release is None:
            log.info("No %s release yet; starting from an empty raw store", RAW_TAG)
            return False
        for asset in release["assets"]:
            log.info("Downloading %s (%.0f MB)", asset["name"], asset["size"] / 1e6)
            self.download_asset(asset, destination / asset["name"])
        return True

    def save_raw(self, source: Path) -> None:
        release = self.release_by_tag(RAW_TAG)
        if release is None:
            release = self.create_release(
                RAW_TAG,
                name="Raw store (internal, not for download)",
                body="Raw PolitData API responses used by the weekly build. Overwritten by every ingest run.",
                draft=False,
                prerelease=True,
            )
        files = sorted(source.glob("*.parquet")) + [source / "state.json"]
        # state.json last: a reader never sees new state with old tables.
        for path in files:
            if path.exists():
                log.info("Uploading %s (%.0f MB)", path.name, path.stat().st_size / 1e6)
                release = self.release_by_tag(RAW_TAG)
                self.upload_asset(release, path)

    # -- published data --------------------------------------------------------

    def previous_summary(self) -> dict | None:
        release = self.latest_release()
        if release is None:
            return None
        for asset in release.get("assets", []):
            if asset["name"] == "build_summary.json":
                response = self._call(
                    "GET", asset["url"], headers={"Accept": "application/octet-stream"}
                )
                summary = response.json()
                summary["release_tag"] = release["tag_name"]
                return summary
        return None

    def publish_data(self, tag: str, outputs_dir: Path, *, body: str) -> dict:
        release = self.create_release(tag, name=f"PolitData {tag.removeprefix(DATA_PREFIX)}", body=body)
        try:
            for path in sorted(outputs_dir.glob("*.xlsx")) + sorted(outputs_dir.glob("*.json")):
                self.upload_asset(release, path)
            return self.update_release(release["id"], draft=False, make_latest="true")
        except Exception:
            self.delete_release(release)
            raise

    def prune_data_releases(self, keep: int) -> list[str]:
        latest = self.latest_release()
        doomed = releases_to_prune(
            self.list_releases(), keep=keep, latest_tag=latest["tag_name"] if latest else None
        )
        for release in doomed:
            log.info("Deleting old release %s", release["tag_name"])
            self.delete_release(release)
        return [release["tag_name"] for release in doomed]

def write_json(path: Path, payload) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
