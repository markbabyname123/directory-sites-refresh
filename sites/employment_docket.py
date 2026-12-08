"""Employment Docket: daily EEOC lawsuit announcements.

Source: the EEOC newsroom RSS feed (https://www.eeoc.gov/rss/newsroom, US government work; the
/newsroom/search pages are disallowed by robots.txt and are never fetched) plus each announcement page it links to.
An announcement counts as a filing only when its title says the EEOC sues/charges and its text names the caption and
docket number ("EEOC v. X, Case No. 1:26-cv-00001") and the court. Settlements and consent decrees are skipped.
New filings get a case page, a row on the home list, an archive-by-date page, an RSS item and a sitemap entry.
CourtListener (needs a token) and state-court feeds stay pending, as on the original build.
"""
from __future__ import annotations

import html as htmlmod
import json
import re
import zipfile
from datetime import date
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree as ET

from lib import core

STATE_CODES = {"Alabama": "AL", "Alaska": "AK", "Arizona": "AZ", "Arkansas": "AR", "California": "CA", "Colorado": "CO", "Connecticut": "CT", "Delaware": "DE", "District of Columbia": "DC", "Florida": "FL", "Georgia": "GA", "Hawaii": "HI", "Idaho": "ID", "Illinois": "IL", "Indiana": "IN", "Iowa": "IA", "Kansas": "KS", "Kentucky": "KY", "Louisiana": "LA", "Maine": "ME", "Maryland": "MD", "Massachusetts": "MA", "Michigan": "MI", "Minnesota": "MN", "Mississippi": "MS", "Missouri": "MO", "Montana": "MT", "Nebraska": "NE", "Nevada": "NV", "New Hampshire": "NH", "New Jersey": "NJ", "New Mexico": "NM", "New York": "NY", "North Carolina": "NC", "North Dakota": "ND", "Ohio": "OH", "Oklahoma": "OK", "Oregon": "OR", "Pennsylvania": "PA", "Rhode Island": "RI", "South Carolina": "SC", "South Dakota": "SD", "Tennessee": "TN", "Texas": "TX", "Utah": "UT", "Vermont": "VT", "Virginia": "VA", "Washington": "WA", "West Virginia": "WV", "Wisconsin": "WI", "Wyoming": "WY", "Puerto Rico": "PR", "Guam": "GU"}
CAPTION = re.compile(r"\(\s*(EEOC v\.[^()]*?),\s*(?:Civil Action|Civil Case|Case)?\s*(?:No\.|Number)\s*([0-9]{1,2}:[0-9]{2}-cv-[0-9]+(?:-[A-Za-z0-9]+)*)[^)]*\)\s*in the (U\.S\. District Court for the [^.,]*?(?:District of [A-Za-z ]+|District of Columbia))", re.S)
CLAIMS = [("age", "ADEA"), ("disab", "ADA"), ("sex", "Title VII"), ("race", "Title VII"), ("religio", "Title VII"), ("national origin", "Title VII"), ("pregnan", "PDA"), ("retaliat", "retaliation")]
UA_NOTE = "EEOC newsroom lawsuit announcement"


def _known():
    with zipfile.ZipFile(core.ROOT / "zips" / "employment-docket.zip") as zf:
        d = json.loads(zf.read("data/cases.json"))
    cases = d["cases"] if "cases" in d else d.get("rows", [])
    return {c["source_url"] for c in cases}, {c["id"] for c in cases}


def parse_release(url: str, title: str, pub: date, body_html: str):
    t = htmlmod.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body_html)))
    m = CAPTION.search(t)
    if not m:
        return None
    caption = re.sub(r"\s+", " ", m.group(1)).strip().rstrip(",")
    docket = m.group(2)
    court = m.group(3).strip()
    st = next((s for s in sorted(STATE_CODES, key=len, reverse=True) if s in court), None)
    first = t[: t.find(" — ") + 400] if " — " in t[:200] else t[:500]
    lower = (title + " " + t[:1500]).lower()
    claims = sorted({label for k, label in CLAIMS if k in lower})
    defendants = [re.sub(r",?\s*(dba|d/b/a|formerly).*$", "", caption.split("v.", 1)[1].strip(), flags=re.I).strip()]
    return {"id": "eeoc-" + docket.replace(":", "-").lower(), "case_name": caption, "announcement_title": title, "court": court,
            "docket_number": docket, "date_filed": pub.isoformat(), "state": STATE_CODES.get(st), "state_name": st,
            "claims": claims, "defendants": defendants, "source_url": url,
            "summary": f"The EEOC announced a lawsuit captioned {caption} ({docket}) in the {court}. These are allegations in an agency announcement, not findings."}


def fetch(state: core.State):
    known_urls, known_ids = _known()
    rows = state.load("cases.json", {})
    raw = core.fetch("https://www.eeoc.gov/rss/newsroom", timeout=60)
    root = ET.fromstring(raw)
    seen = state.load("seen.json", {})
    new = 0
    for it in root.iter("item"):
        url = (it.findtext("link") or "").strip()
        te = it.find("title")
        title = htmlmod.unescape(re.sub(r"<[^>]+>", "", "".join(te.itertext()) if te is not None else "")).strip()
        if not url or url in known_urls or url in seen:
            continue
        if not re.search(r"\b(sues?|charges?)\b", title, re.I) or re.search(r"\b(settle|pay|resolve|consent decree|agrees)\b", title, re.I):
            seen[url] = "not-a-filing"
            continue
        try:
            pub = parsedate_to_datetime(it.findtext("pubDate")).date()
            page = core.fetch(url, timeout=60).decode("utf-8", "replace")
        except Exception as e:
            core.log(f"   {url}: {str(e)[:100]}")
            continue
        i = page.find("field--name-body")
        rec = parse_release(url, title, pub, page[i:i + 20000] if i >= 0 else page)
        if not rec or rec["id"] in known_ids:
            seen[url] = "unparsed"
            continue
        rows[rec["id"]] = rec
        seen[url] = "ok"
        new += 1
        core.time.sleep(1)
    state.save("cases.json", rows)
    state.save("seen.json", seen)
    state.save("status.json", {"checked": core.now_utc().isoformat(), "new": new})
    return {"new": new, "total_new": len(rows)}


CLAIM_LINK = '<a href="/claims/discrimination/">Discrimination and retaliation</a>'


def _case_page(site, tpl, c):
    p = tpl
    old = re.search(r'/cases/(eeoc-[^/]+)/', p).group(1)
    p = p.replace(old, c["id"])
    old_url = re.search(r'isBasedOn": "([^"]+)"', p).group(1)
    p = p.replace(old_url, c["source_url"])
    cap, summ = core.esc(c["case_name"]), core.esc(c["summary"])
    p = re.sub(r"<title>.*?</title>", f"<title>{cap} · Employment Docket</title>", p, count=1, flags=re.S)
    for pat in (r'(<meta name="description" content=")[^"]*(")', r'(<meta property="og:description" content=")[^"]*(")'):
        p = re.sub(pat, lambda m: m.group(1) + summ + m.group(2), p)
    p = re.sub(r'(<meta property="og:title" content=")[^"]*(")', lambda m: m.group(1) + cap + m.group(2), p)
    p = re.sub(r'("headline": )"[^"]*"', lambda m: m.group(1) + json.dumps(c["case_name"]), p)
    p = re.sub(r'("description": )"[^"]*"', lambda m: m.group(1) + json.dumps(c["summary"]), p, count=1)
    p = re.sub(r'("datePublished": )"[^"]*"', lambda m: m.group(1) + f'"{c["date_filed"]}"', p)
    p = re.sub(r'("dateModified": )"[^"]*"', lambda m: m.group(1) + f'"{core.now_utc().isoformat()}"', p)
    main = ('<main id="main" class="wrap">\n<article class="prose">\n'
            f'  <p class="kicker">{core.esc(c["announcement_title"])}</p>\n  <h1>{cap}</h1>\n  <p class="chips"><span class="chip stamp">Allegation</span></p>\n  <p>{summ}</p>\n'
            '  <dl class="facts">\n'
            f'    <dt>Court</dt><dd>{core.esc(c["court"])}</dd>\n    <dt>Docket number</dt><dd>{core.esc(c["docket_number"])}</dd>\n'
            f'    <dt>Date filed</dt><dd><time datetime="{c["date_filed"]}">{core.fmt_short(date.fromisoformat(c["date_filed"]))}</time><br><span class="hint">Date of the EEOC press release. The release says the agency filed suit; the court filing date may be earlier.</span></dd>\n'
            f'    <dt>Claim type</dt><dd>{CLAIM_LINK}</dd>\n'
            + (f'    <dt>State</dt><dd>{core.esc(c["state_name"])}</dd>\n' if c.get("state_name") else "")
            + f'    <dt>Source</dt><dd>{UA_NOTE}</dd>\n    <dt>Last updated</dt><dd><time datetime="{core.now_utc().isoformat()}">{core.now_utc().isoformat()}</time></dd>\n  </dl>\n'
            '  <h2>Parties on the caption</h2>\n  <p class="hint">Names are taken from the case caption in the source. People who are not named there are not added.</p>\n'
            f'  <table><thead><tr><th>Role as listed</th><th>Name</th></tr></thead><tbody><tr><td>Plaintiff on the case caption</td><td>EEOC</td></tr><tr><td>Defendant on the case caption</td><td>{core.esc(c["defendants"][0])}</td></tr></tbody></table>\n'
            '  <h2>Counsel</h2>\n  <p>Counsel of record was not included in the public record retrieved for this row.</p>\n'
            '  <h2>Record</h2>\n'
            f'  <p><a href="{core.esc(c["source_url"])}">Source: {UA_NOTE}</a> · <a href="https://www.courtlistener.com/?type=d&amp;q=docketNumber%3A%22{core.esc(c["docket_number"])}%22">Search this docket number on CourtListener</a></p>\n'
            '  <p class="hint">CourtListener search results appear only if someone has already added the docket to the RECAP Archive. This site does not buy PACER documents.</p>\n'
            '  <p><a href="/corrections/">Request a correction</a></p>\n</article>\n\n  </main>')
    return re.sub(r"<main id=\"main\".*?</main>", lambda m: main, p, count=1, flags=re.S)


def render(site: core.Site):
    rows = site.state.load("cases.json", {})
    status = site.state.load("status.json", {})
    if not status:
        return
    today = site.today
    new = [c for c in sorted(rows.values(), key=lambda c: c["date_filed"], reverse=True) if not site.exists(f"cases/{c['id']}/index.html") or True]
    tpl = site.read("cases/eeoc-1-26-cv-03670/index.html") if site.exists("cases/eeoc-1-26-cv-03670/index.html") else None
    if not tpl or not new:
        _source_status(site, status, len(rows))
        return
    home = site.read("index.html")
    home = re.sub(r"<!--dr:cases-->.*?<!--dr:cases-->", "", home, flags=re.S)
    art_tpl = re.search(r'<article class="filing".*?</article>', home, re.S).group(0)
    arts, by_date = "", {}
    for c in new:
        site.add_page(f"/cases/{c['id']}/", _case_page(site, tpl, c))
        by_date.setdefault(c["date_filed"], []).append(c)
        text = f"{c['case_name']} {c['announcement_title']} {c['defendants'][0]} {c['docket_number']}".lower()
        arts += (f'<article class="filing" data-date="{c["date_filed"]}" data-state="{c.get("state") or ""}" data-district="" data-claims="discrimination" data-class="false" data-text="{core.esc(text)}">\n'
                 f'  <time datetime="{c["date_filed"]}">{core.fmt_short(date.fromisoformat(c["date_filed"]))}</time>\n  <div>\n'
                 f'    <h2><a href="/cases/{c["id"]}/">{core.esc(c["case_name"])}</a></h2>\n    <p class="meta">{core.esc(c["court"])} · {core.esc(c["docket_number"])}</p>\n'
                 f'    <div class="chips">{CLAIM_LINK.replace("<a ", "<a class=\"chip\" ")}<span class="chip">{UA_NOTE}</span><span class="chip stamp">Allegation</span></div>\n  </div>\n'
                 f'  <div class="docket">{core.esc(c["docket_number"])}</div>\n</article>\n')
    first = home.find('<article class="filing"')
    home = home[:first] + "<!--dr:cases-->" + arts + "<!--dr:cases-->" + home[first:]
    total = len(re.findall(r'<article class="filing"', home))
    home = re.sub(r"<span data-count>\d+</span> shown", f"<span data-count>{total}</span> shown", home)
    home = re.sub(r"This archive holds <strong>\d+</strong> U\.S\. employment lawsuit filings, dated [^.]*?\d{4}–[A-Z][a-z]{2} \d{1,2}, \d{4}\.",
                  f"This archive holds <strong>{total}</strong> U.S. employment lawsuit filings, dated Aug 5, 2026–{core.fmt_short(date.fromisoformat(new[0]['date_filed']))}.", home)
    home = re.sub(r"<li>In archive: \d+</li>", f"<li>In archive: {total}</li>", home)
    home = re.sub(r"<li>As of [\d-]+</li>", f"<li>As of {today.isoformat()}</li>", home)
    from datetime import timedelta
    lo = today - timedelta(days=30)
    arts_all = re.findall(r'<article class="filing" data-date="([\d-]+)"[^>]*data-claims="([^"]*)"', home)
    recent = [(d, c) for d, c in arts_all if date.fromisoformat(d) >= lo]
    home = re.sub(r"In the last 30 days \([^)]*\) the live sources contributed <strong>\d+</strong>",
                  f"In the last 30 days ({core.fmt_short(lo)}–{core.fmt_short(today)}) the live sources contributed <strong>{len(recent)}</strong>", home)
    home = re.sub(r"<li>Last 30 days: \d+</li>", f"<li>Last 30 days: {len(recent)}</li>", home)
    if recent:
        home = re.sub(r'<p class="note">No filing in the live sources is dated in the last 30 days\..*?</p>',
                      '<p class="note">Federal district dockets from CourtListener are waiting on an API token. EEOC lawsuit announcements are read daily. The list below is every filing in the archive, with its own date.</p>', home, flags=re.S)
    for slug in ("wage-and-hour", "discrimination", "fmla", "erisa", "warn-act", "labor-relations", "other-labor"):
        k = sum(1 for _, c in recent if slug in c.split())
        home = re.sub(r'(<a href="/claims/' + slug + r'/">[^<]*</a></td><td>)\d+(</td>)', lambda m: m.group(1) + str(k) + m.group(2), home)
    site.write("index.html", home)
    # archive pages
    for d, cs in by_date.items():
        arts_d = "".join(f'<article class="filing"><time datetime="{d}">{core.fmt_long(date.fromisoformat(d))}</time><div><h2><a href="/cases/{c["id"]}/">{core.esc(c["case_name"])}</a></h2><p class="meta">{core.esc(c["court"])} · {core.esc(c["docket_number"])}</p></div></article>' for c in cs)
        ref = site.read("archive/2026-10-22/index.html")
        page = re.sub(r"<main id=\"main\">.*?</main>", lambda m: f'<main id="main">\n<div class="wrap"><p class="crumbs"><a href="/archive/">Archive</a></p><h1>Filings dated {core.fmt_long(date.fromisoformat(d))}</h1><p>{len(cs)} filing{"s" if len(cs) != 1 else ""} in this collection with a public filing date of {core.fmt_long(date.fromisoformat(d))}. Allegations only.</p>{arts_d}</div>\n</main>', ref, count=1, flags=re.S)
        page = core.set_canonical(page, f"{site.origin}/archive/{d}/")
        page = core.set_title_desc(page, title=f"Filings dated {core.fmt_long(date.fromisoformat(d))} · Employment Docket")
        site.add_page(f"/archive/{d}/", page)
    arch = site.read("archive/index.html")
    arch = re.sub(r"<!--dr:days-->.*?<!--dr:days-->", "", arch, flags=re.S)
    li = "".join(f'<li><a href="/archive/{d}/">{core.fmt_long(date.fromisoformat(d))}</a> — {len(cs)} filing{"s" if len(cs) != 1 else ""}</li>' for d, cs in sorted(by_date.items(), reverse=True))
    arch = arch.replace('<ul class="archive-list">', '<ul class="archive-list"><!--dr:days-->' + li + "<!--dr:days-->", 1)
    site.write("archive/index.html", arch)
    # feed
    feed = site.read("feed.xml")
    feed = re.sub(r"<!--dr:items-->.*?<!--dr:items-->", "", feed, flags=re.S)
    items = "".join(f"<item><title>{core.esc(c['case_name'])}</title><link>{site.origin}/cases/{c['id']}/</link><guid>{site.origin}/cases/{c['id']}/</guid><pubDate>{c['date_filed']}</pubDate><description>{core.esc(c['summary'])}</description></item>" for c in new)
    feed = feed.replace("<item>", "<!--dr:items-->" + items + "<!--dr:items--><item>", 1)
    feed = re.sub(r"<lastBuildDate>.*?</lastBuildDate>", f"<lastBuildDate>{core.now_utc().isoformat()}</lastBuildDate>", feed)
    site.write("feed.xml", feed)
    _source_status(site, status, len(rows))


def _source_status(site, status, n):
    try:
        js = json.loads(site.read("data/source-status.json"))
    except Exception:
        return
    for s in js["sources"]:
        if s["id"] == "eeoc":
            s["detail"] = (f"Daily: the EEOC newsroom RSS feed is read each day. {n} new lawsuit-filing announcement(s) added since the Nov 30, 2026 snapshot. "
                           "Settlement announcements are not included. The newsroom search pages are not fetched (robots.txt).")
    js["generated_at"] = core.now_utc().isoformat()
    site.write("data/source-status.json", json.dumps(js, indent=2, ensure_ascii=False))
