"""Business Bankruptcy Tracker: new U.S. business bankruptcy records every day.

Sources (both free and public, same as the original pipeline):
- SEC EDGAR full-text search for 8-K filings that list Item 1.03 (Bankruptcy or Receivership). SEC fair-access
  rules: declared User-Agent, well under 10 requests a second.
- Each bankruptcy court's free CM/ECF public RSS feed (rss_outside.pl). Chapter 9, 11 and 15 cases are kept;
  chapter 7 only when the caption looks like a business; chapters 12 and 13 and adversary cases are dropped.
Claims-agent sites (Kroll, Epiq, Stretto, Omni) are never fetched. Rows already published are never removed.
New records get a static page, a row in the search index (filings-index.json), the RSS feed and the sitemap.
"""
from __future__ import annotations

import html as htmlmod
import json
import re
import time
import urllib.parse
import zipfile
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree as ET

from lib import core

ENTITY = re.compile(r"\b(inc|incorporated|llc|l\.l\.c|corp|corporation|co|company|ltd|limited|lp|l\.p|llp|pllc|pc|p\.c|plc|trust|holdings?|group|partners|partnership|association|assn|enterprises?|industries|services|bank|church|ministries|foundation|hospital|dba|d/b/a)\b\.?", re.I)
PETITION = re.compile(r"(voluntary petition|involuntary petition|petition for recognition|chapter 15 petition)", re.I)
STATES = {"AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming", "PR": "Puerto Rico", "GU": "Guam", "VI": "U.S. Virgin Islands", "MP": "Northern Mariana Islands"}


# Courts whose CM/ECF host differs from the court id stored in the published index (the old id does not resolve),
# and courts that publish no public RSS feed at all (404). Case ids keep the stored court id.
HOST_ALIAS = {"arb": "areb", "nebraskab": "neb"}
NO_FEED = {"txsb"}


def _snapshot_index():
    with zipfile.ZipFile(core.ROOT / "zips" / "bankruptcy-tracker-usa.zip") as zf:
        return json.loads(zf.read("filings-index.json"))


def _courts(index):
    courts = {}
    for r in index:
        if r.get("court_id") and r.get("district_name"):
            courts[r["court_id"]] = {"district_name": r["district_name"], "district_slug": r["district_slug"],
                                     "state": r["state"], "state_name": r["state_name"]}
    return courts


def fetch(state: core.State):
    index = _snapshot_index()
    known = {r["id"] for r in index}
    added = state.load("records.json", [])
    have = {r["id"] for r in added} | known
    courts = _courts(index)
    extra = state.load("courts.json", {})
    courts.update(extra)
    report = {"rss_ok": 0, "rss_failed": {}, "sec": 0, "new": 0}
    # ---- court RSS
    for cid, c in sorted(courts.items()):
        if cid in NO_FEED:
            continue
        url = f"https://ecf.{HOST_ALIAS.get(cid, cid)}.uscourts.gov/cgi-bin/rss_outside.pl"
        try:
            raw = core.fetch(url, timeout=45, retries=1)
            if not raw.strip():  # some courts return an empty body when they have no new entries
                report["rss_ok"] += 1
                continue
            root = ET.fromstring(raw)
        except Exception as e:
            report["rss_failed"][cid] = str(e)[-120:]
            continue
        report["rss_ok"] += 1
        for item in root.iter("item"):
            title = (item.findtext("title") or "").strip()
            desc = htmlmod.unescape(item.findtext("description") or "")
            m = re.match(r"(\d{1,2}-\d{4,6})\s+(.*)$", title)
            if not m:
                continue
            case, debtor = m.group(1), re.sub(r"\s+", " ", m.group(2)).strip()
            typ = re.search(r"Type:\s*(\w+)", desc)
            ch = re.search(r"Chapter:\s*(\d+)", desc)
            if not typ or typ.group(1).lower() != "bk" or not ch:
                continue
            chapter = ch.group(1)
            if chapter in ("12", "13"):
                continue
            is_entity = bool(ENTITY.search(debtor))
            if chapter == "7" and not is_entity:
                continue
            if chapter not in ("7", "9", "11", "15"):
                continue
            rid = f"rss-{cid}-{case}"
            if rid in have:
                continue
            try:
                when = parsedate_to_datetime(item.findtext("pubDate")).astimezone(core.ET).date()
            except Exception:
                when = core.today_et()
            entry = re.search(r"\[([^\]]+)\]", desc)
            trustee = re.search(r"Trustee:\s*([^\[]+?)\s*(?:\[|$)", desc)
            petition = bool(entry and PETITION.search(entry.group(1)))
            rec = {"id": rid, "debtor": debtor, "chapter": chapter,
                   "subchapter_v": bool(re.search(r"subchapter v", desc, re.I)), "receivership": False,
                   "state": c["state"], "state_name": c["state_name"], "court_id": cid,
                   "district_name": c["district_name"], "district_slug": c["district_slug"],
                   "sort_date": when.isoformat(), "date_label": "Petition" if petition else "Activity",
                   "filing_date": when.isoformat() if petition else None, "case_number": case,
                   "industry": None, "sic": None, "liabilities": None, "source": "uscourts_rss",
                   "source_label": "U.S. courts public RSS", "petition_seen": petition,
                   "_entity": is_entity, "_entry": entry.group(1).strip() if entry else "",
                   "_trustee": re.sub(r"_\d+", "", trustee.group(1)).strip() if trustee else "",
                   "_docket": (item.findtext("link") or "").strip(), "_feed": url, "_seen": core.today_et().isoformat()}
            added.append(rec)
            have.add(rid)
            report["new"] += 1
        time.sleep(0.3)
    # ---- SEC 8-K Item 1.03
    sics = {r["sic"]: r["industry"] for r in index if r.get("sic") and r.get("industry")}
    start = (core.today_et() - timedelta(days=10)).isoformat()
    q = urllib.parse.urlencode({"q": '"Item 1.03"', "forms": "8-K", "dateRange": "custom", "startdt": start,
                                "enddt": core.today_et().isoformat()})
    try:
        data = core.fetch_json("https://efts.sec.gov/LATEST/search-index?" + q, headers={"User-Agent": core.SEC_UA})
        for h in data.get("hits", {}).get("hits", []):
            s = h["_source"]
            if "1.03" not in (s.get("items") or []) or s.get("root_forms", [""])[0] != "8-K":
                continue
            adsh = s["adsh"]
            rid = f"sec-{adsh}"
            if rid in have:
                continue
            name = re.sub(r"\s*\(CIK \d+\)\s*$", "", s["display_names"][0])
            name = re.sub(r"\s*\([A-Z0-9,\s.-]+\)\s*$", "", name).strip()
            cik = s["ciks"][0]
            doc = h["_id"].split(":", 1)[1]
            folder = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{adsh.replace('-', '')}"
            text = ""
            try:
                time.sleep(0.25)
                raw = core.fetch(f"{folder}/{doc}", headers={"User-Agent": core.SEC_UA}, timeout=60).decode("utf-8", "replace")
                text = htmlmod.unescape(re.sub(r"<[^>]+>", " ", raw))
                text = re.sub(r"\s+", " ", text)
            except Exception:
                pass
            i = text.lower().find("item 1.03")
            body = text[i: i + 2500] if i >= 0 else ""
            chm = re.search(r"chapter\s+(7|9|11|15)\b", body, re.I)
            court = re.search(r"(United States Bankruptcy Court for the [A-Z][A-Za-z .]+?)(?:\s*\(|,|\.)", body)
            st = (s.get("biz_states") or [None])[0]
            sentence = ""
            if body:
                parts = re.split(r"(?<=[.])\s+", body)
                sentence = " ".join(parts[1:3])[:600] if len(parts) > 1 else body[:600]
            rec = {"id": rid, "debtor": name, "chapter": chm.group(1) if chm else None,
                   "subchapter_v": bool(re.search(r"subchapter v", body, re.I)),
                   "receivership": bool(re.search(r"\breceiver(ship)?\b", body, re.I)) and not chm,
                   "state": st if st in STATES else None, "state_name": STATES.get(st), "court_id": None,
                   "district_name": None, "district_slug": None, "sort_date": s["file_date"], "date_label": "8-K filed",
                   "filing_date": s["file_date"], "case_number": None, "industry": sics.get((s.get("sics") or [None])[0]),
                   "sic": (s.get("sics") or [None])[0], "liabilities": None, "source": "sec_edgar",
                   "source_label": "SEC EDGAR 8-K Item 1.03", "petition_seen": False,
                   "_doc": f"{folder}/{doc}", "_index_url": f"{folder}/{adsh}-index.html", "_court": court.group(1) if court else "",
                   "_sentence": sentence, "_seen": core.today_et().isoformat()}
            added.append(rec)
            have.add(rid)
            report["sec"] += 1
            report["new"] += 1
    except Exception as e:
        report["sec_error"] = str(e)[:200]
    state.save("records.json", added)
    state.save("source-status.json", {"checked": core.now_utc().isoformat(), **report})
    return {k: (v if not isinstance(v, dict) else len(v)) for k, v in report.items()}


# ------------------------------------------------------------------ render
def _fmt(d: str | None) -> str:
    return core.fmt_short(date.fromisoformat(d)) if d else "Not in source"


def _public(rec):
    return {k: v for k, v in rec.items() if not k.startswith("_")}


def render(site: core.Site):
    added = site.state.load("records.json", [])
    status = site.state.load("source-status.json", {})
    index = json.loads(site.read("filings-index.json"))
    have = {r["id"] for r in index}
    new = [r for r in added if r["id"] not in have]
    if not new and not status:
        p2 = _dataset_jsonld(site.read("index.html"), site, index, status)
        site.write("index.html", p2)
        return
    tpl_rss = site.read("filings/rss-akb-26-00190/index.html")
    tpl_sec = site.read("filings/sec-0001171843-26-007728/index.html")
    for r in new:
        page = _page(site, r, tpl_rss if r["source"] == "uscourts_rss" else tpl_sec)
        site.add_page(f"/filings/{r['id']}/", page)
    if new:
        merged = [_public(r) for r in new] + index
        merged.sort(key=lambda r: (r.get("sort_date") or ""), reverse=True)
        site.write("filings-index.json", json.dumps(merged, ensure_ascii=False, separators=(",", ":")))
        _feed(site, new)
        index = merged
    _home(site, index, status)


def _dl(rows):
    cell = '<div class="bg-card px-3 py-2"><dt class="text-xs text-muted-foreground">{}</dt><dd class="text-sm">{}</dd></div>'
    return '<dl class="mt-6 grid grid-cols-1 gap-px overflow-hidden rounded-md border border-border bg-border sm:grid-cols-2">' + "".join(cell.format(core.esc(a), core.esc(b)) for a, b in rows) + "</dl>"


def _page(site, r, tpl):
    tpl = core.strip_next_runtime(tpl)
    badges = re.findall(r'<span data-slot="badge"[^>]*>[^<]*</span>', tpl)
    def badge(i, text):
        b = badges[min(i, len(badges) - 1)]
        return re.sub(r">[^<]*</span>$", ">" + core.esc(text) + "</span>", b)
    btns = re.findall(r'<a href="[^"]*" rel="noreferrer" type="button"[^>]*>[^<]*</a>', tpl)
    def button(i, href, text):
        b = btns[min(i, len(btns) - 1)]
        b = re.sub(r'href="[^"]*"', f'href="{core.esc(href)}"', b, count=1)
        return re.sub(r">[^<]*</a>$", ">" + core.esc(text) + "</a>", b)
    ch = f"Chapter {r['chapter']}" if r.get("chapter") else ("Receivership" if r.get("receivership") else "Chapter not stated")
    title = f"{r['debtor']} — {ch}"
    st_slug = (r.get("state_name") or "").lower().replace(" ", "-")
    crumbs = '<p class="text-sm text-muted-foreground"><a class="text-primary hover:underline" href="/filings/">Filings</a>' + (
        f' · <a class="text-primary hover:underline" href="/states/{st_slug}/">{core.esc(r["state_name"])}</a>' if r.get("state_name") else "") + "</p>"
    kicker = f'<p class="kicker mt-4 text-destructive">{core.esc(r["source_label"])}</p>'
    h1 = f'<h1 class="mt-2 font-heading text-4xl leading-tight">{core.esc(r["debtor"])}</h1>'
    bl = [badge(0, ch)] + ([badge(1, r["state"])] if r.get("state") else []) + ([badge(2, r["case_number"])] if r.get("case_number") else [])
    if r.get("subchapter_v"):
        bl.append(badge(2, "Subchapter V"))
    badges_html = '<div class="mt-3 flex flex-wrap gap-2">' + "".join(bl) + "</div>"
    paras = []
    if r["source"] == "uscourts_rss":
        paras.append("The court caption contains a business-entity marker such as Inc., LLC, Corp., Ltd., or LP. The state is the state of the bankruptcy court."
                     if r.get("_entity") else "The court caption has no business-entity marker. Chapter 9, 11 and 15 captions are kept as published.")
        paras.append("The date above is the docket entry for a petition on the court's public RSS feed." if r.get("petition_seen")
                     else "The petition date is not in the public RSS window we saved. The date above is the latest docket activity on that feed, not a filing date.")
        rows = [("Chapter", ch), ("Court", f"United States Bankruptcy Court, {r['district_name']}"), ("District", r["district_name"]),
                ("State", f"{r['state_name']} ({r['state']})"), ("Case number", r["case_number"]),
                ("Date", f"{_fmt(r['sort_date'])} · {r['date_label']}"), ("8-K filed", "Not in source"),
                ("Last RSS activity", _fmt(r["sort_date"])), ("Industry", "Not in source"), ("SIC", "Not in source"),
                ("Liabilities", "Not in source"), ("Trustee", r.get("_trustee") or "Not in source")]
        src_text = r.get("_entry") or ""
        note = "Free CM/ECF public RSS. The feed only carries recent docket entries, usually the last 12 or 24 hours, and this row is kept after the feed rolls forward."
        links = button(0, r["_feed"], "Open source") + (button(1, r["_docket"], "Court docket link") if r.get("_docket") else "")
        fine = '<ul class="mt-3 space-y-1 text-xs text-muted-foreground"><li>Court docket link: Opening this link may require a PACER login, and PACER may charge a fee. The metadata on this page came from the court&#x27;s free public RSS feed.</li></ul>' if r.get("_docket") else ""
        based = r["_feed"]
    else:
        paras.append("The debtor is the SEC registrant that filed the 8-K. The state is the business-address state on the filing.")
        paras.append("The date above is the day the 8-K was filed with the SEC, not necessarily the petition date.")
        rows = [("Chapter", ch), ("Court", r.get("_court") or "Not in source"), ("State", f"{r['state_name']} ({r['state']})" if r.get("state") else "Not in source"),
                ("Date", f"{_fmt(r['sort_date'])} · 8-K filed"), ("8-K filed", _fmt(r["filing_date"])),
                ("Industry", r.get("industry") or "Not in source"), ("SIC", r.get("sic") or "Not in source"), ("Liabilities", "Not in source")]
        src_text = r.get("_sentence") or ""
        note = "SEC EDGAR full-text search for 8-K filings whose item list includes 1.03. The text above is copied from the filing."
        links = button(0, r["_doc"], "Open source") + button(1, r["_index_url"], "Filing index")
        fine = ""
        based = r["_doc"]
    ld = json.dumps({"@context": "https://schema.org", "@type": "Report", "headline": title, "datePublished": r["sort_date"],
                     "url": f"/filings/{r['id']}/", "about": {"@type": "Organization", "name": r["debtor"]}, "isBasedOn": based,
                     "description": (src_text or ch)[:300]}, ensure_ascii=False)
    body = (f'<article class="mx-auto max-w-3xl px-4 py-8"><script type="application/ld+json">{ld}</script>{crumbs}{kicker}{h1}{badges_html}'
            + "".join(f'<p class="mt-{4 if i == 0 else 2} text-sm leading-relaxed text-muted-foreground">{core.esc(p)}</p>' for i, p in enumerate(paras))
            + _dl(rows)
            + (f'<section class="mt-6"><h2 class="font-heading text-2xl">From the source text</h2><p class="mt-2 text-sm leading-relaxed">{core.esc(src_text)}</p></section>' if src_text else "")
            + f'<p class="mt-4 text-sm text-muted-foreground">{core.esc(note)}</p><div class="mt-6 flex flex-wrap gap-2">{links}</div>{fine}'
            + '<p class="mt-8 text-xs text-muted-foreground">Not legal advice. This page is a pointer to a public record. Confirm every fact on the source before you rely on it.</p></article>')
    page = re.sub(r"<main id=\"content\">.*?</main>", lambda m: f'<main id="content">{body}</main>', tpl, count=1, flags=re.S)
    url = f"{site.origin}/filings/{r['id']}/"
    page = core.set_canonical(page, url)
    desc = f"{r['debtor']}: {ch}" + (f", {r['district_name']}" if r.get("district_name") else "") + (f", case {r['case_number']}" if r.get("case_number") else "") + f". {r['source_label']}, {_fmt(r['sort_date'])}."
    page = core.set_title_desc(page, title=f"{title} · Business Bankruptcy Tracker", desc=desc)
    return page


def _abbr(dn):
    return (dn or "").replace("Northern District of ", "N.D. ").replace("Southern District of ", "S.D. ").replace(
        "Eastern District of ", "E.D. ").replace("Western District of ", "W.D. ").replace("Middle District of ", "M.D. ").replace(
        "Central District of ", "C.D. ").replace("District of ", "D. ")


def _feed(site, new):
    if not site.exists("feed.xml"):
        return
    t = site.read("feed.xml")
    items = ""
    for r in sorted(new, key=lambda x: x["sort_date"], reverse=True):
        ch = f"Chapter {r['chapter']}." if r.get("chapter") else ("Receivership." if r.get("receivership") else "Chapter not stated.")
        court = f" United States Bankruptcy Court, {_abbr(r['district_name'])}." if r.get("district_name") else ""
        case = f" Case {r['case_number']}." if r.get("case_number") else ""
        link = r.get("_feed") or r.get("_doc") or site.origin + f"/filings/{r['id']}/"
        items += (f"    <item>\n      <title>{core.esc(r['debtor'])} — {core.esc(r['date_label'])} {r['sort_date']}</title>\n"
                  f"      <link>{core.esc(link)}</link>\n      <guid isPermaLink=\"false\">{r['id']}</guid>\n"
                  f"      <pubDate>{r['sort_date']}</pubDate>\n"
                  f"      <description>{core.esc(ch + court + case)} Source: {core.esc(r['source_label'])}.</description>\n    </item>\n")
    i = t.find("    <item>")
    t = t[:i] + items + t[i:] if i >= 0 else t.replace("  </channel>", items + "  </channel>")
    site.write("feed.xml", t)


def _home(site, index, status):
    page = site.read("index.html")
    checked = status.get("checked")
    if not checked:
        return
    when = datetime.fromisoformat(checked).astimezone(core.ET)
    stamp = f"{when.strftime('%b')} {when.day}, {when.year}, {when.strftime('%I:%M %p').lstrip('0')}"
    p2 = core.strip_next_runtime(page)
    p2 = re.sub(r"Dataset refreshed <!-- -->[^<]*<!-- -->", f"Dataset refreshed <!-- -->{stamp}<!-- -->", p2)
    sec = sum(1 for r in index if r["source"] == "sec_edgar")
    rss = sum(1 for r in index if r["source"] == "uscourts_rss")
    for label, val in (("Records", len(index)), ("SEC 8-K Item 1.03", sec), ("Court RSS cases", rss)):
        p2 = re.sub(r"(>" + re.escape(label) + r"</[^>]+>\s*<[^>]+>)[\d,]+(<)", lambda m: m.group(1) + f"{val:,}" + m.group(2), p2, count=1)
    # latest records table: rebuild the rows from the newest records, reusing the published row markup
    m = re.search(r"(<tbody[^>]*>)(.*?)(</tbody>)", p2, re.S)
    if m:
        rows = re.findall(r"<tr.*?</tr>", m.group(2), re.S)
        if rows:
            tpl_row = rows[0]
            n = len(rows)
            top = sorted(index, key=lambda r: r.get("sort_date") or "", reverse=True)[:n]
            new_rows = "".join(_row(tpl_row, r) for r in top)
            p2 = p2[: m.start(2)] + new_rows + p2[m.end(2):]
    # the phone layout of the same table is a separate <ul class="space-y-3 md:hidden">: rebuild it too
    # (it used to keep the Nov 30 rows while the desktop table was fresh)
    m = re.search(r'(<ul class="space-y-3 md:hidden">)(.*?)(</ul>)', p2, re.S)
    if m:
        n = len(re.findall(r"<li\b", m.group(2)))
        if n:
            top = sorted(index, key=lambda r: r.get("sort_date") or "", reverse=True)[:n]
            p2 = p2[: m.start(2)] + "".join(_li(r) for r in top) + p2[m.end(2):]
    p2 = _dataset_jsonld(p2, site, index, status)
    site.write("index.html", p2)
    _feed_page(site, index, when)


# ------------------------------------------------------------------ Dataset JSON-LD (homepage)
# Google Dataset Search: name and a 50 to 5000 character description are required; license and
# spatialCoverage as Text or Place are recommended (Search Console warned about both on Dec 9, 2026).
LD_SCRIPT = re.compile(r'(<script[^>]*application/ld\+json[^>]*>)(.*?)(</script>)', re.S)
LICENSE_URL = "https://businessbankruptcytracker.com/terms/"  # the site's terms page: "Court and SEC records are U.S. government works."
DATASET_DESCRIPTION = (
    "Free compilation of newly public United States business bankruptcy records from SEC EDGAR "
    "(8-K filings that list Item 1.03, Bankruptcy or Receivership) and the free CM/ECF public RSS feeds "
    "of U.S. bankruptcy courts. Each record names the debtor, the chapter when the source states it, "
    "the court and district, the state, the case number and a date, and links back to the public source. "
    "The full record list is published as JSON and the latest records as an RSS feed."
)


def _dataset_jsonld(page, site, index, status):
    origin = site.origin
    dates = sorted(r["sort_date"] for r in index if r.get("sort_date"))
    ld = {
        "@context": "https://schema.org",
        "@type": "Dataset",
        "name": "Business Bankruptcy Tracker",
        "description": DATASET_DESCRIPTION,
        "url": origin + "/",
        "spatialCoverage": {"@type": "Place", "name": "United States"},
        "isAccessibleForFree": True,
        "creator": {"@type": "Organization", "name": "Business Bankruptcy Tracker", "url": origin + "/"},
        "keywords": ["Chapter 11", "Subchapter V", "Chapter 7", "Chapter 15", "Chapter 9", "business bankruptcy"],
        "distribution": [
            {"@type": "DataDownload", "name": "All records (JSON)", "encodingFormat": "application/json",
             "contentUrl": origin + "/filings-index.json"},
            {"@type": "DataDownload", "name": "Latest records (RSS)", "encodingFormat": "application/rss+xml",
             "contentUrl": origin + "/feed.xml"},
        ],
    }
    if dates:
        ld["temporalCoverage"] = f"{dates[0]}/.."
    checked = status.get("checked")
    if checked:
        ld["dateModified"] = datetime.fromisoformat(checked).astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    if LICENSE_URL:
        ld["license"] = LICENSE_URL
    new_ld = json.dumps(ld, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    hits = [0]

    def repl(m):
        try:
            obj = json.loads(m.group(2))
        except ValueError:
            return m.group(0)
        types = obj.get("@type") if isinstance(obj, dict) else None
        if types == "Dataset" or (isinstance(types, list) and "Dataset" in types):
            hits[0] += 1
            if hits[0] > 1:
                return ""  # drop duplicate Dataset blocks
            return m.group(1) + new_ld + m.group(3)
        return m.group(0)

    out = LD_SCRIPT.sub(repl, page)
    if hits[0] == 0:
        out = out.replace("</head>", f'<script type="application/ld+json">{new_ld}</script></head>', 1)
    return out


def _ch(r):
    return f"Chapter {r['chapter']}" if r.get("chapter") else ("Receivership" if r.get("receivership") else "Not in source")


def _li(r):
    court = (f'{core.esc(r["district_name"])}<!-- --> · {core.esc(r["state"])}' if r.get("district_name")
             else core.esc(r.get("state_name") or "Not in source"))
    return ('<li class="rounded-md border border-border bg-card p-3">'
            f'<a class="font-heading text-lg leading-tight text-primary" href="/filings/{r["id"]}/">{core.esc(r["debtor"])}</a>'
            f'<p class="mt-1 text-sm">{core.esc(_ch(r))}</p><p class="text-sm text-muted-foreground">{court}</p>'
            f'<p class="mt-1 text-sm"><span class="num">{core.esc(_fmt(r["sort_date"]))}</span><span class="text-muted-foreground"> · <!-- -->{core.esc(r["date_label"])}</span>'
            f'<span class="num"> · <!-- -->{core.esc(r.get("case_number") or "—")}</span></p>'
            f'<p class="text-xs text-muted-foreground">{core.esc(r["source_label"])}</p></li>')


def _feed_page(site, index, when):
    """Rebuild /feed/ (records grouped by day, newest first). It was a Nov 30 snapshot that nothing refreshed."""
    if not site.exists("feed/index.html"):
        return
    page = core.strip_next_runtime(site.read("feed/index.html"))
    first = page.find('<section class="mt-8">')
    last = page.rfind("</section>")
    if first < 0 or last < first:
        return
    old = page[first:last + len("</section>")]
    days_old = re.findall(r"<h2[^>]*>([A-Z][a-z]{2} \d{1,2}, \d{4})</h2>", old)
    if not days_old:
        return
    cutoff = min(datetime.strptime(d, "%b %d, %Y").date().isoformat() for d in days_old)
    by_day = {}
    for r in index:
        if r.get("sort_date") and r["sort_date"] >= cutoff:
            by_day.setdefault(r["sort_date"], []).append(r)
    head = ('<thead class="bg-muted text-xs tracking-wide text-muted-foreground uppercase"><tr>' + "".join(
        f'<th class="px-3 py-2 font-medium">{h}</th>' for h in ("Debtor", "Chapter", "Court", "Date", "Case", "Source")) + "</tr></thead>")
    out = []
    for d in sorted(by_day, reverse=True):
        allrows = by_day[d]
        rows = allrows[:40]  # same 40-per-day cap the page always had; the heading shows the full day count
        out.append(f'<section class="mt-8"><h2 class="font-heading text-2xl">{core.esc(_fmt(d))}</h2>'
                   f'<p class="mb-3 text-sm text-muted-foreground">{len(allrows):,}<!-- --> records</p>'
                   '<div class="hidden overflow-x-auto rounded-md border border-border md:block"><table class="w-full border-collapse text-left text-sm">'
                   f'<caption class="sr-only">Bankruptcy records</caption>{head}<tbody>' + "".join(_row("", r) for r in rows)
                   + '</tbody></table></div><ul class="space-y-3 md:hidden">' + "".join(_li(r) for r in rows) + "</ul></section>")
    new_page = page[:first] + "".join(out) + page[last + len("</section>"):]
    new_page = re.sub(r"refreshed \d{4}-\d\d-\d\dT[0-9:.+-]+", "refreshed " + when.replace(microsecond=0).isoformat(), new_page, count=1)
    site.write("feed/index.html", new_page)


def _row(tpl, r):
    td = '<td class="px-3 py-2.5{}">{}</td>'
    ch = f"Chapter {r['chapter']}" if r.get("chapter") else ("Receivership" if r.get("receivership") else "Not in source")
    if r.get("district_name"):
        court = f'{core.esc(r["district_name"])}<span class="text-muted-foreground"> · <!-- -->{core.esc(r["state"])}</span>'
    else:
        court = core.esc(r.get("state_name") or "Not in source")
    return ('<tr class="border-t border-border bg-card align-top">'
            + td.format("", f'<a class="font-medium text-primary underline-offset-4 hover:underline" href="/filings/{r["id"]}/">{core.esc(r["debtor"])}</a>')
            + td.format(" whitespace-nowrap", core.esc(ch)) + td.format("", court)
            + td.format(" whitespace-nowrap", f'<div class="num">{core.esc(_fmt(r["sort_date"]))}</div><div class="text-xs text-muted-foreground">{core.esc(r["date_label"])}</div>')
            + td.format(" num whitespace-nowrap", core.esc(r.get("case_number") or "—")) + td.format("", core.esc(r["source_label"])) + "</tr>")
