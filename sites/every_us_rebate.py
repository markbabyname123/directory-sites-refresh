"""Every US Rebate: daily official-source check.

Each program and guide links to the agency, utility or IRS page it was copied from. Every day the cron
re-reads those pages (robots.txt respected) and publishes the result on /updates/ (Source check), the same
report the original job produced: dead links, blocked pages, and pages whose text changed since the last check.
Amounts are never rewritten automatically. A program whose official page is gone two days running gets a
notice on its page. Program deadlines are recomputed against today's date.
Also corrects the structured data, which pointed at the unowned concept domain everyusrebate.com.
"""
from __future__ import annotations

import glob
import re
import zipfile
from datetime import date

from lib import core

LINK_RE = re.compile(r'<dt>Official link</dt><dd><a href="(https?://[^"]+)"')


def _official_links_from_zip():
    out = {}
    with zipfile.ZipFile(core.ROOT / "zips" / "every-us-rebate.zip") as zf:
        for n in zf.namelist():
            if n.startswith("programs/") and n.endswith("/index.html") and n.count("/") == 2:
                m = LINK_RE.search(zf.read(n).decode("utf-8"))
                if m:
                    out[n] = m.group(1)
        upd = zf.read("updates/index.html").decode("utf-8")
    extra = re.findall(r"— (https?://\S+?)\. Amount", upd)
    return out, extra


def fetch(state: core.State):
    links, extra = _official_links_from_zip()
    hist = core.check_urls(list(links.values()) + extra, state, pause=1.0)
    by = {}
    for u in set(list(links.values()) + extra):
        by[hist[u]["status"]] = by.get(hist[u]["status"], 0) + 1
    return by


def _fix_domain(page: str, origin: str) -> str:
    return page.replace("https://everyusrebate.com/", origin + "/")


# Cloudflare Pages answers GET /x/index.html with a 308 to /x/. The original build linked every page with
# "…/index.html", so Google found ~4,000 redirecting internal links and Search Console reported
# "Page with redirect". Point internal links at the clean (canonical) URLs instead. Idempotent.
_IDX_LINK_RE = re.compile(r'(\b(?:href|action)=")((?![a-zA-Z][a-zA-Z0-9+.-]*:|//)[^"#?]*?)index\.html((?:[#?][^"]*)?")')


def _clean_links(text: str) -> str:
    return _IDX_LINK_RE.sub(lambda m: m.group(1) + (m.group(2) or "./") + m.group(3), text)


def render(site: core.Site):
    hist = site.state.load("links.json", {})
    today = site.today.isoformat()
    # structured data and absolute URLs that pointed at the concept domain
    for f in glob.glob(str(site.out / "**" / "*.html"), recursive=True):
        rel = f[len(str(site.out)) + 1:]
        t = site.read(rel)
        t2 = _clean_links(_fix_domain(t, site.origin))
        if t2 != t:
            site.write(rel, t2)
    # the quiz script builds program-card links client-side
    if site.exists("assets/quiz.js"):
        q = site.read("assets/quiz.js")
        q2 = q.replace('program.slug + "/index.html"', 'program.slug + "/"')
        if q2 != q:
            site.write("assets/quiz.js", q2)
    if not hist:
        return
    links = {}
    for f in glob.glob(str(site.out / "programs" / "*" / "index.html")):
        rel = f[len(str(site.out)) + 1:]
        m = LINK_RE.search(site.read(rel))
        if m:
            links[rel] = m.group(1)
    # per-program notice when the official page is gone two checks running
    for rel, url in links.items():
        h = hist.get(url, {})
        page = site.read(rel)
        if h.get("status") == "gone" and h.get("gone_days", 0) >= 2:
            snip = core.notice_banner(f"Source check {today}: the official page linked below returned HTTP {h.get('code')}. "
                                      "The program may have moved or ended. Confirm with the issuer before you rely on this record.")
        else:
            snip = ""
        site.write(rel, core.insert_after_h1(page, snip, "source"))
    # Source check report (/updates/)
    page = site.read("updates/index.html")
    urls = sorted(hist)
    checked = [u for u in urls if hist[u].get("checked") == today]
    if not checked:
        return
    counts = {}
    for u in checked:
        counts[hist[u]["status"]] = counts.get(hist[u]["status"], 0) + 1
    label = {"ok": "read", "gone": "gone", "blocked": "blocked", "robots_blocked": "robots_blocked", "error": "checker_error"}
    items = [f"<li>{today}: checked {len(checked)} official pages — " + ", ".join(f"{n} {label.get(k, k)}" for k, n in sorted(counts.items())) + ". Amount text was not changed.</li>"]
    for u in checked:
        h = hist[u]
        st = h["status"]
        if st == "ok" and h.get("changed") == today:
            items.append(f"<li>{today}: changed — {core.esc(u)}. The page text changed since the last check. Amount text was not changed.</li>")
        elif st != "ok":
            code = f" (HTTP {h['code']})" if h.get("code") else ""
            items.append(f"<li>{today}: {label.get(st, st)}{code} — {core.esc(u)}. Amount text was not changed.</li>")
    old = re.search(r"(<h1>Source check</h1>\s*<p>.*?</p>\s*)<ul>(.*?)</ul>", page, re.S)
    if not old:
        return
    prior = [li for li in re.findall(r"<li>.*?</li>", old.group(2), re.S) if not li.startswith(f"<li>{today}:")]
    new_list = "<ul>" + "".join(items + prior[:200]) + "</ul>"
    page = page[: old.start()] + old.group(1) + new_list + page[old.end():]
    site.write("updates/index.html", page)
