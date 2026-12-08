"""Notice Desk: daily status roll-forward from the effective dates printed on each record.

Each record is a state WARN list row or a company filing with its own effective date. Every day the cron
re-evaluates every record against today's date: an "Upcoming" notice whose effective date has passed becomes
"Past" on its page. /status/ lists what moved today and what is effective in the next 30 days. New agency rows
are not fetched by the daily job (the original build read 18 state sources by hand-tuned parsers); the monthly
snapshot supplies those. Records are never removed.
"""
from __future__ import annotations

import glob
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
