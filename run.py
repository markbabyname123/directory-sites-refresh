#!/usr/bin/env python3
"""python run.py fetch|build|indexnow [projects...] [--zips DIR] [--work DIR]

fetch     pull fresh public data into state/<project>/ (runs in this repo's daily workflow)
build     snapshot + state -> work/out/<project> ready for `wrangler pages deploy`
indexnow  ping IndexNow with the pages that changed today (after a successful deploy)
"""
import argparse, importlib, json, sys, traceback, urllib.request, urllib.error
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib import core, related_tools

ap = argparse.ArgumentParser()
ap.add_argument("cmd")
ap.add_argument("projects", nargs="*")
ap.add_argument("--zips", default="zips")
ap.add_argument("--work", default="work")
ap.add_argument("--keep-going", action="store_true")
ap.add_argument("--package", default="", help="zip changed sites into this folder (new rolling snapshot)")
a = ap.parse_args()
projects = a.projects or list(core.SITES)
work = Path(a.work)
failed = []
summary = {}
for p in projects:
    mod = importlib.import_module("sites." + p.replace("-", "_"))
    try:
        if a.cmd == "fetch":
            core.log(f"== fetch {p}")
            summary[p] = mod.fetch(core.State(p)) if hasattr(mod, "fetch") else "no network source"
        elif a.cmd == "build":
            core.log(f"== build {p}")
            base_root = work / "base"
            core.extract_base(p, Path(a.zips), base_root)
            site = core.Site(p, work / "out", base_root)
            core.copy_tree(site.base, site.out)
            mod.render(site)
            related_tools.apply(site)
            core.drop_dead_alerts_link(site)
            summary[p] = core.finalize(site)
            summary[p]["added_404"] = core.ensure_404(site)
            differs = [r for r in site.touched if not (site.base / r).exists() or (site.base / r).read_bytes() != (site.out / r).read_bytes()]
            summary[p]["files_changed"] = len(differs)
            if a.package and differs:
                import shutil
                Path(a.package).mkdir(parents=True, exist_ok=True)
                shutil.make_archive(str(Path(a.package) / p), "zip", site.out)
                with open(Path(a.package) / "deploy-list.txt", "a") as fh:
                    fh.write(p + "\n")
        elif a.cmd == "indexnow":
            out = work / "out" / p
            key = core.indexnow_key(out)
            ch = json.loads((core.ROOT / "state" / p / "changed.json").read_text())
            dom = core.SITES[p]["domain"]
            day = core.today_et().isoformat()
            urls = [f"https://{dom}{u}" for u in ch.get("days", {}).get(day, [])]
            if not urls or not key:
                summary[p] = f"skip ({len(urls)} changed urls today, key={'yes' if key else 'no'})"
            else:
                body = json.dumps({"host": dom, "key": key, "keyLocation": f"https://{dom}/{key}.txt", "urlList": urls[:10000]}).encode()
                req = urllib.request.Request("https://api.indexnow.org/indexnow", data=body, method="POST",
                                             headers={"Content-Type": "application/json; charset=utf-8"})
                try:
                    code = urllib.request.urlopen(req, timeout=60).status
                except urllib.error.HTTPError as e:
                    code = e.code
                summary[p] = f"{len(urls)} urls -> HTTP {code}"
        core.log(f"   {p}: {summary[p]}")
    except Exception as e:
        traceback.print_exc()
        failed.append(p)
        summary[p] = f"FAILED: {type(e).__name__}: {str(e)[:300]}"
        core.log(f"   {p}: {summary[p]}")
        if not a.keep_going:
            break
print(json.dumps(summary, indent=1))
if failed:
    print("failed:", " ".join(failed))
    sys.exit(1)
