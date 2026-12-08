"""Run for Office: daily check of the official election-office pages every state page quotes.

Each state page cites official pages (secretary of state, election office, EAC). Every day the cron opens
each cited page once (robots.txt respected) and publishes the outcome on /source-checks/: reachable, changed
since the last check, blocked, or gone. State pages get a notice only when a cited page is gone two days in a
row. Quoted requirements, fees and deadlines are never rewritten by the cron; a human re-verifies those.
"""
from __future__ import annotations

import re
import zipfile

from lib import core

LINK = re.compile(r'<a [^>]*href="(https?://[^"]+)"')
SKIP_HOSTS = ("googletagmanager.com", "run-for-office", "howtorunforoffice.com")


def _state_links(read):
    out = {}
    for slug, text in read():
        m = re.search(r"<main.*?</main>", text, re.S)
        urls = [u for u in LINK.findall(m.group(0) if m else "") if not any(h in u for h in SKIP_HOSTS)]
        if urls:
            out[slug] = sorted(set(urls))
    return out


def _zip_read():
    with zipfile.ZipFile(core.ROOT / "zips" / "run-for-office.zip") as zf:
        for n in zf.namelist():
            mm = re.match(r"states/([^/]+)/index.html$", n)
            if mm:
                yield mm.group(1), zf.read(n).decode("utf-8")


def fetch(state: core.State):
    links = _state_links(_zip_read)
    state.save("state-links.json", links)
    hist = core.check_urls([u for v in links.values() for u in v], state, pause=0.6)
    c = {}
    for u in {u for v in links.values() for u in v}:
        c[hist[u]["status"]] = c.get(hist[u]["status"], 0) + 1
    return c


def render(site: core.Site):
    hist = site.state.load("links.json", {})
    links = site.state.load("state-links.json", {})
    if not hist:
        return
    today = site.today.isoformat()
    label = {"ok": "reachable", "gone": "page not found", "blocked": "refused automated check", "robots_blocked": "robots.txt asks not to check", "error": "did not answer"}
    rows, tot = "", {}
    for slug in sorted(links):
        st = [hist.get(u, {}) for u in links[slug]]
        counts = {}
        for h in st:
            counts[h.get("status", "unchecked")] = counts.get(h.get("status", "unchecked"), 0) + 1
            tot[h.get("status", "unchecked")] = tot.get(h.get("status", "unchecked"), 0) + 1
        changed = sum(1 for h in st if h.get("changed") == today)
        gone = [u for u, h in zip(links[slug], st) if h.get("gone_days", 0) >= 2]
        name = slug.replace("-", " ").title()
        detail = ", ".join(f"{n} {label.get(k, k)}" for k, n in sorted(counts.items()))
        rows += (f'<tr><td><a href="/states/{slug}/">{core.esc(name)}</a></td><td>{len(st)}</td><td>{core.esc(detail)}</td><td>{changed}</td></tr>')
        rel = f"states/{slug}/index.html"
        if site.exists(rel):
            page = site.read(rel)
            if gone:
                snip = core.notice_banner(f"Source check {today}: {len(gone)} official page(s) cited on this page returned “not found” two days in a row. "
                                          "Confirm the rule on the state's election site before you rely on it.")
                site.write(rel, core.insert_after_h1(core.strip_next_runtime(page), snip, "source"))
            elif "<!--dr:source-->" in page:
                site.write(rel, core.insert_after_h1(page, "", "source"))
    summary = ", ".join(f"{n} {label.get(k, k)}" for k, n in sorted(tot.items()))
    body = (f"<h1>Source checks</h1><p>Every day this site opens the official election pages that each state page cites (one request per page, "
            f"robots.txt respected) and lists the result here. Last run: <strong>{core.fmt_long(site.today)}</strong>. Today: {core.esc(summary)}.</p>"
            "<p>“Changed” means the visible text of a cited page is different from the previous day's check. The quoted requirements, fees and deadlines on the state pages "
            "are not rewritten automatically; confirm every rule with the election office.</p>"
            '<table style="width:100%;border-collapse:collapse"><thead><tr><th align="left">State</th><th align="left">Pages checked</th><th align="left">Result</th><th align="left">Changed today</th></tr></thead>'
            f"<tbody>{rows}</tbody></table>")
    core.status_page(site, "source-checks", "Source checks · Run for Office", body,
                     f"Daily check of the official election-office pages cited on each state page. Last run {core.fmt_long(site.today)}.")
