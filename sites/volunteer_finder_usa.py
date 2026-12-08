"""Volunteer Finder USA: daily Volunteer.gov (National Park Service) public-lands feed.

Source: https://www.nps.gov/customcf/park-search/feeds/getParkResults_JSON.cfm?searchType=opportunityList
(US government data; nps.gov robots.txt does not disallow it). Every day the cron reads the feed and then:
- listings still in the feed: dates and "Checked" date are refreshed;
- listings no longer in the feed: the page keeps its URL and says it left the feed on that date (never deleted);
- listings whose last date has passed: marked as ended;
- new listings: get their own page and an entry on /opportunities/.
The 16,000 IRS organisation pages are not touched: Cloudflare Pages allows 20,000 files per site, so this
site can grow by only a few thousand pages and the IRS files change monthly, not daily.
"""
from __future__ import annotations

import json
import re
import zipfile
from datetime import date, datetime

from lib import core

FEED = "https://www.nps.gov/customcf/park-search/feeds/getParkResults_JSON.cfm?searchType=opportunityList"
STATES = {"AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming"}
MAX_PAGES = 19000


def _oid(url: str) -> str:
    return url.rstrip("/").rsplit("/", 1)[-1]


def fetch(state: core.State):
    raw = core.fetch(FEED, timeout=90).decode("utf-8", "replace")
    raw = re.sub(r'\\(?!["\\/bfnrtu])', r"\\\\", raw)
    items = json.loads(raw, strict=False)["positions"]
    if len(items) < 50:
        raise RuntimeError(f"feed returned only {len(items)} rows; keeping the previous data")
    rows = {_oid(i["url"]): i for i in items}
    state.save("feed.json", {"checked": core.today_et().isoformat(), "rows": rows})
    return {"rows": len(rows)}


def _end(dates: str):
    m = re.search(r"-\s*(\d{2})/(\d{2})/(\d{4})\s*$", dates or "")
    return date(int(m.group(3)), int(m.group(1)), int(m.group(2))) if m else None


def _facts(page: str, label: str, value_html: str) -> str:
    return re.sub(r"(<dt>" + re.escape(label) + r"</dt><dd>).*?(</dd>)", lambda m: m.group(1) + value_html + m.group(2), page, count=1, flags=re.S)


def _new_page(tpl: str, oid: str, r: dict, today: date) -> str:
    p = tpl
    old = re.search(r'/opportunities/([A-Za-z0-9]+)/', p).group(1)
    p = p.replace(old, oid)
    title = core.esc(r["title"])
    p = re.sub(r"<h1>.*?</h1>", f"<h1>{title}</h1>", p, count=1, flags=re.S)
    p = re.sub(r"<title>.*?</title>", f"<title>{title} — Volunteer Index</title>", p, count=1, flags=re.S)
    p = re.sub(r'"name":"[^"]*"', '"name":' + json.dumps(r["title"]), p, count=1)
    p = _facts(p, "Role", core.esc(r.get("location") or "Not listed in the feed"))
    p = _facts(p, "Activities", core.esc(r.get("activities") or "Not listed in the feed"))
    p = _facts(p, "Suitable", core.esc(r.get("suitable") or "Not listed in the feed"))
    p = _facts(p, "Dates", core.esc(r.get("dates") or "Not listed in the feed"))
    desc = (r.get("description") or "").strip()
    note = '<span class="note">Text from the Volunteer.gov feed, cut at 800 characters when it is longer. This site did not rewrite it.</span>'
    p = _facts(p, "Description", (core.esc(desc[:800]) + " " if desc else "The public feed did not include a description for this listing. ") + note)
    link = core.esc(r["url"])
    p = _facts(p, "How to volunteer", f'<a href="{link}" rel="noopener noreferrer">{link}</a>')
    p = _facts(p, "Place", "United States. The feed gives a park or program title, not a street address.")
    p = re.sub(r"(Volunteer\.gov public opportunity feed published by the National Park Service\. Checked )[^<]*?\.", lambda m: m.group(1) + core.fmt_long(today) + ".", p)
    p = re.sub(r'<link rel="canonical"[^>]*>', "", p)
    return p


def render(site: core.Site):
    feed = site.state.load("feed.json", {})
    if not feed:
        return
    rows = feed["rows"]
    today = site.today
    checked = core.fmt_long(today)
    existing = set()
    tpl = None
    for rel in [f"opportunities/{d.name}/index.html" for d in (site.out / "opportunities").iterdir() if d.is_dir()]:
        oid = rel.split("/")[1]
        existing.add(oid)
        page = site.read(rel)
        tpl = tpl or page
        r = rows.get(oid)
        notes = []
        if r:
            page = _facts(page, "Dates", core.esc(r.get("dates") or "Not listed in the feed"))
            page = re.sub(r"(Volunteer\.gov public opportunity feed published by the National Park Service\. Checked )[^<]*?\.",
                          lambda m: m.group(1) + checked + ".", page)
            end = _end(r.get("dates") or "")
            if end and end < today:
                notes.append(f"The dates in the Volunteer.gov listing ended on {core.fmt_long(end)}. The page stays up for reference.")
        else:
            notes.append(f"This listing was not in the Volunteer.gov feed on {checked}. It may have been filled or closed. The page stays up for reference; confirm on Volunteer.gov.")
        page = core.insert_after_h1(page, core.notice_banner(" ".join(notes), "ended") if notes else "", "status")
        site.write(rel, page)
    new_ids = [i for i in rows if i not in existing]
    budget = max(0, MAX_PAGES - site.file_count())
    added = []
    for oid in sorted(new_ids)[:budget]:
        site.add_page(f"/opportunities/{oid}/", _new_page(tpl, oid, rows[oid], today))
        added.append(oid)
    # index page
    idx = site.read("opportunities/index.html")
    by_state = {}
    for oid in added:
        t = rows[oid]["title"]
        m = re.search(r"[-,]\s*([A-Z]{2})\s*$", t)
        if m and m.group(1) in STATES:
            by_state.setdefault(STATES[m.group(1)], []).append(oid)
    for st, ids in by_state.items():
        li = "".join(f'<li><a href="/opportunities/{i}/">{core.esc(rows[i]["title"])}</a> — {core.esc(rows[i].get("location") or "")} </li>' for i in ids)
        m = re.search(r"<h2>" + st + r"</h2><ul>(.*?)</ul>", idx, re.S)
        if m:
            idx = idx[: m.end(1)] + li + idx[m.end(1):]
        else:
            idx = idx.replace("</div>\n    \n</main>", f"<h2>{st}</h2><ul>{li}</ul></div>\n    \n</main>", 1)
    if added:
        n = len(existing) + len(added)
        idx = re.sub(r"These \d+ rows come", f"These {n} rows come", idx, count=1)
    gone = [i for i in existing if i not in rows]
    if gone or added:
        extra = (f"<p><strong>Daily check {checked}:</strong> {len(rows)} listings in the Volunteer.gov feed today"
                 f"{', ' + str(len(added)) + ' new' if added else ''}{', ' + str(len(gone)) + ' no longer in the feed (pages kept)' if gone else ''}.</p>")
        idx = core.insert_after_h1(idx, extra, "daily")
    else:
        idx = core.insert_after_h1(idx, f"<p><strong>Daily check {checked}:</strong> {len(rows)} listings in the Volunteer.gov feed today.</p>", "daily")
    site.write("opportunities/index.html", idx)
