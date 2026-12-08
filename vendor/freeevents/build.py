"""Fetch public sources, drop anything that is not a free US event, and write the site."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from freeevents.model import Event
from freeevents.render import render_site
from freeevents.rules import select_public, weekend_dates
from freeevents.sources import (
    fetch_austin,
    fetch_chicago,
    fetch_empire,
    fetch_loc,
    fetch_nps,
    fetch_nyc,
    fetch_ticketmaster,
)

ROOT = Path(__file__).resolve().parent.parent


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the Free Events USA static site.")
    parser.add_argument("--out", type=Path, default=ROOT / "site")
    parser.add_argument("--data", type=Path, default=ROOT / "data")
    parser.add_argument("--site-url", default=os.environ.get("SITE_URL", "https://free-events-usa.pages.dev"))
    parser.add_argument("--no-fetch", action="store_true", help="Rebuild HTML from data/events.json.")
    parser.add_argument("--now", default="", help="ISO timestamp for tests. Defaults to the current time.")
    args = parser.parse_args(argv)
    now = datetime.fromisoformat(args.now) if args.now else datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    data_dir = args.data
    data_dir.mkdir(parents=True, exist_ok=True)
    if args.no_fetch:
        snapshot = data_dir / "events.json"
        if not snapshot.exists():
            print("No data/events.json to rebuild from.", file=sys.stderr)
            return 1
        parsed = [Event.from_json(row) for row in json.loads(snapshot.read_text(encoding="utf-8"))]
        source_runs = _snapshot_runs(parsed)
    else:
        parsed, source_runs, failed = _fetch_all(now)
        if failed and not parsed:
            _write_status(data_dir, now, [], {}, source_runs, {})
            print("Every source failed and there was no data to keep.", file=sys.stderr)
            return 1
    kept, rejected = select_public(parsed, now)
    by_source = dict(Counter(event.source_id for event in kept))
    by_city_counter = Counter((event.city, event.state) for event in kept)
    by_city = [
        {"city": city, "state": state, "count": count}
        for (city, state), count in by_city_counter.most_common()
    ]
    status = _status(now, args.site_url, kept, by_source, by_city, source_runs, rejected)
    (data_dir / "events.json").write_text(
        json.dumps([event.to_json() for event in kept], ensure_ascii=False),
        encoding="utf-8",
    )
    (data_dir / "status.json").write_text(json.dumps(status, indent=2), encoding="utf-8")
    render_site(kept, status, args.out, args.site_url)
    print(f"Published {len(kept)} free US events to {args.out}")
    for run in source_runs:
        print(f"  {run['id']}: {run['status']} — {run['detail']}")
    return 0


def _fetch_all(now: datetime) -> tuple[list[Event], list[dict], bool]:
    nps_key = os.environ.get("NPS_API_KEY", "").strip()
    ticketmaster_key = os.environ.get("TICKETMASTER_API_KEY", "").strip()
    jobs = [
        ("chicago-public-library", lambda: fetch_chicago(now)),
        ("nyc-parks", lambda: fetch_nyc(now)),
        ("austin-public-library", lambda: fetch_austin(now)),
        ("library-of-congress", lambda: fetch_loc(now)),
        ("empire-state-plaza", lambda: fetch_empire(now)),
        ("national-park-service", lambda: fetch_nps(now, nps_key)),
        ("ticketmaster", lambda: fetch_ticketmaster(now, ticketmaster_key)),
    ]
    parsed: list[Event] = []
    runs: list[dict] = []
    failed = False
    for source_id, job in jobs:
        try:
            found, detail = job()
            parsed.extend(found)
            status = "pending" if detail.startswith("Pending") else "live"
            runs.append({"id": source_id, "status": status, "parsed": len(found), "detail": detail})
            print(f"fetched {source_id}: {len(found)} candidates")
        except Exception as exc:
            failed = True
            runs.append({"id": source_id, "status": "error", "parsed": 0, "detail": f"{type(exc).__name__}: {exc}"[:400]})
            print(f"error {source_id}: {exc}", file=sys.stderr)
    return parsed, runs, failed


def _snapshot_runs(events: list[Event]) -> list[dict]:
    counts = Counter(event.source_id for event in events)
    runs = []
    for source_id, count in sorted(counts.items()):
        runs.append(
            {
                "id": source_id,
                "status": "snapshot",
                "parsed": count,
                "detail": "Rebuilt from the saved snapshot. Sources were not called.",
            }
        )
    return runs


def _status(now, site_url, kept, by_source, by_city, source_runs, rejected) -> dict:
    editorial = now.astimezone(ZoneInfo("America/New_York")).date()
    weekend = weekend_dates(editorial)
    return {
        "built_at": now.isoformat(),
        "site_url": site_url.rstrip("/"),
        "editorial_date": editorial.isoformat(),
        "weekend": [day.isoformat() for day in weekend],
        "event_count": len(kept),
        "by_source": by_source,
        "by_city": by_city,
        "sources": source_runs,
        "rejected": rejected,
        "country": "US",
    }


def _write_status(data_dir, now, kept, by_source, source_runs, rejected) -> None:
    status = _status(now, "https://free-events-usa.pages.dev", kept, by_source, [], source_runs, rejected)
    (data_dir / "status.json").write_text(json.dumps(status, indent=2), encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
