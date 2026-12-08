"""Offer Ledger: daily re-check of each quoted retailer promotion.

Every offer page quotes text from the retailer's own page. Each day the cron re-reads that page (robots.txt
respected) and looks for the quoted text. If it is still there, the offer's "Last verified" date moves to today.
If it is not, the offer page says it could not be re-confirmed that day. An offer whose stated end date has
passed is marked Ended on its page. No offer is added, and no offer page is ever removed.
"""
from __future__ import annotations

import glob
import re
import zipfile
from datetime import date

from lib import core

Q_RE = re.compile(r'<q class="mt-2 block leading-6">(.*?)</q>', re.S)
SRC_RE = re.compile(r'<a href="(https?://[^"]+)" class="text-sm font-medium text-primary[^"]*" rel="noopener noreferrer">Official source')
ENDS_RE = re.compile(r'(<dt class="text-muted-foreground">Ends</dt><dd>)([^<]*)(</dd>)')
VER_RE = re.compile(r'(<dt class="text-muted-foreground">Last verified</dt><dd>)([^<]*)(</dd>)')


def _norm(t: str) -> str:
    t = core.html.unescape(re.sub(r"<[^>]+>", " ", t))
    return re.sub(r"[^a-z0-9%$]+", " ", t.lower()).strip()


def _offers():
    out = {}
    with zipfile.ZipFile(core.ROOT / "zips" / "offer-ledger.zip") as zf:
        for n in zf.namelist():
            if re.match(r"offers/[0-9a-f]{16}/index.html$", n):
                t = zf.read(n).decode("utf-8")
                q, s = Q_RE.search(t), SRC_RE.search(t)
                if q and s:
                    out[n.split("/")[1]] = {"quote": _norm(q.group(1)), "url": s.group(1)}
    return out


def fetch(state: core.State):
    offers = _offers()
    obs = state.load("observations.json", {})
    today = core.today_et().isoformat()
    pages = {}
    for oid, o in sorted(offers.items()):
        u = o["url"]
        if u not in pages:
            if not core.robots_allowed(u):
                pages[u] = ("robots_blocked", "")
            else:
                try:
                    pages[u] = ("ok", _norm(core.fetch(u, timeout=15, retries=0, headers={"Accept": "text/html"}).decode("utf-8", "replace")))
                except Exception as e:
                    m = re.search(r"HTTP Error (\d+)", str(e))
                    pages[u] = ("blocked" if m and m.group(1) in ("401", "403", "429") else "error", "")
            core.time.sleep(0.5)
        st, text = pages[u]
        needle = " ".join(o["quote"].split()[:8])
        obs.setdefault(oid, {})[today] = {"page": st, "found": st == "ok" and bool(needle) and needle in text}
    state.save("observations.json", obs)
    return {"offers": len(offers), "found_today": sum(1 for v in obs.values() if v.get(today, {}).get("found"))}


def _end_date(txt: str):
    m = re.match(r"([A-Z][a-z]{2}) (\d{1,2}), (\d{4})$", txt.strip())
    if not m:
        return None
    try:
        return date(int(m.group(3)), ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"].index(m.group(1)) + 1, int(m.group(2)))
    except ValueError:
        return None


def render(site: core.Site):
    obs = site.state.load("observations.json", {})
    today = site.today
    for f in glob.glob(str(site.out / "offers" / "*" / "index.html")):
        rel = f[len(str(site.out)) + 1:]
        oid = rel.split("/")[1]
        page = site.read(rel)
        o = obs.get(oid, {}).get(today.isoformat())
        e = ENDS_RE.search(page)
        end = _end_date(e.group(2)) if e else None
        ended = bool(end and end < today)
        if not o and not ended:
            continue
        page = core.strip_next_runtime(page)
        parts = []
        if ended:
            parts.append(f"This offer's end date ({e.group(2)}) has passed. The page stays up for reference. Check the retailer before you shop.")
        if o and o["found"]:
            page = VER_RE.sub(lambda m: m.group(1) + core.fmt_short(today) + m.group(3), page, count=1)
            parts.append(f"The quoted text was found again on the retailer's page on {core.fmt_short(today)}.")
        elif o:
            why = {"ok": "the quoted text was not on the page", "blocked": "the retailer refused our automated check",
                   "robots_blocked": "the retailer's robots.txt asks automated checkers not to visit", "error": "the page did not load"}[o["page"]]
            parts.append(f"On {core.fmt_short(today)} we could not re-confirm this offer ({why}). The verified date below is the last time we saw it.")
        snip = core.notice_banner(" ".join(parts), "ended" if (ended or (o and not o["found"])) else "info")
        page = core.insert_after_h1(page, snip, "status")
        if ended:
            page = page.replace(">New today<", ">Ended<")
        site.write(rel, page)
