"""Polite link checks that stop when robots.txt disallows the path."""

from __future__ import annotations

import urllib.error
import urllib.request
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

USER_AGENT = "ScholarshipDeadlineTracker/0.1 (educational directory; respects robots.txt)"


def origin_of(url: str) -> str:
    parts = urlparse(url)
    return f"{parts.scheme}://{parts.netloc}"


def fetch_robots(origin: str, opener, timeout: float = 8) -> str:
    request = urllib.request.Request(
        origin.rstrip("/") + "/robots.txt",
        headers={"User-Agent": USER_AGENT},
    )
    try:
        with opener.open(request, timeout=timeout) as response:
            return response.read(200_000).decode("utf-8", "replace")
    except Exception:
        return ""


def robots_allows(robots_txt: str, url: str, user_agent: str = USER_AGENT) -> bool:
    if not robots_txt.strip():
        return True
    parser = RobotFileParser()
    parser.parse(robots_txt.splitlines())
    return parser.can_fetch(user_agent, url)


def classify_status(code: int | None, error: str | None) -> str:
    if code in (404, 410, 451):
        return "dead"
    if code in (401, 403, 405, 429):
        return "blocked"
    if code is not None and 200 <= code < 400:
        return "live"
    if error:
        return "unchecked"
    if code is not None and code >= 500:
        return "unchecked"
    return "unchecked"


def check_url(url: str, opener, robots_cache: dict, timeout: float = 8) -> dict:
    origin = origin_of(url)
    if origin not in robots_cache:
        robots_cache[origin] = fetch_robots(origin, opener, timeout=timeout)
    if not robots_allows(robots_cache[origin], url):
        return {"link_status": "robots-disallow", "link_code": None, "link_error": None}
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT}, method="GET")
    try:
        with opener.open(request, timeout=timeout) as response:
            # Read a small body so servers that reject HEAD still count as live.
            response.read(1024)
            return {"link_status": classify_status(getattr(response, "status", 200), None), "link_code": getattr(response, "status", 200), "link_error": None}
    except urllib.error.HTTPError as exc:
        return {"link_status": classify_status(exc.code, str(exc)), "link_code": exc.code, "link_error": str(exc)}
    except Exception as exc:
        return {"link_status": "unchecked", "link_code": None, "link_error": f"{type(exc).__name__}: {exc}"}


def check_records(records: list[dict], opener=None, timeout: float = 8) -> list[dict]:
    from concurrent.futures import ThreadPoolExecutor
    from datetime import date
    from threading import Lock

    opener = opener or urllib.request.build_opener()
    robots_cache: dict[str, str] = {}
    lock = Lock()
    today = date.today().isoformat()

    def one(record: dict) -> dict:
        # Serialize robots-cache writes. Page fetches still overlap.
        with lock:
            origin = origin_of(record["official_url"])
            if origin not in robots_cache:
                robots_cache[origin] = fetch_robots(origin, opener, timeout=timeout)
        result = check_url(record["official_url"], opener, robots_cache, timeout=timeout)
        updated = dict(record)
        updated.update(result)
        updated["link_checked"] = today
        return updated

    with ThreadPoolExecutor(max_workers=6) as pool:
        return list(pool.map(one, records))
