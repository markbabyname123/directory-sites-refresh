"""Free Events USA: the site's own source fetchers (city open-data APIs, Library of Congress) and renderer.

Sources: City of Chicago open data (Chicago Public Library), NYC Open Data (NYC Parks), Austin Public Library
feed, Library of Congress events, data.ny.gov (Empire State Plaza). All are public government feeds.
A source that errors keeps its previous future rows. Past events keep their pages with a "this event has passed" note.
"""
from __future__ import annotations

import json
import re
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from lib import core

sys.path.insert(0, str(core.ROOT / "vendor"))
from freeevents import build as fe_build  # noqa: E402
from freeevents.model import Event  # noqa: E402
from freeevents.render import render_site, time_label  # noqa: E402
from freeevents.rules import select_public  # noqa: E402
from freeevents import eventschema  # noqa: E402

SITE_URL = "https://freeeventsusa.com"


def fetch(state: core.State):
    now = datetime.now(timezone.utc)
    prev = state.load("events.json", [])
    parsed, runs, failed = fe_build._fetch_all(now)
    bad = {r["id"] for r in runs if r["status"] == "error"}
    carried = 0
    for row in prev:
        if row.get("source_id") in bad:
            parsed.append(Event.from_json(row))
            carried += 1
    for r in runs:
        if r["id"] in bad:
            r["detail"] = (r["detail"] + " Kept the previous upcoming rows from this source.")[:500]
    if not parsed:
        raise RuntimeError("every source failed and there is nothing to keep")
    # A source that errored today and has no rows saved from an earlier good run must not silently vanish from
    # the site: keep the published snapshot (date-only refresh) and retry tomorrow.
    snap_sources = _snapshot_sources()
    have = {row.get("source_id") for row in prev}
    missing = [i for i in bad if i in _CRITICAL and i not in have and _SNAP_IDS.get(i) in snap_sources]
    if missing:
        raise RuntimeError("source(s) " + ", ".join(sorted(missing)) + " errored and nothing from them is saved yet; keeping the published events, retrying tomorrow")
    kept, rejected = select_public(parsed, now)
    by_source = dict(Counter(e.source_id for e in kept))
    by_city = [{"city": c, "state": s, "count": n} for (c, s), n in Counter((e.city, e.state) for e in kept).most_common()]
    status = fe_build._status(now, SITE_URL, kept, by_source, by_city, runs, rejected)
    state.save("events.json", [e.to_json() for e in kept])
    state.save("status.json", status)
    # every event ever listed, for the cumulative daily archive and "has passed" notes
    arch = state.load("archive.json", None)
    if arch is None:
        arch = _seed_archive()
    for e in kept:
        arch[e.id] = _arch_row(e)
    state.save("archive.json", arch)
    return {"events": len(kept), "carried_from_failed_sources": carried, "sources": {r["id"]: r["status"] for r in runs}}


_CRITICAL = {"chicago-public-library"}   # 2,500+ listings: never drop silently
_SNAP_IDS = {"chicago-public-library": "Chicago Public Library", "library-of-congress": "Library of Congress", "nyc-parks": "NYC Parks via NYC Open Data"}


def _snapshot_sources() -> set:
    import zipfile
    z = core.ROOT / "zips" / "free-events-usa.zip"
    if not z.exists():
        return set()
    with zipfile.ZipFile(z) as zf:
        return {r.get("source") for r in json.loads(zf.read("events.json"))}


def _arch_row(e: Event) -> dict:
    return {"source": e.source_name, "title": e.title, "start": e.start.isoformat(), "city": e.city, "state": e.state, "venue": e.venue,
            "time": time_label(e)}


def _seed_archive() -> dict:
    """First run: the events the published snapshot listed (its events.json)."""
    import zipfile
    z = core.ROOT / "zips" / "free-events-usa.zip"
    arch = {}
    if z.exists():
        with zipfile.ZipFile(z) as zf:
            rows = json.loads(zf.read("events.json"))
        for r in rows:
            arch[r["id"]] = {"source": r.get("source"), "title": r["title"], "start": r["start"], "city": r["city"], "state": r["state"],
                             "venue": r.get("venue", ""), "time": r.get("timeLabel", "")}
    return arch


NAV_OLD = '<a href="/today/">Today</a><a href="/sources/">Sources</a>'
NAV_NEW = '<a href="/today/">Today</a><a href="/archive/">Archive</a><a href="/sources/">Sources</a>'


def render(site: core.Site):
    rows = site.state.load("events.json", [])
    status = site.state.load("status.json", None)
    if not rows or not status:
        core.log("   no fetched state yet; date-only refresh")
        rows, status = [], None
    events = [Event.from_json(r) for r in rows]
    sn = core.base_snippets(site)
    current = {e.id for e in events}
    if events:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "site"
            render_site(events, status, out, SITE_URL)
            for f in out.rglob("*"):
                if f.is_dir():
                    continue
                rel = str(f.relative_to(out))
                if rel in ("sitemap.xml", "robots.txt", "_headers", "_redirects", "404.html") or rel.startswith("assets/"):
                    continue
                if f.suffix == ".html":
                    t = f.read_text(encoding="utf-8").replace(NAV_OLD, NAV_NEW)
                    site.write(rel, core.rehost_html(site, t, sn))
                else:
                    data = f.read_bytes()
                    if not (site.out / rel).exists() or (site.out / rel).read_bytes() != data:
                        site.write_bytes(rel, data)
    arch = site.state.load("archive.json", None) or _seed_archive()
    _render_archive(site, arch)
    _mark_passed(site, arch, current)
    _fix_event_schema(site)


def _render_archive(site: core.Site, arch: dict):
    tpl = site.read("archive/index.html")
    day_tpl = site.read(sorted(p for p in (site.out / "archive").iterdir() if p.is_dir())[0].relative_to(site.out).as_posix() + "/index.html")
    by_day = defaultdict(list)
    for eid, r in arch.items():
        by_day[r["start"][:10]].append((r["start"], r["title"], eid, r))
    days = sorted(by_day)
    items = "".join(
        f'<li><a href="/archive/{d}/">{core.fmt_long(datetime.fromisoformat(d).date())}</a> — {len(by_day[d])} event{"s" if len(by_day[d]) != 1 else ""}</li>'
        for d in days)
    total = sum(len(v) for v in by_day.values())
    idx = re.sub(r"(<h1>Daily event archive</h1><p>).*?(</p><ul>).*?(</ul>)",
                 lambda m: m.group(1) + f"Free U.S. events in this collection, grouped by the start date published in the source calendar. {total} listings across {len(days)} days." + m.group(2) + items + m.group(3),
                 tpl, count=1, flags=re.S)
    site.write("archive/index.html", idx)
    for d in days:
        evs = sorted(by_day[d])
        lis = "".join(
            f'<li style="padding:.6rem 0;border-bottom:1px solid #ddd"><a href="/event/{eid}/"><strong>{core.esc(r["title"])}</strong></a>'
            f'<div>{core.esc(r["city"])}, {core.esc(r["state"])} · {core.esc(r["venue"])} · {core.esc(r["time"])}</div></li>'
            for _, _, eid, r in evs)
        label = core.fmt_long(datetime.fromisoformat(d).date())
        n = len(evs)
        page = re.sub(r"<h1>Free events on .*?</h1><p>.*?</p><ul([^>]*)>.*?</ul>",
                      lambda m: f"<h1>Free events on {label}</h1><p>{n} free U.S. event{'s' if n != 1 else ''} in this collection with a start date of {label}.</p><ul{m.group(1)}>{lis}</ul>",
                      day_tpl, count=1, flags=re.S)
        page = core.set_title_desc(page, title=f"Free events on {label} · Free Events USA")
        page = core.set_canonical(page, f"{site.origin}/archive/{d}/")
        page = re.sub(r'(<meta name="description" content=")[^"]*(")', lambda m: m.group(1) + core.esc(f"{n} free U.S. events with a start date of {label}, from public library, park, and city calendars.") + m.group(2), page)
        site.add_page(f"/archive/{d}/", page)


def _mark_passed(site: core.Site, arch: dict, current: set):
    today = site.today.isoformat()
    st = site.state.load("status.json", None)
    live = bool(st and site.state.load("events.json", []))
    ok_sources = {e.get("source_name") for e in site.state.load("events.json", []) if e.get("source_id") in
                  {k for k, v in (st or {}).get("by_source", {}).items()}}
    ev_dir = site.out / "event"
    for d in ev_dir.iterdir():
        eid = d.name
        if eid in current:
            continue
        r = arch.get(eid)
        rel = f"event/{eid}/index.html"
        if not (site.out / rel).exists():
            continue
        start_day = (r or {}).get("start", "")[:10]
        if start_day and start_day < today:
            msg = f"This event has passed. It was listed for {core.fmt_long(datetime.fromisoformat(start_day).date())}. See today's free events on the home page."
        elif start_day and live and (r or {}).get("source") in ok_sources:
            msg = "This event is no longer in the source calendar. It may have been cancelled or changed. Check the source before you go."
        else:
            continue
        page = site.read(rel)
        page2 = core.insert_after_h1(page, core.notice_banner(msg), "status")
        if page2 != page:
            site.write(rel, page2)


def _fix_event_schema(site: core.Site):
    """Google event rich results: correct or drop the Event JSON-LD on every event page, including past
    events whose pages were carried over from earlier snapshots (see vendor/freeevents/eventschema.py)."""
    ev_dir = site.out / "event"
    if not ev_dir.is_dir():
        return
    img = core.ROOT / "vendor" / "freeevents" / "assets" / "event-default.png"
    if img.exists() and (not (site.out / "assets" / "event-default.png").exists()
                         or (site.out / "assets" / "event-default.png").read_bytes() != img.read_bytes()):
        site.write_bytes("assets/event-default.png", img.read_bytes())
    counts = Counter()
    for d in sorted(ev_dir.iterdir()):
        rel = f"event/{d.name}/index.html"
        if not (site.out / rel).exists():
            continue
        page = site.read(rel)
        fixed, outcome = eventschema.fix_page(page, site.today, d.name)
        counts[outcome] += 1
        if fixed != page:
            site.write(rel, fixed)
    core.log(f"   event JSON-LD: {dict(counts)}")
