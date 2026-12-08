"""Unclaimed Money Finder: daily check that each state's official unclaimed-property site still loads.

Each state page links to the official program found through NAUPA's directory. Every day the cron opens
that official page once (robots.txt respected). When it loads, the page's "last checked" date moves to today
and a line says what was re-checked; the program details stay as verified on the full check. When it does
not load, the old date stays and the page says so. Nothing is searched and no names are stored.
"""
from __future__ import annotations

import glob
import json
import re
import zipfile

from lib import core

BTN = re.compile(r'class="button" href="(https?://[^"]+)"')


def _urls():
    out = {}
    with zipfile.ZipFile(core.ROOT / "zips" / "unclaimed-money-finder.zip") as zf:
        for n in zf.namelist():
            if re.match(r"states/[^/]+/index.html$", n):
                m = BTN.search(zf.read(n).decode("utf-8"))
                if m:
                    out[n] = m.group(1)
    return out


def fetch(state: core.State):
    hist = core.check_urls(list(_urls().values()), state, pause=0.7)
    c = {}
    for v in hist.values():
        c[v["status"]] = c.get(v["status"], 0) + 1
    return c


def render(site: core.Site):
    hist = site.state.load("links.json", {})
    if not hist:
        return
    today = site.today.isoformat()
    ok_slugs = set()
    for f in glob.glob(str(site.out / "states" / "*" / "index.html")):
        rel = f[len(str(site.out)) + 1:]
        t = site.read(rel)
        m = BTN.search(t)
        if not m:
            continue
        h = hist.get(m.group(1), {})
        if h.get("checked") != today:
            continue
        if h["status"] == "ok":
            ok_slugs.add(rel.split("/")[1])
            t = re.sub(r'(<p class="eyebrow">[^<]*last checked )\d{4}-\d{2}-\d{2}', lambda x: x.group(1) + today, t, count=1)
            t = re.sub(r"(<dt>Checked</dt><dd>)\d{4}-\d{2}-\d{2}", lambda x: x.group(1) + today, t, count=1)
            note = (f"On {today} the official page loaded again for our daily check. The program details on this page are "
                    "from the last full review; confirm everything on the official site.")
        elif h["status"] == "gone" and h.get("gone_days", 0) >= 2:
            note = (f"On {today} the official page returned HTTP {h.get('code')} for the second day in a row. It may have moved. "
                    "Use the NAUPA directory linked below to reach the program.")
        else:
            why = {"blocked": "the site refused our automated check", "robots_blocked": "the site asks automated checkers not to visit",
                   "error": "the page did not answer in time"}.get(h["status"], "the check failed")
            note = f"On {today} we could not re-check the official page ({why}). The date above is the last successful check."
        snip = f'<p class="fine">{core.esc(note)}</p>'
        t = re.sub(r"<!--dr:recheck-->.*?<!--dr:recheck-->", "", t, flags=re.S)
        t = re.sub(r"(<h2>What we verified</h2>\s*<p>.*?</p>)", lambda x: x.group(1) + "<!--dr:recheck-->" + snip + "<!--dr:recheck-->", t, count=1, flags=re.S)
        site.write(rel, t)
