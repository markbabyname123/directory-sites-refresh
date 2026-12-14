"""Shared pieces for the directory-site refreshers.

Each site starts from its last published static snapshot (a release asset), then a site module
adds what changed in its public sources and recomputes date-driven labels. Nothing is ever
removed from the snapshot: an item that ends or disappears from a source is marked, not deleted.
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
ET = ZoneInfo("America/New_York")
SITES = json.loads((ROOT / "sites.json").read_text())
UA = "DirectorySitesRefresh/1.0 (daily public-records refresh; contact daniel@drvstaffing.com)"
SEC_UA = "DRV Staffing daniel@drvstaffing.com"


def today_et() -> date:
    forced = os.environ.get("REFRESH_DATE")
    if forced:
        return date.fromisoformat(forced)
    return datetime.now(ET).date()


def now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def fmt_long(d: date) -> str:
    return f"{d.strftime('%B')} {d.day}, {d.year}"


def fmt_short(d: date) -> str:
    return f"{d.strftime('%b')} {d.day}, {d.year}"


def esc(s) -> str:
    return html.escape("" if s is None else str(s), quote=True)


# ---------------------------------------------------------------- network
def fetch(url: str, *, headers: dict | None = None, timeout: int = 90, retries: int = 2, data: bytes | None = None,
          method: str | None = None) -> bytes:
    h = {"User-Agent": UA, "Accept": "*/*"}
    if headers:
        h.update(headers)
    last = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=h, data=data, method=method)
            import signal
            def _alarm(*_):
                raise TimeoutError("hard timeout")
            old = signal.signal(signal.SIGALRM, _alarm)
            signal.alarm(timeout + 20)   # a server that drips bytes forever must not stall the whole run
            try:
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    return r.read()
            finally:
                signal.alarm(0)
                signal.signal(signal.SIGALRM, old)
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (400, 401, 403, 404, 410):
                break
        except Exception as e:  # network hiccup
            last = e
        time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"{url}: {last}")


def fetch_json(url: str, **kw):
    return json.loads(fetch(url, **kw).decode("utf-8"))


# ---------------------------------------------------------------- state
class State:
    def __init__(self, project: str):
        self.dir = ROOT / "state" / project
        self.dir.mkdir(parents=True, exist_ok=True)

    def load(self, name: str, default=None):
        p = self.dir / name
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
        return default

    def save(self, name: str, value) -> None:
        p = self.dir / name
        txt = json.dumps(value, ensure_ascii=False, indent=1, sort_keys=isinstance(value, dict) and name != "pages.json")
        p.write_text(txt + "\n", encoding="utf-8")


# ---------------------------------------------------------------- build context
class Site:
    def __init__(self, project: str, out_root: Path, base_root: Path):
        self.project = project
        self.cfg = SITES[project]
        self.domain = self.cfg["domain"]
        self.origin = "https://" + self.domain
        self.base = base_root / project
        self.out = out_root / project
        self.state = State(project)
        self.today = today_et()
        self.touched: set[str] = set()   # relative file paths written this build
        self.new_urls: list[str] = []     # URL paths created this build (not in the snapshot)

    # files ---------------------------------------------------------
    def path(self, rel: str) -> Path:
        return self.out / rel.lstrip("/")

    def exists(self, rel: str) -> bool:
        return self.path(rel).exists()

    def read(self, rel: str) -> str:
        return self.path(rel).read_text(encoding="utf-8")

    def write(self, rel: str, text: str) -> None:
        p = self.path(rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        old = p.read_text(encoding="utf-8") if p.exists() else None
        if old == text:
            return
        put_text(p, text)
        self.touched.add(rel.lstrip("/"))

    def write_bytes(self, rel: str, data: bytes) -> None:
        p = self.path(rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists():
            p.unlink()
        p.write_bytes(data)
        self.touched.add(rel.lstrip("/"))

    def page_rel(self, url_path: str) -> str:
        u = url_path.split("?")[0].split("#")[0].lstrip("/")
        if u == "" or u.endswith("/"):
            return u + "index.html"
        if u.endswith(".html"):
            return u
        return u + "/index.html" if not self.exists(u + ".html") else u + ".html"

    def add_page(self, url_path: str, text: str) -> None:
        rel = self.page_rel(url_path)
        is_new = not self.path(rel).exists() and not (self.base / rel).exists()
        self.write(rel, text)
        if is_new:
            self.new_urls.append("/" + url_path.lstrip("/"))

    def file_count(self) -> int:
        return sum(len(f) for _, _, f in os.walk(self.out))


def put_text(p: Path, text: str) -> None:
    """Write without touching a hard-linked snapshot file (unlink first)."""
    if p.exists():
        p.unlink()
    p.write_text(text, encoding="utf-8")


def extract_base(project: str, zips_dir: Path, base_root: Path) -> Path:
    dest = base_root / project
    if dest.exists():
        return dest
    z = zips_dir / f"{project}.zip"
    with zipfile.ZipFile(z) as zf:
        zf.extractall(dest)
    return dest


def copy_tree(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    # hard links keep 1.3 GB of snapshots cheap; writes replace files so the base stays intact
    try:
        shutil.copytree(src, dst, copy_function=os.link)
    except Exception:
        shutil.copytree(src, dst)


# ---------------------------------------------------------------- html helpers
NEXT_SCRIPT_RE = re.compile(r'<script(?![^>]*application/ld\+json)(?![^>]*googletagmanager)[^>]*>(?:(?!</script>).)*?</script>', re.S)


def strip_next_runtime(page: str) -> str:
    """Make a Next.js export page plain static HTML (keeps JSON-LD, GA and the domain-move script).

    Used only on pages whose text this refresher edits, so React hydration can't swap the edit back
    to the build-time payload. Links still work as normal page loads."""
    def keep(m):
        s = m.group(0)
        if "domain-move" in s or "gtag(" in s or "dataLayer" in s:
            return s
        return ""
    page = NEXT_SCRIPT_RE.sub(keep, page)
    page = re.sub(r'<link[^>]+rel="(?:preload|modulepreload)"[^>]+as="script"[^>]*/?>', "", page)
    page = re.sub(r'<link[^>]+as="script"[^>]+rel="(?:preload|modulepreload)"[^>]*/?>', "", page)
    return page


def set_title_desc(page: str, title: str | None = None, desc: str | None = None) -> str:
    if title is not None:
        page = re.sub(r"<title>.*?</title>", f"<title>{esc(title)}</title>", page, count=1, flags=re.S)
        page = re.sub(r'(<meta property="og:title" content=")[^"]*(")', lambda m: m.group(1) + esc(title) + m.group(2), page)
        page = re.sub(r'(<meta name="twitter:title" content=")[^"]*(")', lambda m: m.group(1) + esc(title) + m.group(2), page)
    if desc is not None:
        for pat in (r'(<meta name="description" content=")[^"]*(")', r'(<meta property="og:description" content=")[^"]*(")',
                    r'(<meta name="twitter:description" content=")[^"]*(")'):
            page = re.sub(pat, lambda m: m.group(1) + esc(desc) + m.group(2), page)
    return page


def set_canonical(page: str, url: str) -> str:
    page = re.sub(r'(<link rel="canonical" href=")[^"]*(")', lambda m: m.group(1) + url + m.group(2), page)
    page = re.sub(r'(<meta property="og:url" content=")[^"]*(")', lambda m: m.group(1) + url + m.group(2), page)
    return page


def notice_banner(text: str, kind: str = "ended") -> str:
    color = {"ended": "#7a2e0e", "info": "#1d4ed8"}.get(kind, "#7a2e0e")
    bg = {"ended": "#fff4e5", "info": "#eef4ff"}.get(kind, "#fff4e5")
    return (f'<div class="dr-status dr-{kind}" role="status" style="margin:12px 0;padding:10px 14px;border:1px solid {color};'
            f'border-radius:8px;background:{bg};color:{color};font-weight:600">{esc(text)}</div>')


def insert_after_h1(page: str, snippet: str, marker: str) -> str:
    """Insert (or replace) a status snippet right after the first </h1>. marker keeps it idempotent."""
    tag = f"<!--dr:{marker}-->"
    page = re.sub(re.escape(tag) + r".*?" + re.escape(tag), "", page, flags=re.S)
    if not snippet:
        return page
    block = tag + snippet + tag
    if "</h1>" in page:
        return page.replace("</h1>", "</h1>" + block, 1)
    return page.replace("<main", block + "<main", 1) if "<main" in page else page


# ---------------------------------------------------------------- sitemap + lastmod
def _hash(b: bytes) -> str:
    return hashlib.sha1(b).hexdigest()[:16]


def finalize(site: Site) -> dict:
    """Set sitemap lastmod to today for every page whose text changed against the published snapshot,
    add new URLs to the sitemap, and record the changed URLs for IndexNow."""
    today = site.today.isoformat()
    changed = []
    for rel in sorted(site.touched):
        if not rel.endswith(".html"):
            continue
        b = (site.out / rel).read_bytes()
        basep = site.base / rel
        if basep.exists() and _normalize_for_hash(basep.read_bytes()) == _normalize_for_hash(b):
            continue
        changed.append(_url_for(rel))
    update_sitemaps(site, {u: today for u in changed})
    hist = site.state.load("changed.json", {})
    if not isinstance(hist, dict) or "days" not in hist:
        hist = {"days": {}}
    hist["days"][today] = sorted(set(changed))[:10000]
    hist["days"] = dict(sorted(hist["days"].items())[-3:])
    site.state.save("changed.json", hist)
    n = site.file_count()
    if n > 20000:
        raise RuntimeError(f"{n} files is over the Cloudflare Pages free-plan limit of 20,000")
    return {"changed_today": len(changed), "new": len(site.new_urls), "files": n}


NOT_FOUND_HTML = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Page not found</title><meta name="robots" content="noindex"></head><body style="font:16px/1.6 system-ui,-apple-system,'Segoe UI',sans-serif;max-width:640px;margin:15vh auto;padding:0 16px"><h1 style="font-size:1.6em">Page not found</h1><p>That page does not exist or has moved.</p><p><a href="/">Go to the {domain} home page</a></p></body></html>"""


def ensure_404(site: Site) -> bool:
    """Cloudflare Pages answers every unknown path with the home page and HTTP 200 (SPA fallback) unless the
    site has a root 404.html. That makes Google report Soft 404 for stray URLs. Add one when the snapshot has none.
    Written after finalize() so it never enters the sitemap, lastmod or IndexNow lists."""
    if site.exists("404.html"):
        return False
    site.write("404.html", NOT_FOUND_HTML.replace("{domain}", site.domain))
    return True


def drop_dead_alerts_link(site: Site) -> int:
    """Some sites link to /alerts/ and list it in the sitemap, but never built that page: it only resolved through
    the host's home-page fallback (HTTP 200, canonical = home), which Search Console reports as an alternate page.
    While alerts/index.html does not exist, remove the nav links and the sitemap entry. Returns files changed."""
    if site.exists("alerts/index.html"):
        return 0
    n = 0
    anchor = re.compile(r'<a\b[^>]*\bhref="/alerts/?"[^>]*>.*?</a>', re.S)
    for p in sorted(site.out.rglob("*.html")):
        rel = str(p.relative_to(site.out))
        t = p.read_text(encoding="utf-8", errors="ignore")
        t2 = anchor.sub("", t)
        if t2 != t:
            site.write(rel, t2)
            n += 1
    sm = site.out / "sitemap.xml"
    if sm.exists():
        t = sm.read_text(encoding="utf-8")
        t2 = re.sub(r"<url>(?:(?!</url>).)*?<loc>[^<]*/alerts/?</loc>.*?</url>\s*", "", t, flags=re.S)
        if t2 != t:
            site.write("sitemap.xml", t2)
            n += 1
    return n


def _normalize_for_hash(b: bytes) -> bytes:
    # build timestamps of the form 12:34 UTC / 10:37 PM would make every build look new
    return re.sub(rb"\b\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:\s?[AP]M)?(?:\s?(?:UTC|ET|EST|EDT))?", b"", b)


def _url_for(rel: str) -> str:
    if rel.endswith("index.html"):
        return "/" + rel[: -len("index.html")]
    return "/" + rel


def update_sitemaps(site: Site, lastmods: dict[str, str]) -> None:
    root = site.out / "sitemap.xml"
    if not root.exists():
        return
    text = root.read_text(encoding="utf-8")
    files = [root]
    if "<sitemapindex" in text:
        files = []
        for loc in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", text):
            rel = urllib.parse.urlparse(loc).path.lstrip("/")
            if (site.out / rel).exists():
                files.append(site.out / rel)
    seen = set()
    newest = None
    for f in files:
        t = f.read_text(encoding="utf-8")
        def repl(m):
            nonlocal newest
            block = m.group(0)
            loc = re.search(r"<loc>\s*([^<\s]+)\s*</loc>", block).group(1)
            path = urllib.parse.urlparse(loc).path or "/"
            seen.add(path)
            lm = lastmods.get(path)
            if lm:
                if "<lastmod>" in block:
                    block = re.sub(r"<lastmod>[^<]*</lastmod>", f"<lastmod>{lm}</lastmod>", block)
                else:
                    block = block.replace("</loc>", f"</loc><lastmod>{lm}</lastmod>", 1)
            m2 = re.search(r"<lastmod>([^<]{10})", block)
            if m2 and (newest is None or m2.group(1) > newest):
                newest = m2.group(1)
            return block
        t2 = re.sub(r"<url>.*?</url>", repl, t, flags=re.S)
        if t2 != t:
            put_text(f, t2)
            site.touched.add(str(f.relative_to(site.out)))
    missing = [u for u in dict.fromkeys(site.new_urls + [u for u in lastmods if u not in seen]) if u not in seen]
    missing = [u for u in missing if (site.out / site.page_rel(u)).exists()]
    if missing:
        entries = "".join(f"<url><loc>{site.origin}{u}</loc><lastmod>{lastmods.get(u, site.today.isoformat())}</lastmod></url>\n" for u in missing)
        if "<sitemapindex" in text:
            extra = site.out / "sitemap-updates.xml"
            body = '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + entries + "</urlset>\n"
            put_text(extra, body)
            if "sitemap-updates.xml" not in text:
                text = text.replace("</sitemapindex>", f"<sitemap><loc>{site.origin}/sitemap-updates.xml</loc></sitemap>\n</sitemapindex>")
        else:
            f = files[0]
            t = f.read_text(encoding="utf-8")
            t = t.replace("</urlset>", entries + "</urlset>")
            put_text(f, t)
    if "<sitemapindex" in text:
        def bump(m):
            loc = m.group(1)
            rel = urllib.parse.urlparse(loc).path.lstrip("/")
            sub = site.out / rel
            lm = None
            if sub.exists():
                ds = re.findall(r"<lastmod>([^<]{10})", sub.read_text(encoding="utf-8"))
                lm = max(ds) if ds else None
            inner = f"<sitemap><loc>{loc}</loc>" + (f"<lastmod>{lm}</lastmod>" if lm else "") + "</sitemap>"
            return inner
        text = re.sub(r"<sitemap>\s*<loc>\s*([^<\s]+)\s*</loc>.*?</sitemap>", bump, text, flags=re.S)
        put_text(root, text)


# ---------------------------------------------------------------- IndexNow
def indexnow_key(out_dir: Path) -> str | None:
    for f in out_dir.glob("*.txt"):
        if re.fullmatch(r"[0-9a-f]{32}", f.stem) and f.read_text().strip() == f.stem:
            return f.stem
    return None


def log(*a):
    print(*a, flush=True)
    sys.stdout.flush()


# ---------------------------------------------------------------- rehost freshly rendered pages
def base_snippets(site: Site) -> dict:
    """The domain-move redirect and GA tag exactly as the published home page carries them."""
    h = (site.base / "index.html").read_text(encoding="utf-8")
    dm = re.search(r"<script>/\*domain-move\*/.*?</script>", h, re.S)
    ga = re.search(r'<script async src="https://www\.googletagmanager\.com/gtag/js\?id=[^"]+"></script>\s*<script>.*?</script>', h, re.S)
    return {"dm": dm.group(0) if dm else "", "ga": ga.group(0) if ga else ""}


def rehost_html(site: Site, page: str, snippets: dict | None = None, og_url: bool = False) -> str:
    sn = snippets or base_snippets(site)
    if og_url and 'property="og:url"' not in page:
        m = re.search(r'<link rel="canonical" href="([^"]+)"', page)
        if m:
            page = page.replace("</head>", f'<meta property="og:url" content="{m.group(1)}">\n</head>', 1)
    old = site.cfg["old"]
    page = page.replace("https://" + old, site.origin).replace("https:\\/\\/" + old, site.origin.replace("/", "\\/"))
    if sn["dm"] and "/*domain-move*/" not in page:
        page = re.sub(r"<head>", "<head>" + sn["dm"], page, count=1)
    if sn["ga"] and "googletagmanager.com/gtag" not in page:
        page = page.replace("</head>", sn["ga"] + "</head>", 1)
    return page


# ---------------------------------------------------------------- polite link checks
_ROBOTS: dict = {}


def robots_allowed(url: str) -> bool:
    import urllib.robotparser
    from urllib.parse import urlsplit
    parts = urlsplit(url)
    base = f"{parts.scheme}://{parts.netloc}"
    rp = _ROBOTS.get(base)
    if rp is None:
        rp = urllib.robotparser.RobotFileParser()
        try:
            rp.parse(fetch(base + "/robots.txt", timeout=10, retries=0).decode("utf-8", "replace").splitlines())
        except Exception as e:
            m = re.search(r"HTTP Error (\d+)", str(e))
            if m and m.group(1) in ("401", "403"):
                rp.disallow_all = True
            else:
                rp.allow_all = True
        _ROBOTS[base] = rp
    return rp.can_fetch(UA, url)


def check_url(url: str) -> dict:
    """One polite GET. status: ok | gone (404/410) | blocked (401/403/429/robots) | error. Never raises."""
    if not robots_allowed(url):
        return {"status": "robots_blocked", "code": None}
    try:
        body = fetch(url, timeout=30, retries=0, headers={"Accept": "text/html,*/*"})
        text = re.sub(rb"<script.*?</script>|<style.*?</style>|<[^>]+>|\s+", b" ", body, flags=re.S)
        return {"status": "ok", "code": 200, "hash": hashlib.sha1(text).hexdigest()[:12]}
    except Exception as e:
        m = re.search(r"HTTP Error (\d+)", str(e))
        code = int(m.group(1)) if m else None
        if code in (404, 410):
            return {"status": "gone", "code": code}
        if code in (401, 403, 429):
            return {"status": "blocked", "code": code}
        return {"status": "error", "code": code, "error": str(e)[-100:]}


def check_urls(urls, state: "State", name: str = "links.json", pause: float = 0.5) -> dict:
    """Check each URL once a day, keep history (first_seen_gone, last hash). Two failed days in a row
    are needed before a link counts as gone, so one bad fetch never flags a page."""
    import time as _t
    hist = state.load(name, {})
    today = today_et().isoformat()
    for u in sorted(set(urls)):
        r = check_url(u)
        h = hist.get(u, {})
        prev_hash = h.get("hash")
        h.update(checked=today, status=r["status"], code=r.get("code"))
        if r.get("hash"):
            if prev_hash and prev_hash != r["hash"]:
                h["changed"] = today
            h["hash"] = r["hash"]
        h["gone_days"] = h.get("gone_days", 0) + 1 if r["status"] == "gone" else 0
        hist[u] = h
        _t.sleep(pause)
    state.save(name, hist)
    return hist


def status_page(site: "Site", slug: str, title: str, body_html: str, desc: str, home: str = "index.html") -> None:
    """Add or refresh a plain-HTML page that reuses the home page's head, header and footer."""
    page = strip_next_runtime(site.read(home))
    m = re.search(r"<main[^>]*>.*?</main>", page, re.S)
    if not m:
        raise RuntimeError("no <main> in home page")
    page = page[: m.start()] + f'<main id="content"><div style="max-width:60rem;margin:0 auto;padding:24px 16px">{body_html}</div></main>' + page[m.end():]
    url = f"{site.origin}/{slug.strip('/')}/"
    page = re.sub(r'<script type="application/ld\+json">.*?</script>', "", page, flags=re.S)
    page = set_title_desc(page, title=title, desc=desc)
    page = set_canonical(page, url)
    site.add_page(f"/{slug.strip('/')}/", page)
