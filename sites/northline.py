"""Northline: daily Grants.gov refresh plus closed-notice marking.

Source: Grants.gov public API (search2 and fetchOpportunity; no key, US government data).
Each day the cron lists grants posted in the last 10 days, reads each new one, and publishes it as its own page
under /opportunities/grants-<id>/ and on /new-grants/. Notices already on the site whose close date has passed
are marked Closed on their page (URLs stay). SAM.gov contract notices are not refreshed by the daily job: SAM's
free public extract is a large monthly/daily file and its API needs a key (add SAM_API_KEY to refresh them).
"""
from __future__ import annotations

import html as htmlmod
import json
import re
import zipfile
from datetime import date, datetime, timedelta

from lib import core

API = "https://api.grants.gov/v1/api/"
HDR = {"Content-Type": "application/json"}


def _post(path, body):
    return json.loads(core.fetch(API + path, data=json.dumps(body).encode(), headers=HDR, timeout=60).decode())


def _known():
    with zipfile.ZipFile(core.ROOT / "zips" / "northline.zip") as zf:
        snap = json.loads(zf.read("data/snapshot.json"))
    return {o["id"] for o in snap["opportunities"]}, {o["id"]: o for o in snap["opportunities"]}


def _d(s):
    m = re.match(r"([A-Z][a-z]{2}) (\d{1,2}), (\d{4})", s or "")
    return datetime.strptime(m.group(0), "%b %d, %Y").date().isoformat() if m else None


def fetch(state: core.State):
    ids, _ = _known()
    rows = state.load("grants.json", {})
    start = (core.today_et() - timedelta(days=10))
    data = _post("search2", {"rows": 100, "keyword": "", "oppStatuses": "posted", "sortBy": "openDate|desc"})["data"]
    new = 0
    for h in data["oppHits"]:
        gid = f"grants-{h['id']}"
        try:
            opened = datetime.strptime(h["openDate"], "%m/%d/%Y").date()
        except Exception:
            continue
        if opened < start or gid in ids or gid in rows:
            continue
        d = _post("fetchOpportunity", {"opportunityId": int(h["id"])})["data"]
        s = d["synopsis"]
        desc = htmlmod.unescape(re.sub(r"<[^>]+>", " ", s.get("synopsisDesc") or ""))
        apps = re.findall(r"'description': '([^']*)'", str(s.get("applicantTypes") or ""))
        rows[gid] = {"id": gid, "sourceId": str(h["id"]), "title": d["opportunityTitle"], "number": d["opportunityNumber"],
                     "agency": s.get("agencyName"), "summary": re.sub(r"\s+", " ", desc).strip()[:1500],
                     "postedDate": _d(s.get("postingDate")) or opened.isoformat(), "closeDate": _d(s.get("responseDate")),
                     "ceiling": s.get("awardCeilingFormatted"), "floor": s.get("awardFloorFormatted"),
                     "estimatedFunding": s.get("estimatedFundingFormatted"), "numberOfAwards": s.get("numberOfAwards"),
                     "instrument": ", ".join(i["description"] for i in s.get("fundingInstruments", [])),
                     "categories": [c["description"] for c in s.get("fundingActivityCategories", [])],
                     "alns": [c.get("cfdaNumber") for c in (d.get("cfdas") or []) if c.get("cfdaNumber")], "eligibility": apps}
        new += 1
        core.time.sleep(0.5)
    state.save("grants.json", rows)
    return {"new": new, "total_new_pages": len(rows)}


def render(site: core.Site):
    _, snap = _known()
    today = site.today
    # 1. closed notices already on the site
    for oid, o in snap.items():
        rel = f"opportunities/{oid}/index.html"
        if not o.get("closeDate") or not site.exists(rel):
            continue
        try:
            close = date.fromisoformat(o["closeDate"])
        except ValueError:
            continue
        page = site.read(rel)
        if close < today:
            snip = core.notice_banner(f"Closed. The response deadline on the official notice was {core.fmt_long(close)}. The page stays up for reference. "
                                      "Check the official notice for amendments or reposting.")
            site.write(rel, core.insert_after_h1(core.strip_next_runtime(page), snip, "status"))
    # 2. new grants
    rows = site.state.load("grants.json", {})
    items = ""
    for gid, g in sorted(rows.items(), key=lambda kv: kv[1]["postedDate"], reverse=True):
        closed = bool(g["closeDate"] and date.fromisoformat(g["closeDate"]) < today)
        facts = [("Opportunity number", g["number"]), ("Agency", g["agency"]), ("Posted", core.fmt_short(date.fromisoformat(g["postedDate"]))),
                 ("Closes", core.fmt_short(date.fromisoformat(g["closeDate"])) if g["closeDate"] else "Not listed"),
                 ("Award ceiling", f"${g['ceiling']}" if g.get("ceiling") not in (None, "0", "") else "Not listed"),
                 ("Award floor", f"${g['floor']}" if g.get("floor") not in (None, "0", "") else "Not listed"),
                 ("Program funding", f"${g['estimatedFunding']}" if g.get("estimatedFunding") not in (None, "0", "") else "Not listed"),
                 ("Awards expected", g.get("numberOfAwards") or "Not listed"), ("Instrument", g.get("instrument") or "Grant"),
                 ("Assistance listing", ", ".join(g["alns"]) or "Not listed"), ("Categories", ", ".join(g["categories"]) or "Not listed")]
        dl = "".join(f"<dt style='font-weight:600;margin-top:10px'>{core.esc(k)}</dt><dd style='margin:0'>{core.esc(v)}</dd>" for k, v in facts)
        elig = "".join(f"<li>{core.esc(e)}</li>" for e in g["eligibility"]) or "<li>Not listed</li>"
        banner = core.notice_banner(f"Closed. The response deadline was {core.fmt_long(date.fromisoformat(g['closeDate']))}.") if closed else ""
        body = (f'<p><a href="/opportunities/">All notices</a></p><p style="text-transform:uppercase;font-size:12px">Grant · grants.gov</p><h1>{core.esc(g["title"])}</h1>{banner}'
                f'<p>{core.esc(g["summary"])}</p><p>The official notice may be longer and may have been amended. Read it before you rely on this page. '
                f'<a href="https://www.grants.gov/search-results-detail/{g["sourceId"]}" rel="noopener noreferrer" target="_blank">Official notice (opens in a new tab)</a></p>'
                f"<dl>{dl}</dl><h2>Eligibility</h2><ul>{elig}</ul>"
                "<p style='font-size:13px'>Independent directory by DRV Staffing LLC. Not a government website. This product uses the Grants.gov API but is not endorsed or certified by the U.S. Department of Health and Human Services.</p>")
        core.status_page(site, f"opportunities/{gid}", f"{g['title']} · Northline", body, g["summary"][:200] or g["title"])
        items += f'<li><a href="/opportunities/{gid}/">{core.esc(g["title"])}</a> — {core.esc(g["agency"])}; posted {core.fmt_short(date.fromisoformat(g["postedDate"]))}; ' \
                 f'{"closed" if closed else "closes " + (core.fmt_short(date.fromisoformat(g["closeDate"])) if g["closeDate"] else "date not listed")}</li>'
    body = (f"<h1>Newly posted grants</h1><p>Updated <strong>{core.fmt_long(today)}</strong> from the Grants.gov API. Grants posted since the monthly snapshot "
            f"({len(rows)} so far) are listed here with their own pages. Read the official notice before applying.</p><ul>{items or '<li>None yet.</li>'}</ul>"
            "<p style='font-size:13px'>This product uses the Grants.gov API but is not endorsed or certified by the U.S. Department of Health and Human Services.</p>")
    core.status_page(site, "new-grants", "Newly posted grants · Northline", body, f"Federal grants posted on Grants.gov since the last monthly snapshot, updated {core.fmt_long(today)}.")
