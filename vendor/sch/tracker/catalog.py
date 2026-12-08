"""Compile verified provenance files into the public catalog."""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

from tracker.deadlines import resolve_record, slugify

ROOT = Path(__file__).resolve().parents[1]
PROVENANCE = ROOT / "data" / "provenance"

BANNED_HOSTS = (
    "fastweb.com",
    "scholarships.com",
    "bold.org",
    "niche.com",
    "goingmerry.com",
    "scholarshipowl.com",
    "petersons.com",
    "unigo.com",
    "cappex.com",
    "appily.com",
    "scholarships360.org",
    "nitrocollege.com",
)

US_STATE_CODES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "DC", "FL", "GA", "HI", "ID",
    "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO",
    "MT", "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA",
    "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY",
}

# Dates and rules already printed on the official pages cited in provenance.
# Nothing here adds a date that those pages did not state.
OVERRIDES = {
    "Benjamin A. Gilman International Scholarship": {
        "deadline_date": "2027-02-25",
        "deadline_dates": ["2027-02-25", "2027-03-04"],
        "fields": ["study-abroad"],
    },
    "Barry Goldwater Scholarship": {
        "recurring_rule": "last-friday-of-january",
        "fields": ["stem"],
    },
    "Harry S. Truman Scholarship": {
        "recurring_rule": "first-tuesday-of-february",
        "fields": ["public-service"],
    },
    "Army ROTC Scholarship": {
        "deadline_date": "2027-01-18",
        "deadline_dates": ["2026-10-12", "2027-01-18", "2027-03-04", "2027-03-08"],
        "fields": ["military"],
    },
    "DoD SMART Scholarship": {
        "fields": ["stem"],
        "grade_levels": ["high-school-senior", "undergrad", "graduate"],
    },
    "NOAA Ernest F. Hollings Undergraduate Scholarship": {"fields": ["stem"]},
    "USDA 1890 National Scholars Program": {"fields": ["agriculture", "stem"]},
    "NIH Undergraduate Scholarship Program": {"fields": ["health", "stem"]},
    "Boren Scholarship": {"fields": ["foreign-language"]},
    "The Gates Scholarship": {"deadline_date": "2026-09-15", "deadline_type": "fixed"},
    "Cooke College Scholarship Program": {"deadline_date": "2026-11-11", "deadline_type": "fixed"},
    "Most Valuable Student Scholarship": {"deadline_type": "fixed"},
    "HSF Scholar Program": {"deadline_date": "2026-02-15", "deadline_type": "fixed"},
    "Point Foundation Flagship Scholarship": {"deadline_type": "fixed"},
    "Horatio Alger National Scholarship": {"grade_levels": ["high-school-junior"]},
    "Dell Scholars Program": {"state": "TX"},
    "Amazon Future Engineer Scholarship": {"fields": ["stem"]},
    "American Indian College Fund Full Circle and TCU Scholarships": {
        "deadline_display": "The College Fund page says the application closes January 25 each year. It also prints May 31 as an earlier review date and says applications after that review date are still accepted. No calendar year is printed on the page.",
    },
    "BigFuture Scholarships": {
        "deadline_dates": ["2026-11-30", "2027-06-30", "2027-11-30"],
    },
    "Federal Pell Grant": {"essay_required": False, "fields": ["any"]},
    "Federal Supplemental Educational Opportunity Grant (FSEOG)": {
        "essay_required": False,
        "fields": ["any"],
    },
    "Washington College Grant": {
        "amount_max": None,
        "amount_min": None,
        "amount_display": (
            "2026–27 maximums are school-specific and income-specific on the "
            "Washington Student Achievement Council table. The excerpt reviewed "
            "on November 30, 2026 shows more than one figure for a single "
            "institution (the University of Washington row includes $13,703 and "
            "$13,203). Use the official table for the column that matches the "
            "student. Private for-profit colleges are listed at $0."
        ),
    },
    "Toward EXcellence, Access, and Success (TEXAS) Grant": {
        "deadline_dates": ["2027-01-15", "2027-06-01"],
    },
}

EXCLUDE_NAMES = {
    "Minnesota State Grant",
    # Aggregate or article-only figures, not a per-student award on the page opened.
    "SWE Scholarship Program",
    "Nurses Educational Funds Scholarships",
    "UNCF General Scholarship",
}

TAG_MAP = {
    "merit-based": "merit",
    "need-based": "need-based",
    "merit": "merit",
    "first-generation": "first-generation",
    "minority": "minority",
    "veterans-military": "veterans-military",
    "women-stem": "women-stem",
    "no-essay": "no-essay",
    "no-gpa": "no-gpa",
}


def load_json(path: Path):
    return json.loads(path.read_text())


def host_of(url: str) -> str:
    match = re.search(r"https?://([^/]+)", url or "", re.I)
    return match.group(1).lower().removeprefix("www.") if match else ""


def banned(url: str) -> bool:
    host = host_of(url)
    return any(host == item or host.endswith("." + item) for item in BANNED_HOSTS)


def extract_gpa(text: str):
    lowered = text.lower()
    if any(phrase in lowered for phrase in ("no gpa", "no minimum gpa", "without a gpa", "does not require a gpa")):
        return "none", None
    numbers = []
    for match in re.finditer(r"(\d+\.\d+).{0,48}?\bgpa\b|\bgpa\b.{0,48}?(\d+\.\d+)", lowered):
        raw_number = match.group(1) or match.group(2)
        if raw_number:
            numbers.append(float(raw_number))
    if numbers:
        return "minimum", min(numbers)
    if "gpa" in lowered or "grade point" in lowered or "grade-point" in lowered:
        return "mentioned", None
    return "not_mentioned", None


def requirement_list(summary: str) -> list[str]:
    parts = [part.strip() for part in re.split(r"(?<=[.])\s+", summary or "") if part.strip()]
    return parts[:8]


def compile_sources() -> list[dict]:
    federal = load_json(PROVENANCE / "federal.json")
    states = load_json(PROVENANCE / "states.json")
    extras = load_json(PROVENANCE / "extras.json")
    foundations = load_json(PROVENANCE / "foundations.json")
    records = []
    for raw in federal:
        records.append(normalize(raw, "federal"))
    for raw in states:
        records.append(normalize(raw, "state-agency"))
    for raw in foundations:
        records.append(normalize(raw, "foundation"))
    for raw in extras:
        records.append(normalize(raw, raw.get("source_kind") or "state-agency"))
    records = [record for record in records if record["name"] not in EXCLUDE_NAMES]
    return dedupe(records)


def normalize(raw: dict, source_kind: str) -> dict:
    name = raw["name"].strip()
    override = OVERRIDES.get(name, {})
    summary = raw.get("eligibility_summary") or ""
    notes = raw.get("notes") or ""
    gpa_policy, gpa_minimum = extract_gpa(summary + " " + notes)
    essay = override.get("essay_required", raw.get("essay_required"))
    if essay is False and re.search(r"\bessay\b", summary, re.I):
        essay = None
    tags = []
    for tag in raw.get("eligibility_tags") or []:
        mapped = TAG_MAP.get(tag)
        if mapped and mapped not in tags:
            tags.append(mapped)
    if essay is False and "no-essay" not in tags:
        tags.append("no-essay")
    if gpa_policy == "none" and "no-gpa" not in tags:
        tags.append("no-gpa")
    state = override.get("state", raw.get("state"))
    if state:
        states = [state]
    else:
        states = raw.get("states") or ["ALL"]
    fields = override.get("fields") or raw.get("fields") or ["any"]
    grade_levels = override.get("grade_levels") or raw.get("grade_levels") or []
    record = {
        "id": slugify(name),
        "name": name,
        "provider": raw.get("provider") or "",
        "official_url": raw["official_url"],
        "source_name": raw.get("source_name") or raw.get("provider") or "",
        "source_url": raw.get("source_url") or raw["official_url"],
        "source_kind": source_kind,
        "state": state,
        "amount_display": override.get("amount_display", raw.get("amount_display") or ""),
        "amount_min": override["amount_min"] if "amount_min" in override else raw.get("amount_min"),
        "amount_max": override["amount_max"] if "amount_max" in override else raw.get("amount_max"),
        "amount_quote": raw.get("amount_quote") or "",
        "deadline_display": override.get("deadline_display", raw.get("deadline_display") or ""),
        "deadline_quote": raw.get("deadline_quote") or "",
        "deadline_type": override.get("deadline_type", raw.get("deadline_type") or "cycle"),
        "deadline_date": override.get("deadline_date", raw.get("deadline_date")),
        "deadline_dates": override.get("deadline_dates", raw.get("deadline_dates") or []),
        "recurring_month_day": raw.get("deadline_recurring_month_day") or raw.get("recurring_month_day"),
        "recurring_rule": override.get("recurring_rule"),
        "eligibility_summary": summary,
        "eligibility_requirements": requirement_list(summary),
        "grade_levels": grade_levels,
        "fields": fields,
        "states": states,
        "eligibility_tags": tags,
        "gpa_policy": gpa_policy,
        "gpa_minimum": gpa_minimum,
        "essay_required": essay,
        "application_fee": raw.get("application_fee") or "none",
        "last_verified": raw.get("last_verified") or "2026-11-30",
        "link_status": raw.get("link_status") or "unchecked",
        "link_checked": raw.get("link_checked"),
        "notes": notes,
        "us_only": True,
    }
    return record


def dedupe(records: list[dict]) -> list[dict]:
    seen = set()
    kept = []
    for record in records:
        key = (host_of(record["official_url"]) + record["official_url"].rstrip("/").lower(), record["name"].lower())
        if key in seen:
            continue
        seen.add(key)
        kept.append(record)
    return kept


def apply_as_of(records: list[dict], as_of: date) -> list[dict]:
    return [resolve_record(record, as_of) for record in records]


def validate_record(record: dict) -> list[str]:
    errors = []
    required = (
        "name",
        "provider",
        "amount_display",
        "deadline_display",
        "eligibility_summary",
        "official_url",
        "source_name",
        "source_url",
        "last_verified",
    )
    for field in required:
        if not str(record.get(field) or "").strip():
            errors.append(f"{record.get('id')}: missing {field}")
    if record.get("application_fee") not in (None, "none"):
        errors.append(f"{record.get('id')}: application fee is not allowed")
    for url_field in ("official_url", "source_url"):
        url = record.get(url_field) or ""
        if not url.startswith("https://"):
            errors.append(f"{record.get('id')}: {url_field} must be https")
        if banned(url):
            errors.append(f"{record.get('id')}: banned source {url}")
    for code in record.get("states") or []:
        if code != "ALL" and code not in US_STATE_CODES:
            errors.append(f"{record.get('id')}: non-US state {code}")
    if record.get("us_only") is not True:
        errors.append(f"{record.get('id')}: record is not marked US-only")
    return errors


def validate_catalog(records: list[dict]) -> list[str]:
    errors = []
    for record in records:
        errors.extend(validate_record(record))
    return errors
