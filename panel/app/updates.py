"""OTA update check against GitHub Releases of this repository."""

from __future__ import annotations

import re
import threading
import time
from typing import Any, Callable, Dict, Optional, Tuple

import httpx

_SEMVER_RE = re.compile(r"^[vV]?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:[-+].*)?$")


def parse_semver(value: Optional[str]) -> Optional[Tuple[int, int, int]]:
    if not value:
        return None
    match = _SEMVER_RE.match(str(value).strip())
    if not match:
        return None
    return tuple(int(part or 0) for part in match.groups())  # type: ignore[return-value]


def is_newer(latest: Optional[str], current: str) -> bool:
    latest_v = parse_semver(latest)
    current_v = parse_semver(current)
    if latest_v is None or current_v is None:
        return False
    return latest_v > current_v


class UpdateChecker:
    def __init__(
        self,
        repo: str,
        current_version: str,
        *,
        api_base: str = "https://api.github.com",
        token: Optional[str] = None,
        cache_ttl: int = 6 * 3600,
        fetcher: Optional[Callable[[str, Dict[str, str]], Tuple[int, Dict[str, Any]]]] = None,
    ) -> None:
        self.repo = repo
        self.current_version = current_version.lstrip("v")
        self.api_base = api_base.rstrip("/")
        self.token = token
        self.cache_ttl = int(cache_ttl)
        self.fetcher = fetcher or self._http_fetch
        self._lock = threading.Lock()
        self._cache: Optional[Dict[str, Any]] = None
        self._cached_at = 0.0

    def _http_fetch(self, url: str, headers: Dict[str, str]) -> Tuple[int, Dict[str, Any]]:
        response = httpx.get(url, headers=headers, timeout=6.0, follow_redirects=True)
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        return response.status_code, payload

    def _headers(self) -> Dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": f"boinc-umbrel-panel/{self.current_version}",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def check(self, force: bool = False) -> Dict[str, Any]:
        now = time.time()
        with self._lock:
            if not force and self._cache is not None and now - self._cached_at < self.cache_ttl:
                return dict(self._cache)
        result = self._fetch_release(now, force)
        with self._lock:
            if result.get("error") is None:
                self._cache = dict(result)
                self._cached_at = now
            elif self._cache is not None:
                cached = dict(self._cache)
                cached["error"] = result.get("error")
                cached["stale"] = True
                return cached
        return result

    def _fetch_release(self, now: float, force: bool) -> Dict[str, Any]:
        base: Dict[str, Any] = {
            "current_version": self.current_version,
            "latest_version": None,
            "update_available": False,
            "release_url": f"https://github.com/{self.repo}/releases",
            "release_name": "",
            "published_at": None,
            "changelog": "",
            "prerelease": False,
            "no_releases": False,
            "checked_at": int(now),
            "error": None,
            "stale": False,
            "repo": self.repo,
        }
        url = f"{self.api_base}/repos/{self.repo}/releases/latest"
        try:
            status, payload = self.fetcher(url, self._headers())
        except Exception:
            base["error"] = "update_check_failed"
            return base
        if status == 404:
            base["no_releases"] = True
            return base
        if status == 403 or status == 429:
            base["error"] = "update_rate_limited"
            return base
        if status < 200 or status >= 300:
            base["error"] = "update_check_failed"
            return base
        tag = str(payload.get("tag_name") or "").strip()
        if not tag:
            base["error"] = "update_check_failed"
            return base
        changelog = str(payload.get("body") or "").strip()
        base.update(
            {
                "latest_version": tag.lstrip("vV"),
                "latest_tag": tag,
                "update_available": is_newer(tag, self.current_version),
                "release_url": str(payload.get("html_url") or base["release_url"]),
                "release_name": str(payload.get("name") or tag),
                "published_at": payload.get("published_at"),
                "changelog": changelog[:8000],
                "prerelease": bool(payload.get("prerelease")),
            }
        )
        return base
