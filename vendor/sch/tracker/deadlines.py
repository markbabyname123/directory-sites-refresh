"""Deadline windows, recurring rules, and expiration."""

from __future__ import annotations

import calendar
import re
from datetime import date, timedelta

WEEKDAY = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}


def parse_iso(value):
    if not value:
        return None
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def last_weekday_of_month(year: int, month: int, weekday: int) -> date:
    last = date(year, month, calendar.monthrange(year, month)[1])
    while last.weekday() != weekday:
        last -= timedelta(days=1)
    return last


def first_weekday_of_month(year: int, month: int, weekday: int) -> date:
    current = date(year, month, 1)
    while current.weekday() != weekday:
        current += timedelta(days=1)
    return current


def next_month_day(month: int, day: int, as_of: date) -> date:
    year = as_of.year
    while year < as_of.year + 6:
        try:
            candidate = date(year, month, day)
        except ValueError:
            year += 1
            continue
        if candidate >= as_of:
            return candidate
        year += 1
    raise ValueError(f"No annual date for {month:02d}-{day:02d}")


def next_rule_date(rule: str | None, as_of: date) -> date | None:
    if not rule:
        return None
    year = as_of.year
    for _ in range(4):
        if rule == "last-friday-of-january":
            candidate = last_weekday_of_month(year, 1, WEEKDAY["friday"])
        elif rule == "first-tuesday-of-february":
            candidate = first_weekday_of_month(year, 2, WEEKDAY["tuesday"])
        else:
            return None
        if candidate >= as_of:
            return candidate
        year += 1
    return None


def month_end(day: date) -> date:
    return date(day.year, day.month, calendar.monthrange(day.year, day.month)[1])


def countdown_kind(record: dict) -> str:
    # The public label follows the deadline summary, not a quote that may mention a different date.
    text = (record.get("deadline_display") or "").lower()
    dtype = record.get("deadline_type") or ""
    if dtype == "rolling" or "no deadline" in text or "no application deadline" in text:
        return "rolling" if dtype == "rolling" or "no deadline" in text else "none"
    if any(
        phrase in text
        for phrase in (
            "no student application deadline",
            "no national student deadline",
            "no national calendar deadline",
            "no application deadline",
            "does not state a closing",
            "no closing date",
            "no single statewide date",
            "no student deadline",
        )
    ):
        return "none"
    if dtype == "institutional":
        return "school"
    if "priority" in text:
        return "priority"
    if dtype == "recurring" or record.get("recurring_rule"):
        return "recurring"
    return "deadline"


def collect_dates(record: dict, as_of: date) -> list[date]:
    found: list[date] = []
    primary = parse_iso(record.get("deadline_date"))
    if primary:
        found.append(primary)
    for value in record.get("deadline_dates") or []:
        parsed = parse_iso(value)
        if parsed:
            found.append(parsed)
    rule_date = next_rule_date(record.get("recurring_rule"), as_of)
    if rule_date:
        found.append(rule_date)
    month_day = record.get("recurring_month_day") or record.get("deadline_recurring_month_day")
    if month_day and record.get("deadline_type") == "recurring":
        month, day = (int(part) for part in str(month_day).split("-"))
        found.append(next_month_day(month, day, as_of))
    # Unique, stable.
    return sorted(set(found))


def resolve_record(record: dict, as_of: date) -> dict:
    """Return a copy with status, next_deadline, and countdown_kind filled in."""
    item = dict(record)
    kind = countdown_kind(item)
    dates = collect_dates(item, as_of)
    future = [item_date for item_date in dates if item_date >= as_of]
    past = [item_date for item_date in dates if item_date < as_of]
    item["countdown_kind"] = kind
    item["also_dates"] = [item_date.isoformat() for item_date in future[1:]]

    if kind in {"none", "rolling", "school"}:
        item["status"] = "active"
        item["next_deadline"] = None
        item["days_left"] = None
        if kind == "rolling":
            item["deadline_label"] = "Rolling — no fixed deadline"
        elif kind == "school":
            item["deadline_label"] = "Deadline set by the college or agency"
        else:
            item["deadline_label"] = "No single countdown date"
        return item

    if future:
        nxt = future[0]
        item["status"] = "active"
        item["next_deadline"] = nxt.isoformat()
        item["days_left"] = (nxt - as_of).days
        if kind == "priority":
            item["deadline_label"] = "Recurring priority date" if item.get("deadline_type") == "recurring" or item.get("recurring_rule") else "Priority date"
        elif kind == "recurring" or item.get("recurring_rule") or item.get("deadline_type") == "recurring":
            item["deadline_label"] = "Recurring deadline"
        else:
            item["deadline_label"] = "Deadline"
        return item

    # A stated date has passed and nothing in the rules supplies a later one.
    if past or item.get("deadline_type") == "fixed":
        item["status"] = "expired"
        item["next_deadline"] = None
        item["days_left"] = None
        item["deadline_label"] = "Passed deadline — removed from the open list"
        item["expired_on"] = past[-1].isoformat() if past else item.get("deadline_date")
        return item

    item["status"] = "active"
    item["next_deadline"] = None
    item["days_left"] = None
    item["deadline_label"] = "See the provider page"
    return item


def in_window(record: dict, start: date, end: date) -> bool:
    if record.get("status") != "active" or not record.get("next_deadline"):
        return False
    current = parse_iso(record["next_deadline"])
    return current is not None and start <= current <= end


def this_week_bounds(as_of: date) -> tuple[date, date]:
    return as_of, as_of + timedelta(days=6)


def this_month_bounds(as_of: date) -> tuple[date, date]:
    return as_of, month_end(as_of)


def next_days_bounds(as_of: date, days: int) -> tuple[date, date]:
    return as_of, as_of + timedelta(days=days)


def sort_by_closest(records: list[dict]) -> list[dict]:
    def key(record: dict):
        if record.get("status") != "active" or not record.get("next_deadline"):
            return (1, date.max, record.get("name") or "")
        return (0, parse_iso(record["next_deadline"]), record.get("name") or "")

    return sorted(records, key=key)


def slugify(value: str) -> str:
    text = value.lower()
    text = text.replace("&", " and ")
    text = re.sub(r"[^a-z0-9]+", "-", text)
    return text.strip("-")

