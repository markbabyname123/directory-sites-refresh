"""Notice Desk: daily status roll-forward from the effective dates printed on each record.

Each record is a state WARN list row or a company filing with its own effective date. Every day the cron
re-evaluates every record against today's date: an "Upcoming" notice whose effective date has passed becomes
"Past" on its page. /status/ lists what moved today and what is effective in the next 30 days. New agency rows
are not fetched by the daily job (the original build read 18 state sources by hand-tuned parsers); the monthly
snapshot supplies those. Records are never removed.
"""
from __future__ import annotations

import glob
import json
import re
from datetime import date, datetime, timedelta

from lib import core

STATUS_DD = re.compile(r'(<dt class="text-sm font-semibold">Status</dt><dd class="text-sm">)Upcoming(</dd>)')
EFF = re.compile(r'<dt class="text-sm font-semibold">Effective date</dt><dd class="text-sm">([^<]*)</dd>')
H1 = re.compile(r'<h1[^>]*>(?:<a [^>]*>)?([^<]*)')


def _dates(txt: str):
    out = []
    for m in re.finditer(r"([A-Z][a-z]{2}) (\d{1,2}), (\d{4})", txt):
        try:
            out.append(datetime.strptime(m.group(0), "%b %d, %Y").date())
        except ValueError:
            pass
    for m in re.finditer(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", txt):
        try:
            out.append(date(int(m.group(3)), int(m.group(1)), int(m.group(2))))
        except ValueError:
            pass
    return out


def render(site: core.Site):
    today = site.today
    flipped, soon, upcoming = [], [], 0
    for f in glob.glob(str(site.out / "records" / "*" / "index.html")):
        rel = f[len(str(site.out)) + 1:]
        page = site.read(rel)
        if not STATUS_DD.search(page):
            continue
        e = EFF.search(page)
        ds = _dates(e.group(1)) if e else []
        if not ds:
            upcoming += 1
            continue
        last = max(ds)
        name = (H1.search(page) or [None, rel])[1].strip()
        if last < today:
            p2 = core.strip_next_runtime(page)
            p2 = STATUS_DD.sub(lambda m: m.group(1) + "Past" + m.group(2), p2)
            p2 = re.sub(r'(uppercase tracking-wide text-\[var\(--ink-soft\)\]">)Upcoming(</span>)', lambda m: m.group(1) + "Past" + m.group(2), p2)
            site.write(rel, p2)
            flipped.append((last, name, "/" + rel.rsplit("index.html", 1)[0]))
        else:
            upcoming += 1
            if last <= today + timedelta(days=30):
                soon.append((last, name, "/" + rel.rsplit("index.html", 1)[0]))
    def rows(items):
        return "".join(f'<li><a href="{u}">{core.esc(n)}</a> — effective {core.fmt_short(d)}</li>' for d, n, u in sorted(items)[:300])
    body = (f"<h1>Daily status</h1><p>Updated <strong>{core.fmt_long(today)}</strong>. Each record keeps the effective date its source printed. "
            "This page re-reads those dates against today's date. It does not add new agency rows.</p>"
            f"<p><strong>{upcoming}</strong> records still have an effective date today or later (or none that can be read).</p>"
            f"<h2>Effective in the next 30 days ({len(soon)})</h2><ul>{rows(soon)}</ul>"
            f"<h2>Moved from Upcoming to Past (still listed as Upcoming in the monthly snapshot: {len(flipped)})</h2><ul>{rows(flipped)}</ul>")
    core.status_page(site, "status", "Daily status · Notice Desk", body,
                     f"Which workforce notices are effective soon and which have passed, re-evaluated {core.fmt_long(today)}.")
    fix_dataset_jsonld(site)
    data_reuse_page(site)


# ------------------------------------------------------------------ Dataset JSON-LD (homepage)
# Search Console (Dec 9, 2026) warned "Missing field license" on the homepage Dataset. name and a 50 to 5000
# character description are required; license, creator, keywords, isAccessibleForFree are recommended.
# The license points at /data-reuse/, which states only what the site itself says about reuse: the records are
# public records reprinted from state WARN lists, Georgia Governor's Office releases and SEC EDGAR filings, and
# the site publishes no separate license. No download file of the dataset is published, so no distribution.
LD_SCRIPT = re.compile(r'(<script[^>]*application/ld\+json[^>]*>)(.*?)(</script>)', re.S)
DATA_REUSE_PATH = "/data-reuse/"
DATASET_DESCRIPTION = (
    "Notice Desk collects United States workforce notices from public records: state WARN notices for layoffs "
    "and closures published by state labor and commerce agencies, hiring and expansion announcements from the "
    "Georgia Governor's Office, and SEC Form 8-K filings that list Item 2.05 (costs associated with exit or "
    "disposal activities). Each record gives the company, place, notice date, effective date and number of "
    "workers listed, as the source printed them, and links to the source page it was read from. The index "
    "covers records dated November 30, 2024 onward. Nothing is estimated: blank source values stay blank."
)


def _is_dataset(obj) -> bool:
    t = obj.get("@type") if isinstance(obj, dict) else None
    return t == "Dataset" or (isinstance(t, list) and "Dataset" in t)


def fix_dataset_jsonld(site: core.Site) -> None:
    origin = site.origin
    page = site.read("index.html")
    blocks = [b for _, b, _ in LD_SCRIPT.findall(page)]
    existing = {}
    for b in blocks:
        try:
            obj = json.loads(b)
        except ValueError:
            continue
        if _is_dataset(obj):
            existing = obj
            break
    ld = dict(existing)
    ld["@context"] = "https://schema.org"
    ld["@type"] = "Dataset"
    ld.setdefault("name", "Notice Desk U.S. workforce notices")
    ld["description"] = DATASET_DESCRIPTION
    ld["url"] = origin + "/"
    ld["license"] = origin + DATA_REUSE_PATH
    ld["isAccessibleForFree"] = True
    ld.setdefault("creator", {"@type": "Organization", "name": "Notice Desk", "url": origin + "/"})
    if isinstance(ld.get("spatialCoverage"), str):
        ld["spatialCoverage"] = {"@type": "Place", "name": ld["spatialCoverage"]}
    ld["keywords"] = ["WARN notices", "layoffs", "plant closures", "mass layoffs", "hiring announcements",
                      "business expansions", "United States"]
    new_ld = json.dumps(ld, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    hits = [0]

    def repl(m):
        try:
            obj = json.loads(m.group(2))
        except ValueError:
            return m.group(0)
        if _is_dataset(obj):
            hits[0] += 1
            if hits[0] > 1:
                return ""  # drop duplicate Dataset blocks
            return m.group(1) + new_ld + m.group(3)
        return m.group(0)

    out = LD_SCRIPT.sub(repl, page)
    if hits[0] == 0:
        out = out.replace("</head>", f'<script type="application/ld+json">{new_ld}</script></head>', 1)
    # Drop the Next.js runtime so React hydration cannot swap the Dataset block back to the build-time payload.
    out = core.strip_next_runtime(out)
    site.write("index.html", out)


def data_reuse_page(site: core.Site) -> None:
    body = (
        "<h1>Data reuse</h1>"
        "<p>Notice Desk reprints U.S. public records. Each record on this site is one row copied from a state WARN "
        "list, one Georgia Governor&rsquo;s Office jobs announcement, or one SEC Form 8-K filing that lists Item 2.05. "
        "Each record links to the page it was read from, and the <a href=\"/sources/\">sources page</a> lists every "
        "agency and filing source.</p>"
        "<p>This site does not publish a separate license for this dataset, and it does not relicense the underlying "
        "notices. The agencies and filers that published the original notices remain the source of those records. "
        "Any terms those sources state continue to apply to the original notices.</p>"
        "<p>You may link to these pages. For the original records, use the source links on each row. See the "
        "<a href=\"/methodology/\">methodology</a> for how records are read, and the <a href=\"/terms/\">draft terms</a>.</p>"
    )
    core.status_page(site, DATA_REUSE_PATH, "Data reuse · Notice Desk", body,
                     "How the public WARN, hiring and SEC records collected by Notice Desk may be reused, and where the original records are published.")
