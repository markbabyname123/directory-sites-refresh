"""Event JSON-LD rules for Free Events USA (Google event rich results).

Google requires: name, startDate, and a location. For a physical event the location is a Place with the
venue name and a PostalAddress; for an online event it is a VirtualLocation with
eventAttendanceMode OnlineEventAttendanceMode.

Rules applied here (never invent data):
- Empty values ("", None, {}) are removed instead of published.
- A physical event whose source gives no street address gets no Event markup. The page itself is kept.
- A physical event with a street address but no postal code keeps its markup and omits postalCode
  (Google's address examples accept a street address without a postal code).
- An event the source describes as taking place on Zoom or as a virtual event is marked online.
- Past events (start day before today, US Eastern) get no Event markup, matching the visible
  "This event has passed" note. Pages whose source dropped the listing ("may have been cancelled")
  also get no Event markup.
- Recommended fields (Search Console, Dec 10 2026: missing image, performer, offers.validFrom) are always
  present on a kept Event:
  - image: the source image when it is an absolute https URL, otherwise the site's own
    /assets/event-default.png (1200x630 PNG served by this site).
  - performer: the source performer when present, otherwise an Organization named after the organizer
    (the public library, park, or agency that hosts the event), then the venue, then "Free Events USA".
  - offers.validFrom: the source value when present, otherwise the event's startDate (ISO-8601 with the
    source's UTC offset). The Offer always has price "0", priceCurrency "USD", availability InStock and url.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime

LD_RE = re.compile(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', re.S)

# Building addresses published by the Library of Congress in its own events JSON
# (item.building_address: street_address, zipcode). Keyed by the building named in the venue.
LOC_BUILDINGS = {
    "thomas jefferson building": ("10 1st Street SE", "20540"),
    "james madison building": ("101 Independence Avenue SE", "20540"),
    "packard campus": ("19053 Mount Pony Road", "22701"),
}

# Street phrases that say the event is online rather than at a place (NYC Parks uses these).
ONLINE_PLACE_RE = re.compile(r"^\s*(virtual|online)\b[\s/]*(online|virtual)?\s*(workshop|event|program)?\s*$", re.I)

# The source text says the event itself happens online.
ONLINE_TEXT_RE = re.compile(
    r"takes place on zoom|virtual event|not be viewed in person|meet virtually|via zoom|on zoom\b|"
    r"attend (online|virtually)|online zoom discussion|virtual (book discussion|workshop|legal information series)",
    re.I,
)


def _clean(value):
    """Drop empty strings, None, empty dicts and lists, recursively."""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            v = _clean(v)
            if v in (None, "", {}, []):
                continue
            out[k] = v
        return out
    if isinstance(value, list):
        items = [_clean(v) for v in value]
        return [v for v in items if v not in (None, "", {}, [])]
    if isinstance(value, str):
        return value.strip()
    return value


def _has_offset(value: str) -> bool:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).tzinfo is not None
    except (TypeError, ValueError):
        return False


def _text(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html or ""))


def normalize_event(schema: dict, page_html: str, today: date, source_hint: str = "") -> dict | None:
    """Return the corrected Event object, or None when the page should carry no Event markup."""
    s = json.loads(json.dumps(schema))
    if "This event has passed" in page_html or "no longer in the source calendar" in page_html:
        return None
    start = str(s.get("startDate") or "")
    if not s.get("name") or not start or not _has_offset(start):
        return None
    if start[:10] < today.isoformat():
        return None
    if re.search(r"\bclosed\b", str(s.get("name")), re.I) and re.search(r"\bclosed\b", _text(s.get("description", "")), re.I):
        return None  # a closure notice is not an event
    end = s.get("endDate")
    if end and (not _has_offset(str(end)) or datetime.fromisoformat(str(end)) < datetime.fromisoformat(start)):
        s.pop("endDate", None)

    loc = s.get("location")
    if isinstance(loc, list):
        loc = loc[0] if loc else {}
    loc = loc if isinstance(loc, dict) else {}
    online = loc.get("@type") == "VirtualLocation" or "OnlineEventAttendanceMode" in str(s.get("eventAttendanceMode", ""))
    if not online:
        addr = loc.get("address") if isinstance(loc.get("address"), dict) else {}
        place_text = f"{loc.get('name', '')} {addr.get('streetAddress', '') if isinstance(addr, dict) else addr}"
        if ONLINE_PLACE_RE.match(str(loc.get("name", ""))) or ONLINE_PLACE_RE.match(str(addr.get("streetAddress", "") if isinstance(addr, dict) else addr)):
            online = True
        elif not (isinstance(addr, dict) and addr.get("streetAddress")) and ONLINE_TEXT_RE.search(_text(s.get("description", ""))):
            online = True
        del place_text

    if online:
        offers_url = s["offers"].get("url") if isinstance(s.get("offers"), dict) else None
        url = loc.get("url") or offers_url
        if not url:
            return None
        name = loc.get("name") or ""
        virt = {"@type": "VirtualLocation", "url": url}
        if name and not ONLINE_PLACE_RE.match(name):
            virt["name"] = name
        s["location"] = virt
        s["eventAttendanceMode"] = "https://schema.org/OnlineEventAttendanceMode"
    else:
        addr = loc.get("address")
        if isinstance(addr, str):
            addr = {"@type": "PostalAddress", "streetAddress": addr}
        addr = dict(addr) if isinstance(addr, dict) else {"@type": "PostalAddress"}
        addr.setdefault("@type", "PostalAddress")
        venue = str(loc.get("name") or "")
        organizer = s.get("organizer") if isinstance(s.get("organizer"), dict) else {}
        is_loc = "library of congress" in str(organizer.get("name", "")).lower() or source_hint.startswith("loc-")
        if is_loc and not addr.get("streetAddress"):
            low = venue.lower()
            for key, (street, zipcode) in LOC_BUILDINGS.items():
                if key in low:
                    addr["streetAddress"] = street
                    addr["postalCode"] = zipcode
                    break
        if not addr.get("streetAddress"):
            return None  # no street address from the source: no Event markup rather than a guessed one
        if not addr.get("addressLocality") or not addr.get("addressRegion"):
            return None
        addr.setdefault("addressCountry", "US")
        place = {"@type": "Place"}
        if venue and not ONLINE_PLACE_RE.match(venue):
            place["name"] = venue
        place["address"] = addr
        if isinstance(loc.get("geo"), dict):
            place["geo"] = loc["geo"]
        s["location"] = place
        s["eventAttendanceMode"] = "https://schema.org/OfflineEventAttendanceMode"

    _add_recommended(s)
    _upgrade_https(s.get("offers"))
    if isinstance(s.get("location"), dict) and s["location"].get("@type") == "VirtualLocation":
        _upgrade_https(s["location"])
    s = _clean(s)
    return s


SITE_ORIGIN = "https://freeeventsusa.com"
DEFAULT_IMAGE = SITE_ORIGIN + "/assets/event-default.png"


def _iso_ok(value) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        return True
    except ValueError:
        try:
            date.fromisoformat(value.strip())
            return True
        except ValueError:
            return False


def _image_ok(value) -> bool:
    if isinstance(value, str):
        return value.strip().startswith("https://")
    if isinstance(value, dict):
        u = value.get("url") or value.get("contentUrl")
        return isinstance(u, str) and u.startswith("https://")
    if isinstance(value, list):
        return any(_image_ok(v) for v in value)
    return False


def _add_recommended(s: dict) -> None:
    """Always give a kept Event a valid image, performer and offers.validFrom."""
    if not _image_ok(s.get("image")):
        s["image"] = [DEFAULT_IMAGE]

    perf = s.get("performer")
    perf_ok = False
    if isinstance(perf, dict):
        perf_ok = bool(str(perf.get("name") or "").strip())
    elif isinstance(perf, list):
        perf_ok = any(isinstance(p, dict) and str(p.get("name") or "").strip() for p in perf)
    elif isinstance(perf, str):
        perf_ok = bool(perf.strip())
        if perf_ok:
            s["performer"] = {"@type": "Organization", "name": perf.strip()}
    if not perf_ok:
        org = s.get("organizer") if isinstance(s.get("organizer"), dict) else {}
        loc = s.get("location") if isinstance(s.get("location"), dict) else {}
        name = str(org.get("name") or "").strip()
        if not name and loc.get("@type") != "VirtualLocation":
            name = str(loc.get("name") or "").strip()
        s["performer"] = {"@type": "Organization", "name": name or "Free Events USA"}

    offers = s.get("offers")
    if isinstance(offers, list):
        offers = offers[0] if offers and isinstance(offers[0], dict) else {}
    offers = dict(offers) if isinstance(offers, dict) else {}
    offers.setdefault("@type", "Offer")
    if offers.get("price") in (None, ""):
        offers["price"] = "0"
    offers.setdefault("priceCurrency", "USD")
    offers.setdefault("availability", "https://schema.org/InStock")
    if not str(offers.get("url") or "").startswith("http"):
        offers["url"] = s.get("url") or SITE_ORIGIN + "/"
    if not _iso_ok(offers.get("validFrom")):
        start = str(s.get("startDate") or "").strip()
        if _iso_ok(start):
            offers["validFrom"] = start
        else:
            offers.pop("validFrom", None)
    s["offers"] = offers


def _upgrade_https(obj) -> None:
    """library.austintexas.gov answers http:// event links with HTTP 500 but serves them over https://."""
    if isinstance(obj, dict) and isinstance(obj.get("url"), str) and obj["url"].startswith("http://library.austintexas.gov/"):
        obj["url"] = "https://" + obj["url"][len("http://"):]


def dumps(schema: dict) -> str:
    return json.dumps(schema, ensure_ascii=False).replace("<", "\\u003c")


def fix_page(page_html: str, today: date, source_hint: str = "") -> tuple[str, str]:
    """Rewrite the Event JSON-LD blocks of one page. Returns (html, outcome)."""
    blocks = list(LD_RE.finditer(page_html))
    event_blocks = []
    for m in blocks:
        try:
            data = json.loads(m.group(1))
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and data.get("@type") == "Event":
            event_blocks.append((m, data))
    if not event_blocks:
        return page_html, "none"
    first_m, first = event_blocks[0]
    fixed = normalize_event(first, page_html, today, source_hint)
    out = page_html
    # remove duplicates (keep the first block position) and replace or drop the first block
    for m, _ in reversed(event_blocks[1:]):
        out = out[:m.start()] + out[m.end():]
    if fixed is None:
        out = out[:first_m.start()] + out[first_m.end():]
        outcome = "removed"
    else:
        new = f'<script type="application/ld+json">{dumps(fixed)}</script>'
        out = out[:first_m.start()] + new + out[first_m.end():]
        outcome = "kept" if json.loads(dumps(fixed)) != first else "unchanged"
    return out, outcome
