"""Contractor Lead Directory: daily license-expiry check from the dates already on each record.

This site is at Cloudflare Pages' 20,000-file ceiling (19,995 files), so it cannot take new license pages, and the
Florida DBPR extract is published monthly, not daily. What the cron can do legitimately every day: when the
expiration date printed on a license record passes, mark that record "Expiration date passed" and tell readers to
confirm the current status with DBPR. The official status text is never changed by the cron. No page is removed.
"""
from __future__ import annotations

import glob
import re
from datetime import datetime

from lib import core

EXP = re.compile(r"<dt>Expiration</dt><dd>([^<]*)</dd>")


def render(site: core.Site):
    today = site.today
    n = 0
    for f in glob.glob(str(site.out / "license" / "*" / "index.html")):
        rel = f[len(str(site.out)) + 1:]
        page = site.read(rel)
        m = EXP.search(page)
        snip = ""
        if m:
            try:
                d = datetime.strptime(m.group(1).strip(), "%B %d, %Y").date()
            except ValueError:
                d = None
            if d and d < today:
                snip = core.notice_banner(f"The expiration date on this record ({m.group(1).strip()}) has passed. The status below is from the last "
                                          "Florida DBPR extract this site read. Confirm the current status on the DBPR license search before you hire.")
                n += 1
        new = core.insert_after_h1(page, snip, "expired")
        if new != page:
            site.write(rel, new)
