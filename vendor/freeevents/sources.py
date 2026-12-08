"""Fetch and parse public US event sources.

Each parser returns candidate events. publishable() decides what can ship.
Network calls live in fetch_* functions so tests can pass fixtures.
"""

from __future__ import annotations

import http.client
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

from freeevents.geo import NYC_BOROUGHS, STATE_ZONES, slugify
from freeevents.model import Event
from freeevents.rules import categorize, explicitly_free, paid_signal
from freeevents.textutil import html_to_text, safe_id

UA = "FreeEventsUSA/0.1 (USA-only free-event directory; attributes each source)"
CHICAGO = ZoneInfo("America/Chicago")
EASTERN = ZoneInfo("America/New_York")

CPL_DATASET = "https://data.cityofchicago.org/d/vsdy-d8k7"
CPL_API = "https://data.cityofchicago.org/resource/vsdy-d8k7.json"
NYC_DATASET = "https://data.cityofnewyork.us/d/w3wp-dpdi"
NYC_API = "https://data.cityofnewyork.us/resource/w3wp-dpdi.json"
AUSTIN_FEED = "https://library.austintexas.gov/events-feed.xml"
AUSTIN_DATASET = "https://datahub.austintexas.gov/Recreation-and-Culture/Austin-Public-Library-Upcoming-Events/44yy-i6uq"
LOC_EVENTS = "https://www.loc.gov/events/"
EMPIRE_API = "https://data.ny.gov/resource/w7m2-v3g2.json"
EMPIRE_DATASET = "https://data.ny.gov/d/w7m2-v3g2"
NPS_API = "https://developer.nps.gov/api/v1/events"
TICKETMASTER_API = "https://app.ticketmaster.com/discovery/v2/events.json"

SKIPPED_SOURCES: tuple[dict[str, str], ...] = (
    {
        "name": "PredictHQ",
        "reason": "The free tier does not clearly allow republishing event listings. Skipped.",
    },
    {
        "name": "SeatGeek",
        "reason": "The partner API is built around ticket sales and affiliate links. This site does not use affiliate programs. Skipped.",
    },
    {
        "name": "NYC Parks XML feed on nycgovparks.org",
        "reason": "robots.txt disallows automated access under /xml/. The NYC Open Data copy of the same calendar is used instead.",
    },
    {
        "name": "Wikidata and Wikipedia festival lists",
        "reason": "Those records rarely state that admission is free or give a specific upcoming date. Skipped so the site does not guess.",
    },
    {
        "name": "New York farmers market directory",
        "reason": "The state directory lists markets and seasons. It does not say admission is free, and it is not a calendar of dated free events.",
    },
    {
        "name": "City of Montreal, Edmonton, and Calgary open data",
        "reason": "Those calendars are outside the United States. They are not requested.",
    },
    {
        "name": "Chicago OEMC special-event permits and LA City events archive",
        "reason": "No admission field that proves the event is free, and the rows on hand are not a current upcoming free calendar.",
    },
)


def fetch_bytes(url: str, timeout: int = 120, headers: dict | None = None) -> bytes:
    req_headers = {
        "User-Agent": UA,
        "Accept": "application/json, application/xml, text/xml, */*",
        "Accept-Encoding": "identity",
    }
    if headers:
        req_headers.update(headers)
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            request = urllib.request.Request(url, headers=req_headers)
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read()
        except http.client.IncompleteRead as exc:
            last_error = exc
        except urllib.error.HTTPError as exc:
            last_error = exc
            if exc.code not in {403, 408, 429, 500, 502, 503, 504}:
                raise
        except (urllib.error.URLError, TimeoutError) as exc:
            last_error = exc
        if attempt < 2:
            time.sleep(1.5 * (attempt + 1))
    assert last_error is not None
    raise last_error


def fetch_json(url: str, headers: dict | None = None) -> dict | list:
    return json.loads(fetch_bytes(url, headers=headers).decode("utf-8"))


def _aware(local: datetime, zone: ZoneInfo) -> datetime:
    if local.tzinfo is not None:
        return local.astimezone(zone)
    return local.replace(tzinfo=zone)


def _parse_soda_stamp(value: str | None, zone: ZoneInfo) -> datetime | None:
    if not value:
        return None
    text = value.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=zone)
    return parsed.astimezone(zone)


def parse_chicago(rows: list[dict], fetched_at: datetime) -> list[Event]:
    """Chicago Public Library programs.

    The library describes its public programs as free. Records that name a
    price, and field trips that do not say they are free, are left out.
    """
    events: list[Event] = []
    for row in rows:
        if row.get("cancelled") in (True, "true", "True"):
            continue
        title = html_to_text(row.get("title"))
        description = html_to_text(row.get("description"))
        if paid_signal(f"{title} {description}"):
            continue
        scrubbed = re.sub(r"feel\s+free", " ", description, flags=re.I)
        if "field trip" in scrubbed.lower() and not explicitly_free(scrubbed):
            continue
        start = _parse_soda_stamp(row.get("start"), CHICAGO)
        if start is None:
            continue
        end = _parse_soda_stamp(row.get("end"), CHICAGO)
        venue = html_to_text(row.get("location_name")) or "Chicago Public Library"
        online = bool(re.search(r"\b(online|virtual|zoom)\b", f"{title} {venue}", re.I))
        kinds = " ".join(
            str(row.get(key) or "")
            for key in ("event_types", "event_audiences", "title", "description")
        )
        event_id = safe_id(f"cpl-{row.get('event_id') or title}")
        page = row.get("event_page") or {}
        source_url = page.get("url") if isinstance(page, dict) else ""
        if not source_url:
            source_url = CPL_DATASET
        events.append(
            Event(
                id=event_id,
                title=title,
                description=description,
                start=start,
                end=end,
                timezone="America/Chicago",
                venue=venue,
                address=html_to_text(row.get("location_address")),
                city="Chicago",
                state="IL",
                postal_code=str(row.get("location_zip") or ""),
                country="US",
                lat=_point_lat(row.get("location")),
                lon=_point_lon(row.get("location")),
                category=categorize(kinds, "library-programs"),
                source_id="chicago-public-library",
                source_name="Chicago Public Library",
                source_url=source_url,
                source_dataset=CPL_DATASET,
                free_basis=(
                    "Chicago Public Library open data lists this upcoming program. "
                    "The library describes its public programs as free, and this record does not list a price."
                ),
                updated_at=fetched_at,
                source_updated_at=None,
                online=online,
                free_verified=True,
            )
        )
    return events


def parse_nyc_parks(rows: list[dict], fetched_at: datetime) -> list[Event]:
    """NYC Parks events whose own text says they are free."""
    events: list[Event] = []
    for row in rows:
        title = html_to_text(row.get("title"))
        description = html_to_text(row.get("description"))
        if not explicitly_free(f"{title} {description}"):
            continue
        start = _parse_soda_stamp(row.get("starttime"), EASTERN)
        if start is None:
            continue
        end = _parse_soda_stamp(row.get("endtime"), EASTERN)
        borough, metro = _nyc_borough(str(row.get("parkids") or ""))
        link = row.get("link") or {}
        source_url = link.get("url") if isinstance(link, dict) else ""
        if source_url.startswith("http://"):
            source_url = "https://" + source_url[len("http://") :]
        if not source_url:
            continue
        lat, lon = _nyc_coords(row.get("coordinates"))
        events.append(
            Event(
                id=safe_id(f"nyc-{row.get('guid') or title}"),
                title=title,
                description=description,
                start=start,
                end=end,
                timezone="America/New_York",
                venue=html_to_text(row.get("parknames")) or html_to_text(row.get("location")) or "NYC Parks",
                address=html_to_text(row.get("location")),
                city=borough,
                state="NY",
                postal_code="",
                country="US",
                lat=lat,
                lon=lon,
                category=categorize(f"{title} {description} {row.get('categories') or ''}", "outdoors-parks"),
                source_id="nyc-parks",
                source_name="NYC Parks via NYC Open Data",
                source_url=source_url,
                source_dataset=NYC_DATASET,
                free_basis="The NYC Parks listing text says this event is free, and it does not name a price.",
                updated_at=fetched_at,
                source_updated_at=None,
                online=False,
                free_verified=True,
                metro=metro,
            )
        )
    return events


def parse_austin(xml_bytes: bytes, fetched_at: datetime) -> list[Event]:
    """Austin Public Library RSS. The city publishes this feed for reuse. Past items expire."""
    root = ElementTree.fromstring(xml_bytes)
    events: list[Event] = []
    for item in root.findall("./channel/item"):
        title = html_to_text(item.findtext("title"))
        description = html_to_text(item.findtext("description"))
        if paid_signal(f"{title} {description}"):
            continue
        pub = item.findtext("pubDate")
        if not pub:
            continue
        start = parsedate_to_datetime(pub).astimezone(CHICAGO)
        link = (item.findtext("link") or "").strip()
        guid = (item.findtext("guid") or link or title).strip()
        venue, rest = _austin_venue(description)
        online = bool(re.search(r"\b(online|virtual|zoom)\b", f"{title} {venue}", re.I))
        events.append(
            Event(
                id=safe_id("apl-" + guid.rsplit("/", 1)[-1]),
                title=title,
                description=rest or description,
                start=start,
                end=None,
                timezone="America/Chicago",
                venue=venue,
                address="",
                city="Austin",
                state="TX",
                postal_code="",
                country="US",
                lat=None,
                lon=None,
                category=categorize(f"{title} {description}", "library-programs"),
                source_id="austin-public-library",
                source_name="Austin Public Library",
                source_url=link or AUSTIN_DATASET,
                source_dataset=AUSTIN_DATASET,
                free_basis=(
                    "Austin Public Library publishes this feed so other sites can list its programs. "
                    "Library programs are free public events, and this item does not list a price. "
                    "The feed does not include an end time."
                ),
                updated_at=fetched_at,
                source_updated_at=None,
                online=online,
                free_verified=True,
            )
        )
    return events


def parse_loc(results: list[dict], fetched_at: datetime) -> list[Event]:
    """Library of Congress public programs.

    Included when attendance is open, registration, or a timed-entry pass and
    the text does not name a price. Ticketed rows are included only when the
    text itself says admission is free. Packard Campus is Culpeper, Virginia.
    Other unknown campuses are dropped rather than guessed.
    """
    events: list[Event] = []
    for row in results:
        if row.get("access_restricted") is True:
            continue
        item = row.get("item") or {}
        audience = str(item.get("audience") or "public").lower()
        if audience and audience not in {"public", "general"}:
            continue
        status = str(item.get("event_status") or "definite").lower()
        if status in {"cancelled", "canceled"}:
            continue
        title = html_to_text(row.get("title"))
        description = html_to_text(" ".join(row.get("description") or []))
        condition = str(item.get("attendance_conditions") or "").lower()
        text = f"{title} {description}"
        if paid_signal(text):
            continue
        if condition == "ticket":
            allowed = explicitly_free(text)
        else:
            allowed = condition in {"none", "registration", "timed_entry_passes"}
        if not allowed:
            continue
        place = _loc_place(row)
        if place is None:
            continue
        start_raw = item.get("event_start_time_local") or item.get("event_start_date_local")
        start = _parse_soda_stamp(start_raw, EASTERN) if start_raw else None
        if start is None:
            continue
        end_raw = item.get("event_end_time_local")
        end = _parse_soda_stamp(end_raw, EASTERN) if end_raw else None
        source_url = row.get("url") or ""
        if not str(source_url).startswith("http"):
            continue
        stamp = row.get("timestamp") or row.get("extract_timestamp")
        source_updated = _parse_soda_stamp(stamp, EASTERN) if stamp else None
        event_key = item.get("event_id") or row.get("id") or title
        events.append(
            Event(
                id=safe_id(f"loc-{event_key}-{start.strftime('%Y%m%d%H%M')}"),
                title=title,
                description=description,
                start=start,
                end=end,
                timezone="America/New_York",
                venue=place["venue"],
                address="",
                city=place["city"],
                state=place["state"],
                postal_code="",
                country="US",
                lat=None,
                lon=None,
                category=categorize(f"{title} {description} {' '.join(row.get('subject') or [])}", "library-programs"),
                source_id="library-of-congress",
                source_name="Library of Congress",
                source_url=source_url,
                source_dataset=LOC_EVENTS,
                free_basis=(
                    "Library of Congress public program. Attendance is open, by free registration, "
                    "or by timed-entry pass, and the listing does not name a price."
                    if condition != "ticket"
                    else "The Library of Congress listing says this ticketed program is free."
                ),
                updated_at=fetched_at,
                source_updated_at=source_updated,
                online=place["online"],
                free_verified=True,
            )
        )
    return events


def parse_empire(rows: list[dict], fetched_at: datetime) -> list[Event]:
    """Empire State Plaza events with an admission field that says free."""
    events: list[Event] = []
    for row in rows:
        admission = str(row.get("admission") or "")
        if not _empire_free(admission):
            continue
        event_day = _parse_soda_stamp(row.get("eventdate"), EASTERN)
        if event_day is None:
            continue
        start = _apply_clock(event_day, str(row.get("starttime") or ""))
        end = _apply_clock(event_day, str(row.get("endtime") or ""))
        title = html_to_text(row.get("eventname"))
        description = html_to_text(row.get("eventdescription"))
        if paid_signal(f"{title} {description}"):
            continue
        events.append(
            Event(
                id=safe_id(f"empire-{row.get('eventid') or title}-{start.strftime('%Y%m%d%H%M')}"),
                title=title,
                description=description,
                start=start,
                end=end if end > start else None,
                timezone="America/New_York",
                venue=html_to_text(row.get("eventlocation")) or "Empire State Plaza",
                address="Empire State Plaza",
                city="Albany",
                state="NY",
                postal_code="",
                country="US",
                lat=None,
                lon=None,
                category=categorize(f"{title} {description}", "outdoors-parks"),
                source_id="empire-state-plaza",
                source_name="Empire State Plaza (NYS Office of General Services)",
                source_url="https://empirestateplaza.ny.gov/",
                source_dataset=EMPIRE_DATASET,
                free_basis=f"The state's admission field says “{admission.strip()}” and does not list a price.",
                updated_at=fetched_at,
                source_updated_at=None,
                online=False,
                free_verified=True,
            )
        )
    return events


def parse_nps(payload: dict, fetched_at: datetime) -> list[Event]:
    """National Park Service events. A record counts only when the API marks it free."""
    rows = payload.get("data") if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        return []
    events: list[Event] = []
    for row in rows:
        if not _nps_is_free(row):
            continue
        state = _first_state(row)
        if state not in STATE_ZONES:
            continue
        zone = ZoneInfo(STATE_ZONES[state])
        start, end = _nps_times(row, zone)
        if start is None:
            continue
        title = html_to_text(row.get("title"))
        description = html_to_text(row.get("description"))
        if paid_signal(f"{title} {description} {row.get('feeinfo') or ''}"):
            continue
        info = row.get("infourl") or row.get("url") or "https://www.nps.gov/"
        park = html_to_text(row.get("parkfullname") or row.get("location") or "National Park Service")
        lat = _float_or_none(row.get("latitude"))
        lon = _float_or_none(row.get("longitude"))
        events.append(
            Event(
                id=safe_id(f"nps-{row.get('id')}-{start.strftime('%Y%m%d%H%M')}"),
                title=title,
                description=description,
                start=start,
                end=end,
                timezone=STATE_ZONES[state],
                venue=park,
                address=html_to_text(row.get("location")),
                city=park,
                state=state,
                postal_code="",
                country="US",
                lat=lat,
                lon=lon,
                category=categorize(f"{title} {description} {' '.join(row.get('types') or [])}", "outdoors-parks"),
                source_id="national-park-service",
                source_name="National Park Service",
                source_url=str(info),
                source_dataset="https://www.nps.gov/subjects/developer/api-documentation.htm",
                free_basis="The National Park Service event record is marked free and does not name a price.",
                updated_at=fetched_at,
                source_updated_at=None,
                online=bool(re.search(r"\bvirtual\b|\bonline\b", f"{title} {park}", re.I)),
                free_verified=True,
            )
        )
    return events


def parse_ticketmaster(payload: dict, fetched_at: datetime) -> list[Event]:
    """Ticketmaster Discovery events priced at $0 in the United States."""
    embedded = payload.get("_embedded") if isinstance(payload, dict) else None
    rows = (embedded or {}).get("events") if isinstance(embedded, dict) else None
    if rows is None and isinstance(payload, dict):
        rows = payload.get("events")
    if not isinstance(rows, list):
        return []
    events: list[Event] = []
    for row in rows:
        if not _ticketmaster_free(row):
            continue
        venues = ((row.get("_embedded") or {}).get("venues") or [])
        venue = venues[0] if venues else {}
        country = ((venue.get("country") or {}).get("countryCode") or "")
        state = ((venue.get("state") or {}).get("stateCode") or "")
        if country.upper() != "US" or state.upper() not in STATE_ZONES:
            continue
        status = ((row.get("dates") or {}).get("status") or {}).get("code", "")
        if str(status).lower() in {"cancelled", "canceled"}:
            continue
        start, end, zone_name = _ticketmaster_times(row, state.upper())
        if start is None:
            continue
        city = ((venue.get("city") or {}).get("name") or "").strip()
        if not city:
            continue
        title = html_to_text(row.get("name"))
        description = html_to_text(row.get("info") or row.get("pleaseNote") or "")
        if paid_signal(description) and not _ticketmaster_free(row):
            continue
        classifications = " ".join(
            " ".join(
                str((part or {}).get("name") or "")
                for part in (
                    block.get("segment"),
                    block.get("genre"),
                    block.get("subGenre"),
                )
            )
            for block in (row.get("classifications") or [])
            if isinstance(block, dict)
        )
        loc = venue.get("location") or {}
        events.append(
            Event(
                id=safe_id(f"tm-{row.get('id')}"),
                title=title,
                description=description,
                start=start,
                end=end,
                timezone=zone_name,
                venue=html_to_text(venue.get("name")) or city,
                address=html_to_text((venue.get("address") or {}).get("line1")),
                city=city,
                state=state.upper(),
                postal_code=str(venue.get("postalCode") or ""),
                country="US",
                lat=_float_or_none(loc.get("latitude")),
                lon=_float_or_none(loc.get("longitude")),
                category=categorize(f"{title} {description} {classifications}", "music"),
                source_id="ticketmaster",
                source_name="Ticketmaster Discovery API",
                source_url=str(row.get("url") or ""),
                source_dataset="https://developer.ticketmaster.com/products-and-docs/apis/discovery-api/v2/",
                free_basis="Ticketmaster lists every price range for this US event at $0.00.",
                updated_at=fetched_at,
                source_updated_at=None,
                online=False,
                free_verified=True,
            )
        )
    return events


def fetch_chicago(now: datetime) -> tuple[list[Event], str]:
    day = now.astimezone(EASTERN).date().isoformat()
    query = urllib.parse.urlencode(
        {
            "$limit": 5000,
            "$where": f"start >= '{day}T00:00:00' AND cancelled != true",
            "$order": "start",
        }
    )
    rows = fetch_json(f"{CPL_API}?{query}")
    if not isinstance(rows, list):
        raise ValueError("Chicago library response was not a list")
    return parse_chicago(rows, now), f"Read {len(rows)} upcoming rows from the open-data API."


def fetch_nyc(now: datetime) -> tuple[list[Event], str]:
    rows = fetch_json(f"{NYC_API}?$limit=2000")
    if not isinstance(rows, list):
        raise ValueError("NYC Parks response was not a list")
    events = parse_nyc_parks(rows, now)
    return events, f"Read {len(rows)} rows. Kept those whose text says the event is free."


def fetch_austin(now: datetime) -> tuple[list[Event], str]:
    try:
        payload = fetch_bytes(AUSTIN_FEED)
    except urllib.error.HTTPError as exc:
        if exc.code == 403:
            raise RuntimeError(
                "The city feed returned 403, so no Austin events were added. The block was not bypassed."
            ) from exc
        raise
    events = parse_austin(payload, now)
    return events, f"Read the public RSS feed ({payload.count(b'<item>')} items)."


def fetch_loc(now: datetime) -> tuple[list[Event], str]:
    """Page through loc.gov JSON. robots.txt asks for a 5 second crawl delay.

    A 404 means that page is past the end of the result set. Earlier pages are kept.
    """
    windows = _loc_windows(now.astimezone(EASTERN).date(), months=4)
    seen: set[str] = set()
    collected: list[dict] = []
    requests_made = 0
    for start, end in windows:
        for page in range(1, 6):
            if requests_made:
                time.sleep(5)
            url = (
                f"{LOC_EVENTS}?fo=json&c=40&sp={page}"
                f"&dates={start.isoformat()}/{end.isoformat()}"
            )
            print(f"  loc {start.isoformat()} page {page}", flush=True)
            try:
                payload = fetch_json(url)
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    break
                raise
            requests_made += 1
            results = ((payload.get("content") or {}).get("results") or []) if isinstance(payload, dict) else []
            fresh = [row for row in results if row.get("id") not in seen]
            for row in fresh:
                if row.get("id"):
                    seen.add(row["id"])
            collected.extend(fresh)
            # A short page is not the end. loc.gov has returned a partial page and then more.
            # The next request ends the window when it is empty, a repeat, or a 404.
            if not results or not fresh:
                break
    events = parse_loc(collected, now)
    return events, f"Read {len(collected)} event records across {requests_made} requests, waiting 5 seconds between them."


def fetch_empire(now: datetime) -> tuple[list[Event], str]:
    day = now.astimezone(EASTERN).date().isoformat()
    query = urllib.parse.urlencode(
        {
            "$limit": 2000,
            "$where": f"eventdate >= '{day}T00:00:00.000'",
            "$order": "eventdate",
        }
    )
    rows = fetch_json(f"{EMPIRE_API}?{query}")
    if not isinstance(rows, list):
        raise ValueError("Empire State Plaza response was not a list")
    events = parse_empire(rows, now)
    return events, f"Read {len(rows)} upcoming rows. Kept those with admission marked free."


def fetch_nps(now: datetime, api_key: str) -> tuple[list[Event], str]:
    if not api_key:
        return [], "Pending. Set the NPS_API_KEY secret to query developer.nps.gov. No events are invented without it."
    start = now.astimezone(EASTERN).date().isoformat()
    end = (now.astimezone(EASTERN).date() + timedelta(days=60)).isoformat()
    headers = {"X-Api-Key": api_key}
    collected: list[dict] = []
    for page in range(1, 6):
        query = urllib.parse.urlencode(
            {
                "dateStart": start,
                "dateEnd": end,
                "expandRecurring": "true",
                "pageSize": 200,
                "pageNumber": page,
            }
        )
        payload = fetch_json(f"{NPS_API}?{query}", headers=headers)
        rows = payload.get("data") if isinstance(payload, dict) else []
        if not isinstance(rows, list) or not rows:
            break
        collected.extend(rows)
        if len(rows) < 200:
            break
    events = parse_nps({"data": collected}, now)
    return events, f"Read {len(collected)} NPS records. Kept those the API marks free, in a US state."


def fetch_ticketmaster(now: datetime, api_key: str) -> tuple[list[Event], str]:
    if not api_key:
        return [], (
            "Pending. Set the TICKETMASTER_API_KEY secret. "
            "The fetcher keeps US events whose price ranges are all $0 and drops every other country."
        )
    start = now.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ")
    end = (now + timedelta(days=60)).astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ")
    collected: list[dict] = []
    for page in range(3):
        query = urllib.parse.urlencode(
            {
                "apikey": api_key,
                "countryCode": "US",
                "startDateTime": start,
                "endDateTime": end,
                "size": 100,
                "page": page,
                "sort": "date,asc",
            }
        )
        payload = fetch_json(f"{TICKETMASTER_API}?{query}")
        rows = ((payload.get("_embedded") or {}).get("events") or []) if isinstance(payload, dict) else []
        collected.extend(rows)
        pages = ((payload.get("page") or {}).get("totalPages") or 1) if isinstance(payload, dict) else 1
        if page + 1 >= int(pages) or not rows:
            break
    events = parse_ticketmaster({"_embedded": {"events": collected}}, now)
    return events, f"Read {len(collected)} US Discovery records. Kept those priced only at $0."


def _point_lat(point: dict | None) -> float | None:
    if isinstance(point, dict) and point.get("coordinates"):
        return _float_or_none(point["coordinates"][1])
    return None


def _point_lon(point: dict | None) -> float | None:
    if isinstance(point, dict) and point.get("coordinates"):
        return _float_or_none(point["coordinates"][0])
    return None


def _nyc_coords(value: str | None) -> tuple[float | None, float | None]:
    if not value or "," not in value:
        return None, None
    lat_text, lon_text = value.split(",", 1)
    return _float_or_none(lat_text), _float_or_none(lon_text)


def _nyc_borough(park_id: str) -> tuple[str, str]:
    letter = park_id.strip()[:1].upper()
    borough = NYC_BOROUGHS.get(letter)
    if borough:
        return borough, "New York City"
    return "New York", "New York City"


def _austin_venue(description: str) -> tuple[str, str]:
    if " - " in description:
        venue, rest = description.split(" - ", 1)
        venue = venue.strip()
        if 2 <= len(venue) <= 80:
            return venue, rest.strip()
    return "Austin Public Library", description


def _loc_place(row: dict) -> dict | None:
    item = row.get("item") or {}
    campus = str(item.get("campus") or "").strip().lower()
    locations = [str(part) for part in (row.get("location") or [])]
    lowered = [part.lower() for part in locations]
    online = campus == "online only" or "online only" in lowered or item.get("online_only") in (True, "true", "1")
    in_person = "in person" in lowered
    if online and not in_person:
        return {"city": "Washington", "state": "DC", "venue": "Library of Congress (online)", "online": True}
    venue = _loc_venue(locations)
    if campus == "packard campus" or any("packard" in part for part in lowered):
        return {"city": "Culpeper", "state": "VA", "venue": venue or "Packard Campus", "online": False}
    if campus in {"main campus", "capitol campus"} or any("jefferson" in part or "madison" in part for part in lowered):
        return {"city": "Washington", "state": "DC", "venue": venue or "Library of Congress", "online": False}
    return None


def _loc_venue(locations: list[str]) -> str:
    skip = {"in person", "online", "online only", "main campus", "capitol campus", "e"}
    parts: list[str] = []
    for raw in locations:
        if raw.lower() in skip or len(raw) < 3:
            continue
        label = raw.title() if raw.islower() else raw
        if label not in parts:
            parts.append(label)
    return ", ".join(parts[:3])


def _empire_free(admission: str) -> bool:
    text = admission.strip()
    if not text or paid_signal(text):
        return False
    if re.search(r"\b(except|rental|donation|fundraiser|vip|price)\b", text, re.I):
        return False
    low = text.lower().strip(" .-*")
    if low.startswith("freedom"):
        return False
    if low in {"free", "no admission fee", "no fee", "no charge", "complimentary", "free to attend", "free to the public"}:
        return True
    if low.startswith("free"):
        return explicitly_free(text)
    return False


def _apply_clock(day: datetime, clock: str) -> datetime:
    match = re.search(r"(\d{1,2})(?::(\d{2}))?\s*([ap]\.?m\.?)?", clock.strip(), re.I)
    if not match:
        return day.replace(hour=12, minute=0, second=0, microsecond=0)
    hour = int(match.group(1))
    minute = int(match.group(2) or 0)
    meridiem = (match.group(3) or "").lower().replace(".", "")
    if meridiem == "pm" and hour < 12:
        hour += 12
    if meridiem == "am" and hour == 12:
        hour = 0
    hour = min(hour, 23)
    minute = min(minute, 59)
    return day.replace(hour=hour, minute=minute, second=0, microsecond=0)


def _nps_is_free(row: dict) -> bool:
    for key in ("isfree", "isFree", "free"):
        if key in row and row[key] is not None:
            return str(row[key]).strip().lower() in {"true", "1", "yes"}
    fee = str(row.get("feeinfo") or "")
    return bool(fee) and explicitly_free(fee)


def _first_state(row: dict) -> str:
    for key in ("statecode", "stateCode", "state"):
        value = row.get(key)
        if isinstance(value, str) and value.strip().upper() in STATE_ZONES:
            return value.strip().upper()
        if isinstance(value, list):
            for item in value:
                code = str(item).strip().upper()
                if code in STATE_ZONES:
                    return code
    return ""


def _nps_times(row: dict, zone: ZoneInfo) -> tuple[datetime | None, datetime | None]:
    start_day = str(row.get("datestart") or row.get("dateStart") or row.get("date") or "")[:10]
    end_day = str(row.get("dateend") or row.get("dateEnd") or start_day)[:10]
    try:
        start_date = date.fromisoformat(start_day)
    except ValueError:
        return None, None
    times = row.get("times") or []
    start_clock, end_clock = "09:00", ""
    if times and isinstance(times[0], dict):
        block = times[0]
        start_clock = str(block.get("timestart") or block.get("time") or "09:00")
        end_clock = str(block.get("timeend") or "")
        if " - " in start_clock and not block.get("timestart"):
            start_clock, end_clock = [part.strip() for part in start_clock.split(" - ", 1)]
    start = _apply_clock(datetime(start_date.year, start_date.month, start_date.day, tzinfo=zone), start_clock)
    end = None
    if end_day:
        try:
            end_date = date.fromisoformat(end_day)
        except ValueError:
            end_date = start_date
        if end_clock:
            end = _apply_clock(datetime(end_date.year, end_date.month, end_date.day, tzinfo=zone), end_clock)
    return start, end


def _ticketmaster_free(row: dict) -> bool:
    ranges = row.get("priceRanges") or []
    if not ranges:
        return False
    for block in ranges:
        if not isinstance(block, dict):
            return False
        currency = str(block.get("currency") or "USD").upper()
        if currency != "USD":
            return False
        try:
            low = float(block.get("min"))
            high = float(block.get("max"))
        except (TypeError, ValueError):
            return False
        if low != 0 or high != 0:
            return False
    return True


def _ticketmaster_times(row: dict, state: str) -> tuple[datetime | None, datetime | None, str]:
    dates = row.get("dates") or {}
    zone_name = dates.get("timezone") or STATE_ZONES[state]
    try:
        zone = ZoneInfo(zone_name)
    except Exception:
        zone_name = STATE_ZONES[state]
        zone = ZoneInfo(zone_name)
    start_block = dates.get("start") or {}
    local_date = start_block.get("localDate")
    local_time = start_block.get("localTime") or "12:00:00"
    if not local_date:
        return None, None, zone_name
    try:
        start = datetime.fromisoformat(f"{local_date}T{local_time}").replace(tzinfo=zone)
    except ValueError:
        return None, None, zone_name
    end_block = dates.get("end") or {}
    end = None
    if end_block.get("localDate"):
        end_time = end_block.get("localTime") or "23:59:00"
        try:
            end = datetime.fromisoformat(f"{end_block['localDate']}T{end_time}").replace(tzinfo=zone)
        except ValueError:
            end = None
    return start, end, zone_name


def _loc_windows(today: date, months: int) -> list[tuple[date, date]]:
    windows: list[tuple[date, date]] = []
    year, month = today.year, today.month
    cursor = today
    for _ in range(months):
        if month == 12:
            next_year, next_month = year + 1, 1
        else:
            next_year, next_month = year, month + 1
        last = date(next_year, next_month, 1) - timedelta(days=1)
        windows.append((cursor, last))
        year, month = next_year, next_month
        cursor = date(year, month, 1)
    return windows


def _float_or_none(value) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def source_catalog() -> list[dict[str, str]]:
    return [
        {
            "id": "chicago-public-library",
            "name": "Chicago Public Library",
            "kind": "Open data API",
            "terms": "City of Chicago open-data portal, dataset vsdy-d8k7. The SODA API is the published feed. robots.txt does not disallow /resource/.",
            "free": "Library programs are described by CPL as free. Rows that name a price, and field trips that do not say they are free, are dropped.",
            "place": "Chicago, Illinois",
        },
        {
            "id": "nyc-parks",
            "name": "NYC Parks via NYC Open Data",
            "kind": "Open data API",
            "terms": "NYC Open Data Law lets the public reuse the dataset w3wp-dpdi. The parks website XML feed is not used, because robots.txt disallows /xml/.",
            "free": "Only rows whose title or description says the event is free, with no price named.",
            "place": "New York City, New York",
        },
        {
            "id": "austin-public-library",
            "name": "Austin Public Library",
            "kind": "RSS feed the city published for reuse",
            "terms": "data.austintexas.gov lists the feed as public domain and says it can be used to show library events on another site. robots.txt allows the feed.",
            "free": "Library programs. Items that name a price are dropped. The feed has no end time, so a listing expires when the start time passes.",
            "place": "Austin, Texas",
        },
        {
            "id": "library-of-congress",
            "name": "Library of Congress",
            "kind": "Public JSON on loc.gov",
            "terms": "US government work. The events search supports ?fo=json. robots.txt allows /events/ and asks for a 5 second crawl delay, which the refresh follows.",
            "free": "Public programs with open attendance, registration, or timed-entry passes, and no price in the text. Ticketed rows need the text to say free.",
            "place": "Washington, DC, and the Packard Campus in Culpeper, Virginia. Online programs are labeled online and tied to the Library in Washington.",
        },
        {
            "id": "empire-state-plaza",
            "name": "Empire State Plaza",
            "kind": "New York State open data",
            "terms": "data.ny.gov dataset w7m2-v3g2, published by the NYS Office of General Services.",
            "free": "The admission column must say free and must not name a price. The copy checked for this build had no upcoming rows after 2025.",
            "place": "Albany, New York",
        },
        {
            "id": "national-park-service",
            "name": "National Park Service",
            "kind": "Official API, free key",
            "terms": "developer.nps.gov. The key stays in CI secrets and is not written into the site.",
            "free": "A record is kept only when the API marks it free. Parks are in the United States, and a US state code is required.",
            "place": "US national parks, once a key is set",
        },
        {
            "id": "ticketmaster",
            "name": "Ticketmaster Discovery API",
            "kind": "Official API, free key",
            "terms": "Queried with countryCode=US. Each listing links to the Ticketmaster page. Confirm the Discovery API terms before enabling the key.",
            "free": "Every price range must be $0.00 USD. Events with no price, or any price above $0, are dropped.",
            "place": "United States venues only",
        },
    ]
