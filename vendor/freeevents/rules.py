"""Filters shared by every source: United States, verifiably free, not past, not a sample."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta

from freeevents.geo import US_STATES, coords_plausible_us, normalize_country
from freeevents.model import Event

# Dollar amounts and phrases that mean the visitor pays to attend.
PAID_RE = re.compile(
    r"(\$\s?\d|\b(?:admission|registration|entry|ticket)\s+fees?\b|\b(?:costs?|priced)\s+\$)",
    re.IGNORECASE,
)

# "Feel free to bring a notebook" is not a free-admission statement.
EXPLICIT_FREE_RE = re.compile(
    r"\b(?:free of charge|complimentary|no charge|no-cost|no cost|free)\b",
    re.IGNORECASE,
)
FEEL_FREE_RE = re.compile(r"feel\s+free", re.IGNORECASE)

# Scan place fields only. A library talk "about Canada" can still be in Chicago.
# Neighborhood names such as Little Italy are US places and are removed before the scan.
FOREIGN_PLACE_RE = re.compile(
    r"\b(?:canada|méxico|mexico|united kingdom|great britain|england|scotland|wales|"
    r"australia|germany|france|spain|italy|japan|china|india|brazil)\b",
    re.IGNORECASE,
)
US_NEIGHBORHOODS = ("little italy", "new england", "chinatown", "new mexico")

ADULT_BLOCK_RE = re.compile(
    r"\b(?:porn|porno|xxx|strippers?|erotic|nsfw|sex\s*show|nude\s+dance)\b",
    re.IGNORECASE,
)
CANCELLED_RE = re.compile(r"^\s*(?:cancelled|canceled)\b", re.IGNORECASE)

CATEGORY_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("holiday-events", re.compile(r"holiday|christmas|hanukkah|kwanzaa|new year|thanksgiving|halloween|juneteenth|fourth of july|4th of july", re.I)),
    ("farmers-markets", re.compile(r"farmers?'?\s+markets?", re.I)),
    ("festivals", re.compile(r"\bfestivals?\b", re.I)),
    ("family-kids", re.compile(r"story\s*time|storytime|\bkids\b|\bchildren\b|for families|family (?:program|fun|day|night|story|event)|toddler|preschool|\bteens?\b|\bbabies\b", re.I)),
    ("music", re.compile(r"\bconcerts?\b|\bmusic\b|\bjazz\b|symphony|\bchoir\b|sing-along|recital", re.I)),
    ("museums-free-days", re.compile(r"\bmuseums?\b|\bexhibits?\b|\bgaller(?:y|ies)\b|free day", re.I)),
    ("outdoors-parks", re.compile(r"hiking|nature walk|outdoors?|botanical garden|\bfitness\b|shape up|ranger program|bird walk|kayak", re.I)),
)

CATEGORIES: tuple[tuple[str, str], ...] = (
    ("festivals", "Festivals"),
    ("music", "Music"),
    ("family-kids", "Family and kids"),
    ("outdoors-parks", "Outdoors and parks"),
    ("museums-free-days", "Museums free days"),
    ("library-programs", "Library programs"),
    ("farmers-markets", "Farmers markets"),
    ("holiday-events", "Holiday events"),
)

CATEGORY_LABELS = dict(CATEGORIES)


def paid_signal(text: str) -> bool:
    return bool(PAID_RE.search(text or ""))


def explicitly_free(text: str) -> bool:
    """True when the text says admission is free and does not name a price."""
    if paid_signal(text):
        return False
    scrubbed = FEEL_FREE_RE.sub(" ", text or "")
    return bool(EXPLICIT_FREE_RE.search(scrubbed))


def categorize(text: str, default: str) -> str:
    for category, pattern in CATEGORY_RULES:
        if pattern.search(text or ""):
            return category
    return default if default in CATEGORY_LABELS else "library-programs"


def foreign_place(*parts: str) -> bool:
    blob = " ".join(part for part in parts if part).lower()
    for phrase in US_NEIGHBORHOODS:
        blob = blob.replace(phrase, " ")
    return bool(FOREIGN_PLACE_RE.search(blob))


def adult_blocked(text: str) -> bool:
    return bool(ADULT_BLOCK_RE.search(text or ""))


def is_past(event: Event, now: datetime) -> bool:
    end = event.end or event.start
    if end.tzinfo is None or event.start.tzinfo is None:
        return True
    return end <= now.astimezone(end.tzinfo)


def publishable(event: Event, now: datetime) -> tuple[bool, str]:
    """Return whether an event may be written into the public site."""
    if event.sample or event.source_id == "sample":
        return False, "sample"
    if normalize_country(event.country) != "US":
        return False, "country"
    if event.state.upper() not in US_STATES:
        return False, "state"
    if foreign_place(event.city, event.venue, event.address):
        return False, "foreign-place"
    if event.lat is not None and event.lon is not None:
        if not coords_plausible_us(event.lat, event.lon, event.state):
            return False, "coords"
    if not event.free_verified:
        return False, "not-free"
    if adult_blocked(f"{event.title} {event.description}"):
        return False, "content"
    if not event.title.strip() or not event.city.strip() or event.start is None:
        return False, "incomplete"
    if CANCELLED_RE.match(event.title):
        return False, "cancelled"
    if is_past(event, now):
        return False, "past"
    if not event.source_url.lower().startswith(("http://", "https://")):
        return False, "source-url"
    if not event.source_name.strip():
        return False, "source-name"
    return True, ""


def select_public(events: list[Event], now: datetime) -> tuple[list[Event], dict[str, int]]:
    kept: list[Event] = []
    rejected: dict[str, int] = {}
    seen: set[str] = set()
    for event in events:
        ok, reason = publishable(event, now)
        if not ok:
            rejected[reason] = rejected.get(reason, 0) + 1
            continue
        if event.id in seen:
            rejected["duplicate"] = rejected.get("duplicate", 0) + 1
            continue
        seen.add(event.id)
        event.country = "US"
        event.state = event.state.upper()
        kept.append(event)
    kept.sort(key=lambda item: (item.start, item.state, item.city, item.title))
    return kept, rejected


def weekend_dates(day: date) -> list[date]:
    """Saturday and Sunday still ahead. On Sunday, only Sunday remains."""
    if day.weekday() == 6:
        return [day]
    saturday = day + timedelta(days=(5 - day.weekday()) % 7)
    return [saturday, saturday + timedelta(days=1)]


def on_dates(event: Event, days: set[date]) -> bool:
    return event.start.date() in days
