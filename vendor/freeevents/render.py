"""Render the static site. Every public event has already passed publishable()."""

from __future__ import annotations

import json
import shutil
from datetime import datetime
from html import escape
from pathlib import Path
from zoneinfo import ZoneInfo

from freeevents.geo import US_STATES, slugify, state_name
from freeevents.model import Event
from freeevents.rules import CATEGORIES, CATEGORY_LABELS, on_dates, weekend_dates
from freeevents.sources import SKIPPED_SOURCES, source_catalog

EASTERN = ZoneInfo("America/New_York")
ROOT = Path(__file__).resolve().parent
PAGE_SIZE = 36


def human_utc(moment: datetime) -> str:
    utc = moment.astimezone(ZoneInfo("UTC"))
    return f"{utc.strftime('%B')} {utc.day}, {utc.year}, {utc.strftime('%H:%M')} UTC"


def clock(moment: datetime) -> str:
    hour = moment.hour % 12 or 12
    suffix = "a.m." if moment.hour < 12 else "p.m."
    if moment.minute:
        return f"{hour}:{moment.minute:02d} {suffix}"
    return f"{hour} {suffix}"


def time_label(event: Event) -> str:
    if event.end:
        span = f"{clock(event.start)}–{clock(event.end)}"
    else:
        span = f"{clock(event.start)} (end time not in the source)"
    return span


def when_label(event: Event) -> str:
    start = event.start
    return f"{start.strftime('%A')}, {start.strftime('%B')} {start.day}, {start.year} · {time_label(event)}"


def event_path(event: Event) -> str:
    return f"event/{event.id}/"


def state_path(state: str) -> str:
    return f"{state.lower()}/"


def city_path(state: str, city: str) -> str:
    return f"{state.lower()}/{slugify(city)}/"


def metro_path(state: str, metro: str) -> str:
    return f"{state.lower()}/{slugify(metro)}/"


def render_site(events: list[Event], status: dict, out_dir: Path, site_url: str) -> None:
    if any(event.sample or event.country != "US" for event in events):
        raise RuntimeError("Refusing to render sample data or a non-US event")
    out_dir = Path(out_dir)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    shutil.copytree(ROOT / "assets", out_dir / "assets")
    site_url = site_url.rstrip("/")
    editorial = datetime.fromisoformat(status["built_at"]).astimezone(EASTERN).date()
    weekend = weekend_dates(editorial)
    weekend_set = set(weekend)
    context = {
        "events": events,
        "status": status,
        "site_url": site_url,
        "editorial": editorial,
        "weekend": weekend,
        "weekend_set": weekend_set,
    }
    pages: list[tuple[str, str]] = []

    def add(path: str, html: str) -> None:
        if not path.startswith("/"):
            path = "/" + path
        pages.append((path, html))
        target = out_dir / path.lstrip("/")
        if path.endswith("/") or path == "/":
            target = out_dir / path.strip("/") / "index.html"
            if path == "/":
                target = out_dir / "index.html"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(html, encoding="utf-8")

    add("/", page_home(context))
    add("/today/", page_listing(context, "Free events today in the United States", "Free events happening today across the United States.", [event for event in events if event.start.date() == editorial], "/today/", "Today"))
    add("/this-weekend/", page_listing(context, "Free events this weekend in the United States", "Free events on the coming Saturday and Sunday.", [event for event in events if on_dates(event, weekend_set)], "/this-weekend/", "This weekend"))
    for slug, label in CATEGORIES:
        matched = [event for event in events if event.category == slug]
        add(
            f"/category/{slug}/",
            page_listing(
                context,
                f"Free {label.lower()} in the United States",
                f"Upcoming free {label.lower()} from public US sources.",
                matched,
                f"/category/{slug}/",
                label,
            ),
        )
    for state in sorted({event.state for event in events}):
        state_events = [event for event in events if event.state == state]
        add(state_path(state), page_state(context, state, state_events))
        add(state_path(state) + "today/", page_listing(context, f"Free events in {state_name(state)} today", f"Free events in {state_name(state)} on {editorial.strftime('%B')} {editorial.day}.", [event for event in state_events if event.start.date() == editorial], "/" + state_path(state) + "today/", state_name(state)))
        add(state_path(state) + "this-weekend/", page_listing(context, f"Free events in {state_name(state)} this weekend", f"Free events in {state_name(state)} this weekend.", [event for event in state_events if on_dates(event, weekend_set)], "/" + state_path(state) + "this-weekend/", state_name(state)))
        cities = sorted({event.city for event in state_events})
        for city in cities:
            city_events = [event for event in state_events if event.city == city]
            write_paged(add, context, city_events, city_path(state, city), f"Free events in {city}, {state_name(state)}", f"Upcoming free events in {city}, {state_name(state)}, with the source and the time each listing was checked.")
            add(city_path(state, city) + "today/", page_listing(context, f"Free events in {city} today", f"Free events in {city}, {state_name(state)} today.", [event for event in city_events if event.start.date() == editorial], "/" + city_path(state, city) + "today/", city))
            add(city_path(state, city) + "this-weekend/", page_listing(context, f"Free events in {city} this weekend", f"Free events in {city}, {state_name(state)} this weekend.", [event for event in city_events if on_dates(event, weekend_set)], "/" + city_path(state, city) + "this-weekend/", city))
        metros = sorted({event.metro for event in state_events if event.metro})
        for metro in metros:
            metro_events = [event for event in state_events if event.metro == metro]
            if slugify(metro) in {slugify(city) for city in cities}:
                continue
            write_paged(add, context, metro_events, metro_path(state, metro), f"Free events in {metro}", f"Free events across {metro} from public sources.")
            add(metro_path(state, metro) + "this-weekend/", page_listing(context, f"Free events in {metro} this weekend", f"Free events in {metro} this weekend.", [event for event in metro_events if on_dates(event, weekend_set)], "/" + metro_path(state, metro) + "this-weekend/", metro))
    for event in events:
        add("/" + event_path(event), page_event(context, event))
    add("/submit/", page_submit(context))
    add("/about/", page_about(context))
    add("/sources/", page_sources(context))
    add("/privacy/", page_privacy(context))
    add("/terms/", page_terms(context))
    add("/corrections/", page_corrections(context))
    add_file(out_dir, "events.json", json.dumps([index_row(event) for event in events], ensure_ascii=False))
    add_file(out_dir, "robots.txt", robots_txt(site_url))
    add_file(out_dir, "sitemap.xml", sitemap(site_url, pages))
    add_file(out_dir, "favicon.svg", FAVICON)
    add_file(out_dir, "404.html", layout(context, "Page not found", "That page is not in this build of Free Events USA.", "/404.html", "<h1>Page not found</h1><p>The listing may have expired, or the address is wrong. <a href=\"/\">Back to the calendar</a>.</p>", "404"))
    add_file(out_dir, "_headers", HEADERS)
    add_file(out_dir, "_redirects", "# Real HTML files. No single-page fallback.\n")
    (out_dir / "status.json").write_text(json.dumps(status, indent=2), encoding="utf-8")


def write_paged(add, context, events, base, title, description) -> None:
    pages = max(1, (len(events) + PAGE_SIZE - 1) // PAGE_SIZE)
    for index in range(pages):
        chunk = events[index * PAGE_SIZE : (index + 1) * PAGE_SIZE]
        path = base if index == 0 else f"{base}page/{index + 1}/"
        extra = ""
        if pages > 1:
            links = []
            if index > 0:
                prev = base if index == 1 else f"{base}page/{index}/"
                links.append(f"<a href=\"/{prev}\">Previous</a>")
            links.append(f"Page {index + 1} of {pages}")
            if index + 1 < pages:
                links.append(f"<a href=\"/{base}page/{index + 2}/\">Next</a>")
            extra = "<p class=\"muted\">" + " · ".join(links) + "</p>"
        add("/" + path, page_listing(context, title if index == 0 else f"{title} — page {index + 1}", description, chunk, "/" + path, title, extra=extra, total=len(events)))


def index_row(event: Event) -> dict:
    haystack = " ".join(
        [event.title, event.venue, event.city, event.state, state_name(event.state), event.category.replace("-", " ")]
    ).lower()
    return {
        "id": event.id,
        "title": event.title,
        "start": event.start.isoformat(),
        "end": (event.end or event.start).isoformat(),
        "city": event.city,
        "state": event.state,
        "citySlug": slugify(event.city),
        "stateSlug": event.state.lower(),
        "category": event.category,
        "venue": event.venue,
        "path": event_path(event),
        "source": event.source_name,
        "updated": human_utc(event.updated_at),
        "online": event.online,
        "dow": event.start.strftime("%a"),
        "dom": str(event.start.day),
        "mon": event.start.strftime("%b"),
        "timeLabel": time_label(event),
        "haystack": haystack,
    }


def card(event: Event) -> str:
    end = (event.end or event.start).isoformat()
    online = " · Online" if event.online else ""
    label = CATEGORY_LABELS.get(event.category, "Event")
    return f"""
<article class="card" data-end="{escape(end)}" data-start="{escape(event.start.isoformat())}">
  <a class="card-link" href="/{event_path(event)}">
    <p class="date-badge"><span class="dow">{escape(event.start.strftime('%a'))}</span><span class="dom">{event.start.day}</span><span class="mon">{escape(event.start.strftime('%b'))}</span></p>
    <div>
      <p class="kicker">{escape(label)} · {escape(event.city)}, {escape(event.state)}{online}</p>
      <h3>{escape(event.title)}</h3>
      <p>{escape(event.venue)} · {escape(time_label(event))}</p>
      <p class="source-line">{escape(event.source_name)} · Checked {escape(human_utc(event.updated_at))}</p>
    </div>
  </a>
</article>"""


def listing_body(events: list[Event], intro: str, extra: str = "", total: int | None = None) -> str:
    count = total if total is not None else len(events)
    if not events:
        cards = """<p class="empty" data-empty>No free events in this list right now. Past events are removed on the daily refresh, and this page only shows events we can verify are free and in the United States.</p>"""
    else:
        cards = f'<div class="results">{"".join(card(event) for event in events)}</div>'
        if extra:
            cards += extra
    return f"""
<p class="muted"><span data-count>{count}</span> listed · United States only · each card names its source</p>
<p>{escape(intro)}</p>
<div data-listing>
  {cards}
  <p class="empty" data-empty hidden>Those listings have ended. The next refresh will replace this page.</p>
</div>"""


def item_list_schema(events: list[Event], canonical: str, title: str) -> str:
    from urllib.parse import urlsplit

    parts = urlsplit(canonical)
    origin = f"{parts.scheme}://{parts.netloc}"
    items = [
        {
            "@type": "ListItem",
            "position": index,
            "url": f"{origin}/{event_path(event)}",
            "name": event.title,
        }
        for index, event in enumerate(events[:24], start=1)
    ]
    payload = {"@context": "https://schema.org", "@type": "ItemList", "name": title, "itemListElement": items}
    return json.dumps(payload, ensure_ascii=False).replace("<", "\\u003c")


def layout(context, title, description, path, body, current, extra_head="") -> str:
    site_url = context["site_url"]
    canonical = site_url + (path if path.startswith("/") else "/" + path)
    nav = [
        ("/", "Home"),
        ("/this-weekend/", "This weekend"),
        ("/today/", "Today"),
        ("/sources/", "Sources"),
        ("/submit/", "Submit"),
        ("/about/", "About"),
    ]
    links = []
    for href, label in nav:
        current_attr = ' aria-current="page"' if href == path else ""
        links.append(f'<a href="{href}"{current_attr}>{label}</a>')
    count = context["status"].get("event_count", len(context["events"]))
    checked = human_utc(datetime.fromisoformat(context["status"]["built_at"]))
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{escape(title)}</title>
  <meta name="description" content="{escape(description)}">
  <link rel="canonical" href="{escape(canonical)}">
  <link rel="icon" href="/favicon.svg" type="image/svg+xml">
  <meta property="og:title" content="{escape(title)}">
  <meta property="og:description" content="{escape(description)}">
  <meta property="og:type" content="website">
  <meta property="og:url" content="{escape(canonical)}">
  <meta name="robots" content="index,follow">
  <link rel="stylesheet" href="/assets/site.css">
  {extra_head}
</head>
<body>
  <a class="skip" href="#content">Skip to content</a>
  <header class="mast">
    <div class="mast-inner">
      <a class="brand" href="/">
        <span class="mark">USA</span>
        <span><strong>Free Events USA</strong><span>Free events in the United States</span></span>
      </a>
      <nav class="nav" aria-label="Primary">{''.join(links)}</nav>
    </div>
  </header>
  <main id="content" class="wrap">
    {body}
  </main>
  <footer class="footer">
    <div class="wrap footer-grid">
      <div>
        <p class="kicker">Free Events USA</p>
        <p>{count} free listings in this build. Checked {escape(checked)}. United States only. Not affiliated with the cities, libraries, or parks that publish the source calendars.</p>
        <p><a href="/about/">About</a> · <a href="/sources/">Sources and methodology</a> · <a href="/privacy/">Privacy</a> · <a href="/terms/">Terms</a> · <a href="/corrections/">Corrections</a></p>
      </div>
      <form data-newsletter action="#newsletter" method="post">
        <p class="kicker">Newsletter · test mode</p>
        <p>No mailing list is connected. An address stays in this browser and is not sent anywhere.</p>
        <label>Email <input name="email" type="email" required autocomplete="email" placeholder="you@example.com"></label>
        <p><button class="button primary" type="submit">Save in this browser</button></p>
        <p data-saved hidden>Saved on this browser only. Nothing was subscribed.</p>
      </form>
      <aside class="ad-slot" data-ad-slot="footer" aria-label="Advertisement">
        <p class="ad-label">Ad slot</p>
        <p>Empty. No advertisement is served.</p>
      </aside>
    </div>
  </footer>
  <script src="/assets/site.js"></script>
</body>
</html>
"""


def page_home(context) -> str:
    events = context["events"]
    editorial = context["editorial"]
    weekend = context["weekend"]
    states = sorted({event.state for event in events})
    state_options = "".join(f'<option value="{state.lower()}">{escape(state_name(state))}</option>' for state in states)
    pills = ['<button type="button" data-category="" aria-pressed="true">All</button>']
    for slug, label in CATEGORIES:
        pills.append(f'<button type="button" data-category="{slug}" aria-pressed="false">{escape(label)}</button>')
    city_counts: dict[tuple[str, str], int] = {}
    for event in events:
        city_counts[(event.state, event.city)] = city_counts.get((event.state, event.city), 0) + 1
    top = sorted(city_counts.items(), key=lambda item: (-item[1], item[0][1]))[:12]
    place_links = "".join(
        f'<a href="/{city_path(state, city)}">{escape(city)}, {escape(state)} <span class="muted">({count})</span></a>'
        for (state, city), count in top
    )
    weekend_label = " and ".join(f"{day.strftime('%B')} {day.day}" for day in weekend)
    shown = events[:24]
    body = f"""
<section class="hero">
  <p class="kicker">Public calendars · no ticket price</p>
  <h1>Free things to do, from the public record.</h1>
  <p class="lede">Library programs, park activities, and other events in the United States that a public source lets us verify cost nothing. Every listing links to the official page and shows when it was checked.</p>
  <p class="usa-note">United States only. {len(events)} listings in this build. Today is {editorial.strftime('%B')} {editorial.day}. This weekend is {escape(weekend_label)}.</p>
</section>
<form id="filters" class="filters" action="/" method="get" role="search">
  <label>Search title, city, or venue <input id="q" name="q" type="search" placeholder="Storytime, Brooklyn, jazz"></label>
  <label>When
    <select id="when" name="when">
      <option value="">Any upcoming date</option>
      <option value="today">Today</option>
      <option value="weekend">This weekend</option>
      <option value="week">Next 7 days</option>
    </select>
  </label>
  <label>State
    <select id="state" name="state"><option value="">All states</option>{state_options}</select>
  </label>
  <fieldset class="pills">
    <legend>Category</legend>
    {''.join(pills)}
  </fieldset>
  <p><button class="button primary" type="submit">Update the list</button></p>
</form>
<p class="muted" data-filter-note>Showing the next {len(shown)} events. Filters run in your browser. City pages are plain HTML.</p>
<div class="layout">
  <div data-home-results data-listing>
    <div class="results">{''.join(card(event) for event in shown) if shown else ''}</div>
    <p class="empty" data-empty {"hidden" if shown else ""}>No upcoming free events are in this build. The refresh did not invent any.</p>
  </div>
  <aside class="stack">
    <section class="featured" data-featured-slot="home">
      <p class="kicker">Featured event slot</p>
      <h2>Unsold</h2>
      <p>This is a placeholder. Listings are not paid placements, and there is nothing to buy.</p>
    </section>
    <section class="panel">
      <h2>Places</h2>
      <div class="places">{place_links or '<p>No cities yet.</p>'}</div>
      <p><a href="/this-weekend/">This weekend across the country</a></p>
    </section>
    <aside class="ad-slot" data-ad-slot="home-rail" aria-label="Advertisement">
      <p class="ad-label">Ad slot</p>
      <p>Empty. No advertisement is served.</p>
    </aside>
  </aside>
</div>
"""
    schema = json.dumps(
        {
            "@context": "https://schema.org",
            "@type": "WebSite",
            "name": "Free Events USA",
            "url": context["site_url"] + "/",
            "description": "Free events in the United States from public sources.",
            "potentialAction": {
                "@type": "SearchAction",
                "target": context["site_url"] + "/?q={search_term_string}",
                "query-input": "required name=search_term_string",
            },
        }
    ).replace("<", "\\u003c")
    extra = f'<script type="application/ld+json">{schema}</script>'
    return layout(
        context,
        "Free Events USA — free local events across the United States",
        "Search free library programs, park events, and other no-cost activities in the United States. Every listing names its public source.",
        "/",
        body,
        "Home",
        extra,
    )


def page_listing(context, title, description, events, path, current, extra="", total=None) -> str:
    canonical = context["site_url"] + path
    schema = item_list_schema(events, canonical, title)
    body = f"<h1>{escape(title)}</h1>" + listing_body(events, description, extra, total)
    return layout(context, title, description, path, body, current, f'<script type="application/ld+json">{schema}</script>')


def page_state(context, state, events) -> str:
    cities: dict[str, int] = {}
    for event in events:
        cities[event.city] = cities.get(event.city, 0) + 1
    links = "".join(
        f'<a href="/{city_path(state, city)}">{escape(city)} ({count})</a>'
        for city, count in sorted(cities.items(), key=lambda item: (-item[1], item[0]))
    )
    name = state_name(state)
    weekend_href = "/" + state_path(state) + "this-weekend/"
    body = f"""
<p class="crumb"><a href="/">Home</a> · {escape(name)}</p>
<h1>Free events in {escape(name)}</h1>
<p class="lede">Upcoming free events in {escape(name)} from public sources. Open a city for the full list, including a this-weekend page.</p>
<p><a href="{weekend_href}">Free events in {escape(name)} this weekend</a> · <a href="/{state_path(state)}today/">Today</a></p>
<div class="places">{links}</div>
""" + listing_body(events[:PAGE_SIZE], f"{len(events)} upcoming free events in {name}.", total=len(events))
    return layout(context, f"Free events in {name}", f"Free events in {name} from libraries, parks, and other public US sources.", "/" + state_path(state), body, name)


def page_event(context, event: Event) -> str:
    canonical = context["site_url"] + "/" + event_path(event)
    place_name = state_name(event.state)
    paragraphs = []
    chunks = [part.strip() for part in event.description.split("\n\n") if part.strip()] or [
        "The source did not include a description. Use the official page for the details."
    ]
    for chunk in chunks[:14]:
        paragraphs.append(f"<p>{escape(chunk)}</p>")
    checked = human_utc(event.source_updated_at or event.updated_at)
    checked_note = "Source record time" if event.source_updated_at else "Last checked"
    mode = "https://schema.org/OnlineEventAttendanceMode" if event.online else "https://schema.org/OfflineEventAttendanceMode"
    location: dict
    if event.online:
        location = {"@type": "VirtualLocation", "url": event.source_url, "name": event.venue}
    else:
        location = {
            "@type": "Place",
            "name": event.venue,
            "address": {
                "@type": "PostalAddress",
                "streetAddress": event.address,
                "addressLocality": event.city,
                "addressRegion": event.state,
                "postalCode": event.postal_code,
                "addressCountry": "US",
            },
        }
        if event.lat is not None and event.lon is not None:
            location["geo"] = {"@type": "GeoCoordinates", "latitude": event.lat, "longitude": event.lon}
    schema = {
        "@context": "https://schema.org",
        "@type": "Event",
        "name": event.title,
        "startDate": event.start.isoformat(),
        "eventStatus": "https://schema.org/EventScheduled",
        "eventAttendanceMode": mode,
        "location": location,
        "description": event.description[:800],
        "isAccessibleForFree": True,
        "url": canonical,
        "inLanguage": "en",
        "offers": {
            "@type": "Offer",
            "price": "0",
            "priceCurrency": "USD",
            "availability": "https://schema.org/InStock",
            "url": event.source_url,
        },
        "organizer": {"@type": "Organization", "name": event.source_name, "url": event.source_dataset},
    }
    if event.end:
        schema["endDate"] = event.end.isoformat()
    script = json.dumps(schema, ensure_ascii=False).replace("<", "\\u003c")
    online = " This one is online." if event.online else ""
    body = f"""
<p class="crumb"><a href="/">Home</a> · <a href="/{state_path(event.state)}">{escape(place_name)}</a> · <a href="/{city_path(event.state, event.city)}">{escape(event.city)}</a></p>
<p class="kicker">{escape(CATEGORY_LABELS.get(event.category, "Event"))} · Free · {escape(event.city)}, {escape(event.state)}</p>
<h1>{escape(event.title)}</h1>
<p class="lede">{escape(when_label(event))}. {escape(event.venue)}.{online}</p>
<div class="layout">
  <article class="prose">
    {''.join(paragraphs)}
    <h2>Why this is listed as free</h2>
    <p>{escape(event.free_basis)}</p>
    <p><a href="{escape(event.source_url)}">Official source</a></p>
  </article>
  <aside class="stack">
    <section class="panel">
      <h2>Source</h2>
      <p>{escape(event.source_name)}</p>
      <p>{checked_note}: {escape(checked)}</p>
      <p>Checked for this build: {escape(human_utc(event.updated_at))}</p>
      <p><a href="{escape(event.source_dataset)}">Dataset or calendar</a></p>
      <p><a href="/{city_path(event.state, event.city)}this-weekend/">More free events in {escape(event.city)} this weekend</a></p>
    </section>
    <p class="muted">Confirm the time on the official page before you go. A cancelled event should disappear on the next daily refresh.</p>
  </aside>
</div>
"""
    description = f"Free event in {event.city}, {event.state}: {event.title}. Source: {event.source_name}."
    return layout(context, f"{event.title} — free event in {event.city}, {event.state}", description, "/" + event_path(event), body, event.title, f'<script type="application/ld+json">{script}</script>')


def page_submit(context) -> str:
    options = "".join(f'<option value="{code}">{escape(name)}</option>' for code, name in US_STATES.items())
    categories = "".join(f'<option value="{slug}">{escape(label)}</option>' for slug, label in CATEGORIES)
    body = f"""
<div class="prose">
  <h1>Submit a free event</h1>
  <p class="banner">Test mode. This form stores a submission in your browser for moderation. It does not send it anywhere, and nothing is published automatically.</p>
  <p>Use it only for an event in the United States that is free to attend and has a public official page. Paid tickets, fundraisers with an entry fee, and events outside the US are out of scope.</p>
</div>
<form id="submit-form" class="form-card stack" action="#submit-form" method="post">
  <label class="field">Event title <input name="title" required maxlength="160"></label>
  <label class="field">City <input name="city" required maxlength="80"></label>
  <label class="field">State <select name="state" required><option value="">Select</option>{options}</select></label>
  <label class="field">Starts <input name="start" type="datetime-local" required></label>
  <label class="field">Ends <input name="end" type="datetime-local"></label>
  <label class="field">Category <select name="category" required><option value="">Select</option>{categories}</select></label>
  <label class="field">Official page <input name="url" type="url" required placeholder="https://"></label>
  <label class="field">Why it is free <textarea name="why_free" required placeholder="Quote the sentence on the official page that says admission is free."></textarea></label>
  <label class="field">Your email <input name="email" type="email" required autocomplete="email"></label>
  <label class="check"><input type="checkbox" name="confirm" value="yes" required> I confirm this event is in the United States and free to attend.</label>
  <p><button class="button primary" type="submit">Store for moderation</button></p>
  <p data-saved hidden>Stored in this browser with status “pending”. It will not appear on the public calendar.</p>
</form>
<section class="panel">
  <h2>Waiting in this browser</h2>
  <div id="moderation-queue" class="queue"></div>
</section>
<noscript><p>JavaScript is required to store a test submission. With it off, the form does not send your details anywhere.</p></noscript>
"""
    return layout(context, "Submit a free event", "Test-mode form for a free US event. Submissions stay in your browser and are not published.", "/submit/", body, "Submit")


def page_about(context) -> str:
    body = """
<article class="prose">
  <h1>About Free Events USA</h1>
  <p>Free Events USA is a static directory of free things to do in the United States. It reads public calendars, keeps the events those sources let us treat as free, and links back to the official page.</p>
  <p>The site is family-friendly. Descriptions are the source’s own words. This project does not add commentary, and it does not list events outside the United States.</p>
  <p>It is not affiliated with any library, park system, city, the Library of Congress, the National Park Service, or Ticketmaster. Those names appear because their public feeds are the sources.</p>
  <p>A daily refresh drops events after they end. If a feed is stale or a key is missing, that source contributes nothing. The site does not fill the gap with example events.</p>
  <p>Featured slots and the newsletter are placeholders in test mode. No ads are sold, and there are no affiliate signups.</p>
  <p>The first public launch waits for the owner’s approval. A suggested host is in the deploy notes that ship with this project.</p>
</article>
"""
    return layout(context, "About Free Events USA", "What Free Events USA lists, which country it covers, and what it refuses to invent.", "/about/", body, "About")


def page_sources(context) -> str:
    by_id = {row["id"]: row for row in context["status"].get("sources", [])}
    kept = context["status"].get("by_source", {})
    rows = []
    for source in source_catalog():
        run = by_id.get(source["id"], {})
        rows.append(
            "<tr>"
            f"<td>{escape(source['name'])}</td>"
            f"<td>{escape(run.get('status', 'not run'))}</td>"
            f"<td>{kept.get(source['id'], 0)}</td>"
            f"<td>{escape(source['kind'])}. {escape(source['terms'])} {escape(source['free'])} {escape(source['place'])} {escape(run.get('detail', ''))}</td>"
            "</tr>"
        )
    skipped = "".join(f"<li><strong>{escape(item['name'])}.</strong> {escape(item['reason'])}</li>" for item in SKIPPED_SOURCES)
    rejected = context["status"].get("rejected") or {}
    rejected_bits = ", ".join(f"{escape(key)} {value}" for key, value in sorted(rejected.items())) or "none"
    body = f"""
<article class="prose">
  <h1>Sources and methodology</h1>
  <p>Only public or openly licensed feeds are read. A listing has to be in the United States, still upcoming, and verifiably free. Sample layouts are not published. Each event page names the source and the time it was checked.</p>
  <p>Today and this weekend use the Eastern calendar date so the national pages agree. The clock time on a card is the local time from the source.</p>
  <p>Records rejected on this build: {rejected_bits}.</p>
  <table>
    <thead><tr><th>Source</th><th>Status</th><th>Published</th><th>How it is used</th></tr></thead>
    <tbody>{''.join(rows)}</tbody>
  </table>
  <h2>Reviewed and not used</h2>
  <ul>{skipped}</ul>
  <h2>What “free” means here</h2>
  <p>Free means a visitor can attend without paying admission. A library craft hour is in. A concert with a $0 price range can be in once that API is enabled. A park permit, a street closure, or a festival that does not say admission is free stays out. Food for sale at an otherwise free event is not treated as an admission fee unless the source names one.</p>
  <h2>United States only</h2>
  <p>APIs that support a country filter are queried for the US. After that, every record must carry a US state or territory. Venue text that names another country is dropped. Coordinates that cannot sit in the claimed state are dropped. Canadian and other non-US open-data portals are not requested.</p>
</article>
"""
    return layout(context, "Sources and methodology", "Which public US sources Free Events USA uses, which it skips, and how a free event is verified.", "/sources/", body, "Sources")


def page_privacy(context) -> str:
    body = """
<article class="prose">
  <h1>Privacy</h1>
  <p>Free Events USA does not have accounts. The public pages are static files.</p>
  <p>The submit form, the correction form, and the newsletter box are in test mode. They save what you type in this browser’s local storage. They do not transmit it to a server, and there is no mailing list.</p>
  <p>The site does not run advertising or a third-party analytics tracker. If the files are later hosted on Cloudflare Pages, that host may keep ordinary request logs under its own policy.</p>
  <p>Event details come from public calendars. Do not put a private phone number or a child’s name into a submission. The forms ask for an email from the adult who is writing in. The site is not directed at collecting information from children.</p>
  <p>Following an official source link leaves this site. That organization has its own privacy policy.</p>
</article>
"""
    return layout(context, "Privacy", "Free Events USA stores test-mode forms in your browser and does not run ads or analytics.", "/privacy/", body, "Privacy")


def page_terms(context) -> str:
    body = """
<article class="prose">
  <h1>Terms</h1>
  <p>Free Events USA is an informational directory. It is not a ticket seller and not an official calendar of any city, library, park, or federal agency.</p>
  <p>Listings can change or be cancelled after we read them. Check the official page before you go. The site is provided as-is, without a promise that a listing is complete or still accurate.</p>
  <p>Only events in the United States that we can verify are free are meant to appear. If a paid or non-US event shows up, use the corrections page. Removal is not automatic.</p>
  <p>Featured slots are unsold placeholders. The newsletter does not enroll you in a list. No affiliate program is part of this site.</p>
  <p>Do not use the submit form for spam, for events outside the United States, or for events that charge admission.</p>
  <p>Source names and event text remain the property of their publishers. We link to them and name them.</p>
</article>
"""
    return layout(context, "Terms", "Terms for using Free Events USA, an unofficial directory of free events in the United States.", "/terms/", body, "Terms")


def page_corrections(context) -> str:
    body = """
<article class="prose">
  <h1>Corrections and takedown</h1>
  <p>If a listing is wrong, paid, cancelled, not in the United States, or should not be shown, send the page address and the reason. A valid request is applied on a later refresh. Nothing is removed the moment the form is filled in.</p>
  <p class="banner">Test mode. This form keeps your note in this browser only. It does not email the site owner. Until launch, it is a record you can review on this device, not a delivered request.</p>
</article>
<form id="correction-form" class="form-card stack" action="#correction-form" method="post">
  <label class="field">Page on this site <input name="page" type="url" required placeholder="https://example.com/event/..."></label>
  <label class="field">Official source, if you have it <input name="source" type="url"></label>
  <label class="field">What should change <textarea name="reason" required placeholder="Wrong time, paid admission, cancelled, or not a US event."></textarea></label>
  <label class="field">Your email <input name="email" type="email" required></label>
  <p><button class="button primary" type="submit">Store the request</button></p>
  <p data-saved hidden>Stored in this browser as pending. It was not sent.</p>
</form>
<section class="panel">
  <h2>Stored on this browser</h2>
  <div id="correction-queue" class="queue"></div>
</section>
"""
    return layout(context, "Corrections and takedown", "How to ask Free Events USA to fix or remove a listing. The form is in test mode and stays in your browser.", "/corrections/", body, "Corrections")


def robots_txt(site_url: str) -> str:
    return f"User-agent: *\nAllow: /\n\nSitemap: {site_url}/sitemap.xml\n"


def sitemap(site_url: str, pages: list[tuple[str, str]]) -> str:
    urls = []
    for path, _html in pages:
        loc = site_url + (path if path.startswith("/") else "/" + path)
        urls.append(f"  <url><loc>{escape(loc)}</loc></url>")
    return "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<urlset xmlns=\"http://www.sitemaps.org/schemas/sitemap/0.9\">\n" + "\n".join(urls) + "\n</urlset>\n"


def add_file(out_dir: Path, name: str, text: str) -> None:
    (out_dir / name).write_text(text, encoding="utf-8")


FAVICON = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
  <rect width="64" height="64" rx="14" fill="#10281e"/>
  <circle cx="32" cy="32" r="18" fill="none" stroke="#e7c27a" stroke-width="3"/>
  <text x="32" y="37" text-anchor="middle" font-family="Georgia" font-size="12" fill="#f4efe4">USA</text>
</svg>
"""

HEADERS = """/*
  X-Content-Type-Options: nosniff
  Referrer-Policy: strict-origin-when-cross-origin
  X-Frame-Options: SAMEORIGIN
  Permissions-Policy: camera=(), microphone=(), geolocation=()

/events.json
  Cache-Control: public, max-age=300

/assets/*
  Cache-Control: public, max-age=86400
"""
