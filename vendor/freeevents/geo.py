"""US places, slugs, and time zones. Territories are included; other countries are not."""

from __future__ import annotations

import re

# Postal codes for the 50 states, the District of Columbia, and US territories.
US_STATES: dict[str, str] = {
    "AL": "Alabama",
    "AK": "Alaska",
    "AZ": "Arizona",
    "AR": "Arkansas",
    "CA": "California",
    "CO": "Colorado",
    "CT": "Connecticut",
    "DE": "Delaware",
    "DC": "District of Columbia",
    "FL": "Florida",
    "GA": "Georgia",
    "HI": "Hawaii",
    "ID": "Idaho",
    "IL": "Illinois",
    "IN": "Indiana",
    "IA": "Iowa",
    "KS": "Kansas",
    "KY": "Kentucky",
    "LA": "Louisiana",
    "ME": "Maine",
    "MD": "Maryland",
    "MA": "Massachusetts",
    "MI": "Michigan",
    "MN": "Minnesota",
    "MS": "Mississippi",
    "MO": "Missouri",
    "MT": "Montana",
    "NE": "Nebraska",
    "NV": "Nevada",
    "NH": "New Hampshire",
    "NJ": "New Jersey",
    "NM": "New Mexico",
    "NY": "New York",
    "NC": "North Carolina",
    "ND": "North Dakota",
    "OH": "Ohio",
    "OK": "Oklahoma",
    "OR": "Oregon",
    "PA": "Pennsylvania",
    "RI": "Rhode Island",
    "SC": "South Carolina",
    "SD": "South Dakota",
    "TN": "Tennessee",
    "TX": "Texas",
    "UT": "Utah",
    "VT": "Vermont",
    "VA": "Virginia",
    "WA": "Washington",
    "WV": "West Virginia",
    "WI": "Wisconsin",
    "WY": "Wyoming",
    "PR": "Puerto Rico",
    "VI": "U.S. Virgin Islands",
    "GU": "Guam",
    "AS": "American Samoa",
    "MP": "Northern Mariana Islands",
}

# One zone per state, used when a feed gives a local clock time and a state.
STATE_ZONES: dict[str, str] = {
    "AL": "America/Chicago",
    "AK": "America/Anchorage",
    "AZ": "America/Phoenix",
    "AR": "America/Chicago",
    "CA": "America/Los_Angeles",
    "CO": "America/Denver",
    "CT": "America/New_York",
    "DE": "America/New_York",
    "DC": "America/New_York",
    "FL": "America/New_York",
    "GA": "America/New_York",
    "HI": "Pacific/Honolulu",
    "ID": "America/Boise",
    "IL": "America/Chicago",
    "IN": "America/Indiana/Indianapolis",
    "IA": "America/Chicago",
    "KS": "America/Chicago",
    "KY": "America/New_York",
    "LA": "America/Chicago",
    "ME": "America/New_York",
    "MD": "America/New_York",
    "MA": "America/New_York",
    "MI": "America/Detroit",
    "MN": "America/Chicago",
    "MS": "America/Chicago",
    "MO": "America/Chicago",
    "MT": "America/Denver",
    "NE": "America/Chicago",
    "NV": "America/Los_Angeles",
    "NH": "America/New_York",
    "NJ": "America/New_York",
    "NM": "America/Denver",
    "NY": "America/New_York",
    "NC": "America/New_York",
    "ND": "America/Chicago",
    "OH": "America/New_York",
    "OK": "America/Chicago",
    "OR": "America/Los_Angeles",
    "PA": "America/New_York",
    "RI": "America/New_York",
    "SC": "America/New_York",
    "SD": "America/Chicago",
    "TN": "America/Chicago",
    "TX": "America/Chicago",
    "UT": "America/Denver",
    "VT": "America/New_York",
    "VA": "America/New_York",
    "WA": "America/Los_Angeles",
    "WV": "America/New_York",
    "WI": "America/Chicago",
    "WY": "America/Denver",
    "PR": "America/Puerto_Rico",
    "VI": "America/Virgin",
    "GU": "Pacific/Guam",
    "AS": "Pacific/Pago_Pago",
    "MP": "Pacific/Guam",
}

NYC_BOROUGHS = {
    "M": "Manhattan",
    "B": "Brooklyn",
    "Q": "Queens",
    "X": "Bronx",
    "R": "Staten Island",
}

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def state_name(code: str) -> str:
    return US_STATES.get(code.upper(), code)


def slugify(value: str) -> str:
    slug = _SLUG_RE.sub("-", (value or "").lower()).strip("-")
    return slug or "unknown"


def normalize_country(value: str | None) -> str:
    text = (value or "").strip().lower().rstrip(".")
    aliases = {
        "us": "US",
        "usa": "US",
        "u.s": "US",
        "u.s.a": "US",
        "united states": "US",
        "united states of america": "US",
    }
    return aliases.get(text, "")


def coords_plausible_us(lat: float, lon: float, state: str) -> bool:
    """Reject coordinates that cannot belong to the claimed US state.

    Rectangles include some land across a border. The country field is still
    required. This check catches records such as a London or Mexico City
    coordinate filed under a US state.
    """
    state = (state or "").upper()
    if state == "HI":
        return 18.5 <= lat <= 22.5 and -161.0 <= lon <= -154.0
    if state == "AK":
        return 51.0 <= lat <= 72.0 and (lon <= -129.0 or lon >= 170.0)
    if state in {"PR", "VI"}:
        return 17.4 <= lat <= 18.6 and -68.0 <= lon <= -64.0
    if state == "GU":
        return 13.2 <= lat <= 13.7 and 144.6 <= lon <= 145.0
    if state == "AS":
        return -14.5 <= lat <= -14.1 and -171.0 <= lon <= -169.3
    if state == "MP":
        return 14.0 <= lat <= 20.6 and 145.0 <= lon <= 146.1
    if state not in US_STATES:
        return False
    return 24.4 <= lat <= 49.5 and -124.9 <= lon <= -66.8
