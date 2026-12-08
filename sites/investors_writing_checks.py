"""Investors Actively Writing Checks: daily SEC Form D company offerings.

Source: SEC EDGAR (public domain, fair-access rules: declared User-Agent, a few requests a second).
Each day the cron lists Form D and D/A filings through EDGAR full-text search, reads each filing's
primary_doc.xml, and keeps US company issuers (pooled investment funds are left out, as on the original pull).
Rows are keyed by SEC file number, so an amendment replaces the earlier filing for the same offering.
The offerings feed (rounds-30 / rounds-90 / company-rounds JSON), the home page counts and the latest-offerings
table are rebuilt. Investor (fund vehicle) profile pages keep the snapshot data and their own pull date.
"""
from __future__ import annotations

import json
import re
import time
import urllib.parse
import zipfile
from datetime import date, datetime, timedelta, timezone
from xml.etree import ElementTree as ET

from lib import core

US = {"AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming", "PR": "Puerto Rico", "VI": "Virgin Islands", "GU": "Guam", "X1": "United States"}
EXEMPT = {"06b": "Rule 506(b)", "06c": "Rule 506(c)", "04": "Rule 504", "04.1": "Rule 504(b)(1)(i)", "04.2": "Rule 504(b)(1)(ii)",
          "04.3": "Rule 504(b)(1)(iii)", "4a5": "Section 4(a)(5)", "3c": "Investment Company Act Section 3(c)"}
SECS = [("isEquityType", "Equity"), ("isDebtType", "Debt"), ("isOptionToAcquireType", "Option, warrant, or other right to acquire another security"),
        ("isSecurityToBeAcquiredType", "Security to be acquired upon exercise"), ("isPooledInvestmentFundType", "Pooled investment fund interest"),
        ("isTenantInCommonType", "Tenant-in-common security"), ("isMineralPropertyType", "Mineral property security")]
H = {"User-Agent": core.SEC_UA}


def _exempt(code):
    c = code.strip().lower()
    if c in EXEMPT:
        return EXEMPT[c]
    m = re.match(r"3c\.(\d+)$", c)
    return f"Investment Company Act Section 3(c)({m.group(1)})" if m else code


def _title(s):
    return " ".join(w.capitalize() if w.isupper() or w.islower() else w for w in (s or "").split())


def _num(s):
    try:
        return int(float(s))
    except (TypeError, ValueError):
        return None


def parse(xml: bytes, adsh: str, file_num: str, filed: str):
    root = ET.fromstring(xml)
    t = lambda path: (root.findtext(path) or "").strip()
    od = root.find("offeringData")
    if od is None:
        return None
    ind = (od.findtext("industryGroup/industryGroupType") or "").strip()
    st = t("primaryIssuer/issuerAddress/stateOrCountry")
    if ind == "Pooled Investment Fund":
        return {"_skip": "pooled-fund"}
    if st not in US:
        return {"_skip": "non-us"}
    cik = t("primaryIssuer/cik")
    secs = [label for tag, label in SECS if (od.findtext(f"typesOfSecuritiesOffered/{tag}") or "").strip() == "true"]
    if (od.findtext("typesOfSecuritiesOffered/isOtherType") or "").strip() == "true":
        secs.append("Other: " + (od.findtext("typesOfSecuritiesOffered/descriptionOfOtherType") or "").strip())
    offered = (od.findtext("offeringSalesAmounts/totalOfferingAmount") or "").strip()
    first = (od.findtext("typeOfFiling/dateOfFirstSale/value") or "").strip()
    people = []
    for p in root.findall("relatedPersonsList/relatedPersonInfo"):
        name = " ".join(x for x in [(p.findtext("relatedPersonName/firstName") or "").strip(), (p.findtext("relatedPersonName/middleName") or "").strip(),
                                    (p.findtext("relatedPersonName/lastName") or "").strip()] if x)
        people.append({"name": name, "roles": [r.text.strip() for r in p.findall("relatedPersonRelationshipList/relationship") if r.text]})
    recips = [{"name": (r.findtext("recipientName") or "").strip(), "crd": (r.findtext("recipientCRDNumber") or "").strip()}
              for r in od.findall("salesCompensationList/recipient")]
    co = [(i.findtext("entityName") or "").strip() for i in root.findall("issuerList/issuer")]
    folder = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{adsh.replace('-', '')}"
    is_amend = (od.findtext("typeOfFiling/newOrAmendment/isAmendment") or "").strip() == "true"
    return {"id": file_num, "accession": adsh, "fileNumber": file_num, "form": "D/A" if is_amend else "D",
            "issuer": t("primaryIssuer/entityName"), "cik": cik, "city": _title(t("primaryIssuer/issuerAddress/city")),
            "region": US[st] if st != "X1" else _title(t("primaryIssuer/issuerAddress/stateOrCountryDescription")), "regionCode": st,
            "industry": ind, "industrySlug": re.sub(r"[^a-z0-9]+", "-", ind.lower()).strip("-"), "stage": "undisclosed",
            "exemptions": [_exempt(i.text) for i in od.findall("federalExemptionsExclusions/item") if i.text],
            "securities": secs,
            "amountOffered": None if offered.lower() == "indefinite" else _num(offered),
            "amountOfferedDisclosure": "indefinite" if offered.lower() == "indefinite" else "disclosed",
            "amountSold": _num(od.findtext("offeringSalesAmounts/totalAmountSold")) or 0, "amountSoldDisclosure": "disclosed",
            "minimumInvestment": _num(od.findtext("minimumInvestmentAccepted")) or 0,
            "investorCount": _num(od.findtext("investors/totalNumberAlreadyInvested")) or 0, "purchaserNamesDisclosed": False,
            "filed": filed, "firstSale": first or None, "firstSaleDisclosure": "date" if first else "yet-to-occur",
            "isAmendment": is_amend, "issuerSize": (od.findtext("issuerSize/revenueRange") or od.findtext("issuerSize/aggregateNetAssetValueRange") or "").strip(),
            "relatedPersons": people, "salesRecipients": recips, "coIssuers": co,
            "sourceUrl": f"{folder}/{adsh}-index.html", "xmlUrl": f"{folder}/primary_doc.xml"}


def _snapshot_meta():
    with zipfile.ZipFile(core.ROOT / "zips" / "investors-writing-checks.zip") as zf:
        return json.loads(zf.read("data/meta.json"))


def fetch(state: core.State):
    seen = state.load("seen.json", {})           # accession -> skip reason or "ok"
    rows = state.load("rounds.json", {})         # fileNumber -> record
    meta = _snapshot_meta()
    start = max(date.fromisoformat(meta["asOf"]) + timedelta(days=1), core.today_et() - timedelta(days=14))
    if seen:
        start = core.today_et() - timedelta(days=4)
    stats = {"listed": 0, "parsed": 0, "kept": 0, "errors": 0}
    for form in ("D", "D/A"):
        frm = 0
        while True:
            q = urllib.parse.urlencode({"q": "", "forms": form, "dateRange": "custom", "startdt": start.isoformat(),
                                        "enddt": core.today_et().isoformat(), "from": frm})
            data = core.fetch_json("https://efts.sec.gov/LATEST/search-index?" + q, headers=H)
            hits = data["hits"]["hits"]
            for h in hits:
                s = h["_source"]
                adsh = s["adsh"]
                stats["listed"] += 1
                if adsh in seen or s.get("root_forms", [""])[0] != "D":
                    continue
                cik = s["ciks"][0]
                url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{adsh.replace('-', '')}/primary_doc.xml"
                try:
                    time.sleep(0.2)
                    rec = parse(core.fetch(url, headers=H, timeout=60), adsh, (s.get("file_num") or [adsh])[0], s["file_date"])
                except Exception as e:
                    stats["errors"] += 1
                    core.log(f"   form D {adsh}: {str(e)[:120]}")
                    continue
                stats["parsed"] += 1
                if not rec or "_skip" in rec:
                    seen[adsh] = (rec or {}).get("_skip", "no-offering-data")
                    continue
                old = rows.get(rec["id"])
                if not old or (old["filed"], old["accession"]) <= (rec["filed"], rec["accession"]):
                    rows[rec["id"]] = rec
                seen[adsh] = "ok"
                stats["kept"] += 1
            frm += len(hits)
            if not hits or frm >= data["hits"]["total"]["value"] or frm >= 2000:
                break


    state.save("seen.json", seen)
    state.save("rounds.json", rows)
    state.save("status.json", {"pulledAt": core.now_utc().strftime("%Y-%m-%dT%H:%M:%S.000Z"), **stats})
    return stats


def _stamp(iso):
    d = datetime.strptime(iso[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    return f"{d.strftime('%b')} {d.day}, {d.year}, {d.strftime('%I:%M %p').lstrip('0')} UTC"


def _money(v):
    return "Indefinite" if v is None else f"${v:,}"


def render(site: core.Site):
    status = site.state.load("status.json", {})
    new = site.state.load("rounds.json", {})
    if not status:
        return
    meta = json.loads(site.read("data/meta.json"))
    old_stamp = _stamp(meta["pulledAt"])
    allrows = {r["id"]: r for r in json.loads(site.read("data/company-rounds.json"))}
    for k, r in new.items():
        o = allrows.get(k)
        if not o or (o["filed"], o["accession"]) <= (r["filed"], r["accession"]):
            allrows[k] = r
    today = site.today
    start365 = (today - timedelta(days=365)).isoformat()
    rows = sorted((r for r in allrows.values() if r["filed"] >= start365), key=lambda r: (r["filed"], r["issuer"].lower()), reverse=True)
    rows.sort(key=lambda r: r["filed"], reverse=True)
    def win(n):
        return [r for r in rows if r["filed"] >= (today - timedelta(days=n)).isoformat()]
    dump = lambda v: json.dumps(v, ensure_ascii=False, separators=(",", ":"))
    site.write("data/company-rounds.json", dump(rows))
    site.write("data/rounds-90.json", dump(win(90)))
    site.write("data/rounds-30.json", dump(win(30)))
    latest_day = rows[0]["filed"]
    latest = sorted([r for r in rows if r["filed"] == latest_day], key=lambda r: r["issuer"].lower())[:8]
    if len(latest) < 8:
        latest += [r for r in rows if r["filed"] != latest_day][: 8 - len(latest)]
    st = dict(meta["stats"])
    st.update(companyRounds=len(rows), companyRounds30=len(win(30)), companyRounds90=len(win(90)),
              disclosedSoldTotal=sum(r["amountSold"] or 0 for r in rows), disclosedSoldCount=len(rows))
    meta.update(pulledAt=status["pulledAt"], asOf=today.isoformat(), windowStart=start365, stats=st)
    meta["dailyUpdate"] = "Company offerings are refreshed daily from EDGAR. VC and PE vehicle profiles keep the full-pull data."
    site.write("data/meta.json", json.dumps(meta, indent=2, ensure_ascii=False))
    prev = json.loads(site.read("data/preview.json"))
    prev.update(latest=latest, stats=st)
    site.write("data/preview.json", json.dumps(prev, indent=2, ensure_ascii=False))
    new_stamp = _stamp(status["pulledAt"])
    # offerings page keeps its client app (it loads the JSON above); swap the pull stamp everywhere it appears
    base_stamp = "Nov 30, 2026, 10:03 PM UTC"
    for rel in ["rounds/index.html", "rounds/index.txt", "rounds/__next._full.txt", "rounds/__next.rounds.__PAGE__.txt"]:
        if site.exists(rel):
            t = site.read(rel)
            site.write(rel, t.replace(base_stamp, new_stamp).replace(old_stamp, new_stamp))
    # home page: static rewrite
    p = core.strip_next_runtime(site.read("index.html")).replace(base_stamp, new_stamp).replace(old_stamp, new_stamp)
    for label, val in (("Company offerings filed in 30 days", st["companyRounds30"]), ("Company offerings in the year", st["companyRounds"])):
        p = re.sub(r'(<p class="num text-3xl">)[\d,]+(</p><p class="mt-1 text-sm leading-5 text-muted-foreground">' + re.escape(label) + ")",
                   lambda m: m.group(1) + f"{val:,}" + m.group(2), p, count=1)
    m = re.search(r"(<tbody[^>]*>)(.*?)(</tbody>)", p, re.S)
    if m:
        tpl = re.findall(r"<tr.*?</tr>", m.group(2), re.S)[0]
        badge = re.search(r"<span data-slot=\"badge\".*?</span>", tpl, re.S).group(0)
        out = ""
        for r in latest:
            out += ('<tr class="border-b border-border last:border-0">'
                    f'<td class="px-4 py-3 font-medium">{core.esc(r["issuer"])}</td><td class="num px-4 py-3">{_money(r["amountSold"])}</td>'
                    f'<td class="px-4 py-3">{badge}</td><td class="px-4 py-3">{core.esc(r["industry"])}</td>'
                    f'<td class="num px-4 py-3">{core.fmt_short(date.fromisoformat(r["filed"]))}</td>'
                    f'<td class="px-4 py-3"><a class="underline" href="{core.esc(r["sourceUrl"])}">EDGAR</a></td></tr>')
        p = p[: m.start(2)] + out + p[m.end(2):]
    site.write("index.html", p)
