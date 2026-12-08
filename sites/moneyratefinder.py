"""Best Money Rates (savingsandcdrates.com): daily APY re-check plus FDIC national rates.

1. Every listed account links to the institution's own rate page. Each day the cron reads that page
   (robots.txt respected) and looks for the published APY. When the APY is on the page, the row says it was
   seen again that day and the account's history page gets that day's reading. When it is not on the page
   (changed, or the page needs a browser to show rates) the row says it could not be re-confirmed.
   Rates are never changed automatically; a different rate needs a human check.
2. FDIC National Rates and Rate Caps (public workbook, monthly): when a new month is published, the
   national averages on every page and the national-rate history tables and charts are updated.
"""
from __future__ import annotations

import glob
import io
import re
import zipfile
from datetime import date, datetime

from lib import core

FDIC_XLSX = "https://www.fdic.gov/resources/bankers/national-rates/documents/archive-revised-rule.xlsx"
ART_RE = re.compile(r'<article class="rate" id="([^"]+)">.*?</article>', re.S)
FDIC_ROWS = {"Savings": "savings-0", "Interest Checking": "checking-0", "Money Market <100M": "money_market-0",
             "1 month CD <100M": "cd-1", "3 month CD <100M": "cd-3", "6 month CD <100M": "cd-6", "12 month CD <100M": "cd-12",
             "24 month CD <100M": "cd-24", "36 month CD <100M": "cd-36", "48 month CD <100M": "cd-48", "60 month CD <100M": "cd-60"}
STAT_LABELS = {"savings-0": "Savings average", "money_market-0": "Money market average", "cd-12": "12-month CD average", "cd-60": "5-year CD average"}


def _offers_from_zip():
    offers = {}
    with zipfile.ZipFile(core.ROOT / "zips" / "moneyratefinder.zip") as zf:
        for n in zf.namelist():
            if n.startswith("rates/history/offer-") and n.endswith("index.html"):
                t = zf.read(n).decode("utf-8")
                m = ART_RE.search(t)
                if not m:
                    continue
                art = m.group(0)
                apy = re.search(r'<div class="apy">([\d.]+%)', art)
                src = re.search(r'<p class="meta"><a href="(https?://[^"]+)">Source:', art)
                if apy and src:
                    offers[m.group(1)] = {"apy": apy.group(1), "url": src.group(1)}
    return offers


def _apy_on_page(text: str, apy: str) -> bool:
    num = apy.rstrip("%")
    alts = {num, num.rstrip("0").rstrip(".") if "." in num else num}
    for a in alts:
        if re.search(r"(?<![\d.])" + re.escape(a) + r"\s*%", text):
            return True
    return False


def _fdic():
    import openpyxl
    raw = core.fetch(FDIC_XLSX, timeout=60)
    wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    out = {}
    for ws in wb.worksheets[:2]:
        rows = list(ws.iter_rows(values_only=True))
        dates = rows[2]
        for r in rows[5:]:
            key = FDIC_ROWS.get(r[0])
            if not key:
                continue
            for g in range(1, len(r), 5):
                d = dates[g] if g < len(dates) else None
                if isinstance(d, datetime) and isinstance(r[g], (int, float)):
                    cap = r[g + 4] if g + 4 < len(r) and isinstance(r[g + 4], (int, float)) else None
                    out.setdefault(key, {})[d.date().isoformat()] = [round(r[g], 2), round(cap, 2) if cap is not None else None]
    return out


def fetch(state: core.State):
    offers = _offers_from_zip()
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
                    body = core.fetch(u, timeout=30, retries=1, headers={"Accept": "text/html"})
                    t = re.sub(r"<script.*?</script>|<style.*?</style>|<[^>]+>", " ", body.decode("utf-8", "replace"), flags=re.S)
                    pages[u] = ("ok", re.sub(r"\s+", " ", core.html.unescape(t)))
                except Exception as e:
                    pages[u] = ("error", str(e)[-80:])
        st, text = pages[u]
        seen = st == "ok" and _apy_on_page(text, o["apy"])
        obs.setdefault(oid, {})[today] = {"apy": o["apy"], "seen": seen, "page": st}
    state.save("observations.json", obs)
    res = {"offers": len(offers), "seen_today": sum(1 for v in obs.values() if v.get(today, {}).get("seen"))}
    try:
        fd = _fdic()
        state.save("fdic.json", fd)
        res["fdic_latest"] = max(max(v) for v in fd.values())
    except Exception as e:
        res["fdic_error"] = str(e)[:120]
    return res


def _chart(label, pts):
    """pts: [(date_iso, value)] ascending. Same geometry as the original build."""
    n = len(pts)
    vals = [v for _, v in pts]
    lo, hi = min(vals), max(vals)
    coords = []
    for i, (d, v) in enumerate(pts):
        x = 340.0 if n == 1 else 28 + i * (624 / (n - 1))
        y = 110.0 if hi == lo else 192 - (v - lo) / (hi - lo) * 164
        coords.append((x, y, d, v))
    first, last = pts[0], pts[-1]
    cap = f"{label}. {first[1]:.2f}% on {first[0]} to {last[1]:.2f}% on {last[0]}."
    aria = f"{label} from {first[1]:.2f}% on {first[0]} to {last[1]:.2f}% on {last[0]}"
    poly = " ".join(f"{x:.1f},{y:.1f}" for x, y, _, _ in coords)
    circles = "".join(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.5"><title>{d} {v:.2f}%</title></circle>' for x, y, d, v in coords)
    return (f'<figure class="chart"><figcaption>{core.esc(cap)}</figcaption><svg viewBox="0 0 680 220" role="img" aria-label="{core.esc(aria)}">'
            f'<polyline fill="none" stroke="currentColor" stroke-width="2.5" points="{poly}" />{circles}</svg></figure>')


def render(site: core.Site):
    obs = site.state.load("observations.json", {})
    fd = site.state.load("fdic.json", {})
    today = site.today.isoformat()
    tlabel = core.fmt_short(site.today)
    # 1. APY re-check line on every rate row
    def fix_article(m):
        art = m.group(0)
        o = obs.get(m.group(1), {}).get(today)
        art = re.sub(r" <span class=\"recheck\">.*?</span>", "", art)
        if not o:
            return art
        note = (f"APY seen again on the institution’s page {tlabel}." if o["seen"]
                else f"APY not re-confirmed on the institution’s page {tlabel}. Confirm the rate there.")
        return re.sub(r'(Verified [^<]*?UTC\.)', lambda mm: mm.group(1) + f' <span class="recheck">{core.esc(note)}</span>', art, count=1)
    files = [f[len(str(site.out)) + 1:] for f in glob.glob(str(site.out / "**" / "index.html"), recursive=True)]
    for rel in files:
        t = site.read(rel)
        if '<article class="rate"' in t:
            site.write(rel, ART_RE.sub(fix_article, t))
    # 2. offer history: add days the APY was seen on the source page
    for oid, days in obs.items():
        rel = f"rates/history/offer-{oid}/index.html"
        if not site.exists(rel):
            continue
        t = site.read(rel)
        m = re.search(r'<figure class="chart"><figcaption>(.*?)\. [\d.]+% on.*?</figure>', t, re.S)
        if not m:
            continue
        label = m.group(1)
        base = {d: float(v.rstrip("%")) for d, v in re.findall(r"<title>([\d-]+) ([\d.]+%)</title>", m.group(0))}
        for d, o in days.items():
            if o.get("seen"):
                base[d] = float(o["apy"].rstrip("%"))
        pts = sorted(base.items())
        t = t[: m.start()] + _chart(label, pts) + t[m.end():]
        site.write(rel, t)
    # 3. FDIC national rates
    if fd:
        latest = max(max(v) for v in fd.values())
        for key, series in fd.items():
            rel = f"rates/history/{key}/index.html"
            if not site.exists(rel):
                continue
            t = site.read(rel)
            have = set(re.findall(r"<tr><td>([\d-]+)</td>", t))
            add = sorted(d for d in series if d not in have and d > max(have or {""}))
            if not add:
                continue
            rows = "".join(f"<tr><td>{d}</td><td>{series[d][0]:.2f}%</td><td>{series[d][1]:.2f}%</td></tr>" for d in add if series[d][1] is not None)
            t = t.replace("</tbody></table>", rows + "</tbody></table>", 1)
            pts = [(d, float(v)) for d, v in re.findall(r"<tr><td>([\d-]+)</td><td>([\d.]+)%</td>", t)]
            m = re.search(r'<figure class="chart"><figcaption>(.*?)\. [\d.]+% on.*?</figure>', t, re.S)
            if m:
                t = t[: m.start()] + _chart(m.group(1), pts) + t[m.end():]
            site.write(rel, t)
        stamp = core.fmt_short(date.fromisoformat(latest))
        for rel in files:
            t = site.read(rel)
            if "average · FDIC" not in t:
                continue
            t2 = t
            for key, label in STAT_LABELS.items():
                if latest in fd.get(key, {}):
                    v = fd[key][latest][0]
                    t2 = re.sub(r"<b>[\d.]+%</b><span>" + re.escape(label) + r" · FDIC [A-Z][a-z]{2} \d{1,2}, \d{4}</span>",
                                f"<b>{v:.2f}%</b><span>{label} · FDIC {stamp}</span>", t2)
            if t2 != t:
                site.write(rel, t2)
