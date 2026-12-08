"""Cashback Finder: date-driven refresh of the verified offer catalog.

No new rates are added automatically (rates are only copied from an issuer page after a human-style
verification). Each day the cron recomputes status from the published dates on the record:
upcoming -> live on the start date, "Activate by" -> "Activation closed" after the deadline,
"Ends today" on the last day, and Ended after the end date. Ended offers keep their pages with a note.
It also rechecks each official page and flags offers whose official page is gone (HTTP 404/410).
"""
from __future__ import annotations

import json
import re
from datetime import date

from lib import core


def fetch(state: core.State):
    import zipfile
    with zipfile.ZipFile(core.ROOT / "zips" / "cashback-finder.zip") as zf:
        offers = json.loads(zf.read("offers.json"))["offers"]
    links = state.load("links.json", {})
    for o in offers:
        url = o.get("officialUrl")
        if not url:
            continue
        try:
            core.fetch(url, timeout=30, retries=0, headers={"Accept": "text/html"})
            code = 200
        except RuntimeError as e:
            m = re.search(r"HTTP Error (\d+)", str(e))
            code = int(m.group(1)) if m else 0
        links[o["id"]] = {"url": url, "code": code, "checked": core.today_et().isoformat()}
    state.save("links.json", links)
    dead = [k for k, v in links.items() if v["code"] in (404, 410)]
    return {"checked": len(links), "gone": dead}


def _status(o: dict, today: date) -> str:
    end = date.fromisoformat(o["expiresOn"]) if o.get("expiresOn") else None
    start = date.fromisoformat(o["startsOn"]) if o.get("startsOn") else None
    if end and end < today:
        return "expired"
    if start and start > today:
        return "upcoming"
    return "active"


def _pills(block: str, o: dict, today: date, st: str) -> str:
    m = re.search(r'<div class="pills">(.*?)</div>', block, re.S)
    if not m:
        return block
    pills = m.group(1)
    if st == "expired":
        new = '<span class="pill ended">Ended</span>'
    else:
        new = pills
        if st == "active":
            new = new.replace('<span class="pill later">Upcoming</span>', '<span class="pill live">Verified</span>')
        new = re.sub(r'<span class="pill soon">Ends today</span>', "", new)
        act = o.get("activationDeadline")
        if act and date.fromisoformat(act) < today:
            new = re.sub(r'<span class="pill soon">Activate by [^<]*</span>', '<span class="pill ended">Activation closed</span>', new)
        if o.get("expiresOn") == today.isoformat() and "Ends today" not in new:
            new += '<span class="pill soon">Ends today</span>'
    return block[: m.start(1)] + new + block[m.end(1):]


def render(site: core.Site):
    today = site.today
    data = json.loads(site.read("offers.json"))
    links = site.state.load("links.json", {})
    by_id = {o["id"]: o for o in data["offers"]}
    status = {oid: _status(o, today) for oid, o in by_id.items()}
    art_re = re.compile(r'<article class="offer" id="([^"]+)"[^>]*>.*?</article>', re.S)
    for f in site.out.rglob("*.html"):
        rel = f.relative_to(site.out).as_posix()
        page = f.read_text(encoding="utf-8")
        def fix(m):
            o = by_id.get(m.group(1))
            return _pills(m.group(0), o, today, status[o["id"]]) if o else m.group(0)
        new = art_re.sub(fix, page)
        parts = rel.split("/")
        if len(parts) == 3 and parts[0] == "offers" and parts[1] in by_id:
            o = by_id[parts[1]]
            msg = None
            if status[o["id"]] == "expired" and "(ended)" not in o["title"].lower() and "Ended." not in o.get("terms", ""):
                msg = f"This offer ended on {core.fmt_long(date.fromisoformat(o['expiresOn']))}. It stays here for reference."
            lk = links.get(o["id"])
            if lk and lk.get("code") in (404, 410):
                msg = (msg + " " if msg else "") + f"The official page returned HTTP {lk['code']} when we rechecked it on {lk['checked']}. Confirm on the issuer's site before relying on this offer."
            new = core.insert_after_h1(new, core.notice_banner(msg), "status") if msg else core.insert_after_h1(new, "", "status")
        if new != page:
            site.write(rel, new)
    changed = False
    for o in data["offers"]:
        if o.get("status") != status[o["id"]]:
            o["status"] = status[o["id"]]
            changed = True
    if changed:
        from collections import Counter
        data["counts"]["byStatus"] = dict(Counter(o["status"] for o in data["offers"]))
        site.write("offers.json", json.dumps(data, ensure_ascii=False, separators=(",", ":")))
