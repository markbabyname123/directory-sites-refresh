"""Build the static site and optionally recheck official links."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import date
from pathlib import Path

from tracker.catalog import apply_as_of, compile_sources, validate_catalog
from tracker.deadlines import in_window, next_days_bounds, sort_by_closest, this_month_bounds, this_week_bounds
from tracker.links import check_records
from tracker.render import render_site

ROOT = Path(__file__).resolve().parents[1]


def stats(records, as_of: date) -> dict:
    opened = [record for record in records if record.get("status") == "active"]
    week = [record for record in opened if in_window(record, *this_week_bounds(as_of))]
    month = [record for record in opened if in_window(record, *this_month_bounds(as_of))]
    soon = [record for record in opened if in_window(record, *next_days_bounds(as_of, 30))]
    dated = [record for record in opened if record.get("next_deadline")]
    by_source = Counter(record.get("source_kind") or "unknown" for record in records)
    by_tag = Counter(tag for record in opened for tag in record.get("eligibility_tags") or [])
    by_grade = Counter(grade for record in opened for grade in record.get("grade_levels") or [])
    by_link = Counter(record.get("link_status") or "unchecked" for record in records)
    return {
        "as_of": as_of.isoformat(),
        "records": len(records),
        "active": len(opened),
        "expired": sum(1 for record in records if record.get("status") == "expired"),
        "by_source": dict(by_source),
        "by_tag": dict(by_tag),
        "by_grade": dict(by_grade),
        "by_link": dict(by_link),
        "due_this_week": len(week),
        "due_this_month": len(month),
        "due_in_30_days": len(soon),
        "with_calendar_date": len(dated),
        "next": [
            {"name": record["name"], "date": record.get("next_deadline"), "kind": record.get("countdown_kind")}
            for record in sort_by_closest(dated)[:12]
        ],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build Scholarship Deadline Tracker")
    parser.add_argument("--out", default="site", help="Output directory")
    parser.add_argument("--as-of", default="", help="YYYY-MM-DD. Defaults to today.")
    parser.add_argument("--origin", default="", help="Absolute site origin for the sitemap. Empty until launch.")
    parser.add_argument("--check-links", action="store_true")
    args = parser.parse_args(argv)
    as_of = date.fromisoformat(args.as_of) if args.as_of else date.today()
    records = compile_sources()
    errors = validate_catalog(records)
    if errors:
        raise SystemExit("Catalog failed validation:\n" + "\n".join(errors))
    if args.check_links:
        records = check_records(records)
    records = apply_as_of(records, as_of)
    pending = json.loads((ROOT / "data" / "pending_sources.json").read_text())
    out = Path(args.out)
    if not out.is_absolute():
        out = ROOT / out
    render_site(records, out, as_of, args.origin, pending)
    (ROOT / "data" / "scholarships.json").write_text(json.dumps(records, indent=2) + "\n")
    report = stats(records, as_of)
    report["pending_sources"] = len(pending)
    (ROOT / "data" / "build-report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
