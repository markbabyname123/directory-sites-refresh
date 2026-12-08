"""Scholarship Deadline Tracker: the site's own deadline engine and renderer.

Daily: recompute every record's status, next deadline and countdown for today (fixed, cycle and recurring
rules printed on the official pages), rebuild the this-week / this-month / expired lists, and recheck each
official link politely (robots.txt respected). Awards are never invented; records come from the verified catalog.
"""
from __future__ import annotations

import json
import sys
import tempfile
import zipfile
from pathlib import Path

from lib import core

sys.path.insert(0, str(core.ROOT / "vendor" / "sch"))
from tracker.catalog import apply_as_of  # noqa: E402
from tracker.links import check_records  # noqa: E402
from tracker.render import render_site  # noqa: E402

ORIGIN = "https://scholarshipdeadlinetracker.com"
SKIP = {"404.html", "sitemap.xml", "robots.txt", "alerts/index.html"}


def _records(state: core.State):
    recs = state.load("scholarships.json", None)
    if recs is None:
        with zipfile.ZipFile(core.ROOT / "zips" / "scholarship-deadline-tracker.zip") as zf:
            recs = json.loads(zf.read("data/scholarships.json"))
    return recs


def fetch(state: core.State):
    recs = _records(state)
    recs = check_records(recs)
    state.save("scholarships.json", recs)
    from collections import Counter
    return {"records": len(recs), "links": dict(Counter(r.get("link_status") for r in recs))}


def render(site: core.Site):
    recs = apply_as_of(_records(site.state), site.today)
    pending = json.loads((core.ROOT / "vendor" / "sch" / "data" / "pending_sources.json").read_text())
    sn = core.base_snippets(site)
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "site"
        render_site(recs, out, site.today, ORIGIN, pending)
        for f in out.rglob("*"):
            if f.is_dir():
                continue
            rel = f.relative_to(out).as_posix()
            if rel in SKIP or rel.startswith("assets/"):
                continue
            if f.suffix == ".html":
                site.write(rel, core.rehost_html(site, f.read_text(encoding="utf-8"), sn, og_url=True))
            elif not site.exists(rel) or site.path(rel).read_bytes() != f.read_bytes():
                site.write_bytes(rel, f.read_bytes())
