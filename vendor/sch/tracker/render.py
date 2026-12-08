"""Render the static Scholarship Deadline Tracker site."""

from __future__ import annotations

import calendar
import html
import json
import shutil
from datetime import date, timedelta
from pathlib import Path

from tracker.deadlines import (
    in_window,
    month_end,
    next_days_bounds,
    parse_iso,
    slugify,
    sort_by_closest,
    this_month_bounds,
    this_week_bounds,
)

ROOT = Path(__file__).resolve().parents[1]
SITE_NAME = "Scholarship Deadline Tracker"

STATES = [
    ("AL", "Alabama"), ("AK", "Alaska"), ("AZ", "Arizona"), ("AR", "Arkansas"),
    ("CA", "California"), ("CO", "Colorado"), ("CT", "Connecticut"), ("DE", "Delaware"),
    ("DC", "District of Columbia"), ("FL", "Florida"), ("GA", "Georgia"), ("HI", "Hawaii"),
    ("ID", "Idaho"), ("IL", "Illinois"), ("IN", "Indiana"), ("IA", "Iowa"),
    ("KS", "Kansas"), ("KY", "Kentucky"), ("LA", "Louisiana"), ("ME", "Maine"),
    ("MD", "Maryland"), ("MA", "Massachusetts"), ("MI", "Michigan"), ("MN", "Minnesota"),
    ("MS", "Mississippi"), ("MO", "Missouri"), ("MT", "Montana"), ("NE", "Nebraska"),
    ("NV", "Nevada"), ("NH", "New Hampshire"), ("NJ", "New Jersey"), ("NM", "New Mexico"),
    ("NY", "New York"), ("NC", "North Carolina"), ("ND", "North Dakota"), ("OH", "Ohio"),
    ("OK", "Oklahoma"), ("OR", "Oregon"), ("PA", "Pennsylvania"), ("RI", "Rhode Island"),
    ("SC", "South Carolina"), ("SD", "South Dakota"), ("TN", "Tennessee"), ("TX", "Texas"),
    ("UT", "Utah"), ("VT", "Vermont"), ("VA", "Virginia"), ("WA", "Washington"),
    ("WV", "West Virginia"), ("WI", "Wisconsin"), ("WY", "Wyoming"),
]
STATE_NAME = dict(STATES)

GRADES = [
    ("high-school-junior", "High school juniors", "Scholarships for high school juniors"),
    ("high-school-senior", "High school seniors", "Scholarships for high school seniors"),
    ("undergrad", "Undergraduate students", "Undergraduate scholarships"),
    ("graduate", "Graduate students", "Graduate scholarships"),
]
GRADE_LABEL = {key: label for key, label, _title in GRADES}

MAJORS = {
    "stem": "STEM",
    "education": "Education",
    "military": "Military and ROTC",
    "public-service": "Public service",
    "study-abroad": "Study abroad for U.S. students",
    "foreign-language": "Foreign languages",
    "agriculture": "Agriculture",
    "health": "Health",
    "environment": "Environment",
    "nursing": "Nursing",
}

ELIGIBILITY = [
    ("need-based", "Need-based scholarships"),
    ("merit", "Merit scholarships"),
    ("no-essay", "No-essay scholarships"),
    ("no-gpa", "Scholarships without GPA requirements"),
    ("first-generation", "First-generation scholarships"),
    ("minority", "Scholarships for minority students"),
    ("veterans-military", "Scholarships for veterans and military families"),
    ("women-stem", "Women in STEM scholarships"),
]


def shorten(value: str, limit: int) -> str:
    text = " ".join(value.split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def esc(value) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def pretty_date(iso: str | None) -> str:
    if not iso:
        return "No single date"
    current = parse_iso(iso)
    return current.strftime("%B %-d, %Y") if current else iso


def money(record: dict) -> str:
    return record.get("amount_display") or "Amount not stated on the source page"


def grade_text(record: dict) -> str:
    labels = [GRADE_LABEL.get(item, item) for item in record.get("grade_levels") or []]
    return ", ".join(labels) if labels else "See eligibility"


def field_text(record: dict) -> str:
    labels = [MAJORS.get(item, item.replace("-", " ")) for item in record.get("fields") or [] if item != "any"]
    return ", ".join(labels) if labels else "Any major"


def tag_text(record: dict) -> str:
    names = dict(ELIGIBILITY)
    labels = [names.get(tag, tag) for tag in record.get("eligibility_tags") or []]
    return ", ".join(labels)


def countdown_text(record: dict) -> str:
    kind = record.get("countdown_kind")
    days = record.get("days_left")
    if kind == "rolling":
        return "Rolling"
    if kind == "school":
        return "School sets it"
    if kind == "none" or days is None:
        return "No single date"
    prefix = "Priority in " if kind == "priority" else ""
    if days == 0:
        return "Priority today" if kind == "priority" else "Due today"
    if days == 1:
        return prefix + "1 day"
    return f"{prefix}{days} days"


def active(records):
    return [record for record in records if record.get("status") == "active"]


def expired(records):
    return [record for record in records if record.get("status") == "expired"]


def for_state(records, code, specific=False):
    chosen = []
    for record in records:
        states = record.get("states") or []
        if specific:
            if code in states and "ALL" not in states:
                chosen.append(record)
        elif "ALL" in states or code in states:
            chosen.append(record)
    return sort_by_closest(chosen)


def card(record: dict) -> str:
    states = ",".join(record.get("states") or [])
    grades = ",".join(record.get("grade_levels") or [])
    fields = ",".join(record.get("fields") or [])
    tags = ",".join(record.get("eligibility_tags") or [])
    amount = "" if record.get("amount_max") is None else str(record.get("amount_max"))
    blob = " ".join(
        [
            record.get("name") or "",
            record.get("provider") or "",
            record.get("eligibility_summary") or "",
            record.get("amount_display") or "",
            field_text(record),
            grade_text(record),
        ]
    )
    chips = []
    if record.get("state"):
        chips.append(STATE_NAME.get(record["state"], record["state"]))
    else:
        chips.append("Nationwide")
    chips.append(record.get("deadline_label") or "Deadline")
    if record.get("essay_required") is False:
        chips.append("No essay on the verified application")
    chip_html = "".join(f'<span class="chip">{esc(chip)}</span>' for chip in chips)
    return f"""
<article class="award" data-name="{esc(record['name'])}" data-text="{esc(blob)}" data-states="{esc(states)}" data-grades="{esc(grades)}" data-fields="{esc(fields)}" data-tags="{esc(tags)}" data-amount="{esc(amount)}" data-deadline="{esc(record.get('next_deadline') or '')}" data-kind="{esc(record.get('countdown_kind'))}">
  <p class="when"><span class="num" data-countdown="{esc(record.get('next_deadline') or '')}" data-kind="{esc(record.get('countdown_kind'))}">{esc(countdown_text(record))}</span><span class="quiet">{esc(pretty_date(record.get('next_deadline')) if record.get('next_deadline') else record.get('deadline_label'))}</span></p>
  <div>
    <h3><a href="/scholarships/{esc(record['id'])}/">{esc(record['name'])}</a></h3>
    <p class="amount">{esc(money(record))}</p>
    <p class="meta">{esc(record.get('provider'))} · {esc(grade_text(record))} · {esc(field_text(record))}</p>
    <p class="elig">{esc(shorten(record.get('eligibility_summary') or '', 240))}</p>
    <div class="chips">{chip_html}<span class="chip">Fee: none</span></div>
  </div>
</article>"""


def cards(records) -> str:
    if not records:
        return '<p class="empty">No verified award matches this list.</p>'
    return '<div class="award-list" id="award-list">' + "".join(card(record) for record in records) + "</div>"


def layout(title, description, body, path, origin, as_of, current) -> str:
    nav = [
        ("/", "Home"),
        ("/tracker/", "Deadline tracker"),
        ("/deadlines/this-week/", "This week"),
        ("/deadlines/this-month/", "This month"),
        ("/states/", "States"),
        ("/guides/", "Guides"),
        ("/sources/", "Sources"),
    ]
    links = []
    for href, label in nav:
        current_attr = ' aria-current="page"' if href == current else ""
        links.append(f'<a href="{href}"{current_attr}>{esc(label)}</a>')
    nav_html = "".join(links)
    canonical = f"{origin.rstrip('/')}{path}" if origin else path
    return f"""<!DOCTYPE html>
<html lang="en-US">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<meta name="description" content="{esc(description)}">
<link rel="canonical" href="{esc(canonical)}">
<link rel="icon" href="/assets/favicon.svg" type="image/svg+xml">
<link rel="stylesheet" href="/assets/site.css">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,560;9..144,680&family=Source+Sans+3:wght@400;600;700&display=swap" rel="stylesheet">
</head>
<body>
<a class="skip" href="#content">Skip to content</a>
<div class="fee-banner"><div class="wrap"><p>Legitimate scholarships never charge application fees. If someone asks you to pay to apply, walk away.</p></div></div>
<header class="site-header">
  <div class="wrap header-row">
    <a class="brand" href="/"><span class="brand-mark" aria-hidden="true">30</span><span><strong>{SITE_NAME}</strong><span>United States · verified public sources</span></span></a>
  </div>
  <div class="wrap">
    <details class="menu">
      <summary>Menu</summary>
      <nav class="nav">{nav_html}</nav>
    </details>
  </div>
</header>
<main id="content" class="wrap section">
{body}
</main>
<footer class="site-footer">
  <div class="wrap cols">
    <div>
      <strong>{SITE_NAME}</strong>
      <p>A free U.S. directory of college scholarships and grants. Figures come from the official page cited on each record and were last checked on the date shown. This is not a government agency, a school, or a scholarship provider.</p>
    </div>
    <div>
      <a href="/about/">About</a><br>
      <a href="/sources/">Sources and methodology</a><br>
      <a href="/submit/">Submit a scholarship</a><br>
      <a href="/alerts/">Deadline alerts</a>
    </div>
    <div>
      <a href="/privacy/">Privacy</a><br>
      <a href="/terms/">Terms</a><br>
      <a href="/guides/avoiding-scholarship-scams/">Scholarship scams</a><br>
      <p>Built {esc(as_of.isoformat())}. Not launched.</p>
    </div>
  </div>
</footer>
<script src="/assets/site.js"></script>
</body>
</html>"""


def write_page(out: Path, rel: str, html_text: str):
    path = out / rel.lstrip("/")
    if rel.endswith("/") or rel == "":
        path = out / rel.strip("/") / "index.html" if rel not in ("", "/") else out / "index.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html_text)


def affiliate_slot() -> str:
    return """<aside class="slot" aria-label="Educational affiliate slot, test mode">
  <p class="slot-kicker">Educational affiliate · test mode</p>
  <p>No advertiser is connected. This box has no outbound link, no tracking, and no signup.</p>
</aside>"""


def sponsored_block() -> str:
    return """<section class="sponsored" id="sponsored">
  <p class="slot-kicker">Sponsored placement · test mode</p>
  <h2>No sponsored scholarship is listed</h2>
  <p>Paid placement is not for sale. Ranking is never paid. The list on this page is sorted by deadline, amount, or name. Nothing in this box changes that order.</p>
</section>"""


def filter_form(records) -> str:
    state_options = ['<option value="">Any state</option>'] + [
        f'<option value="{code}">{esc(name)}</option>' for code, name in STATES
    ]
    grade_options = ['<option value="">Any grade</option>'] + [
        f'<option value="{key}">{esc(label)}</option>' for key, label, _title in GRADES
    ]
    fields = sorted({field for record in records for field in record.get("fields") or [] if field != "any"})
    field_options = ['<option value="">Any field</option>'] + [
        f'<option value="{esc(field)}">{esc(MAJORS.get(field, field))}</option>' for field in fields
    ]
    tag_options = ['<option value="">Any eligibility</option>'] + [
        f'<option value="{key}">{esc(label)}</option>' for key, label in ELIGIBILITY
    ]
    return f"""
<form id="filters" action="/" method="get">
  <div class="filters">
    <label>Search<input name="q" type="search" placeholder="Pell, nursing, Florida"></label>
    <label>State<select name="state">{''.join(state_options)}</select></label>
    <label>Grade level<select name="grade">{''.join(grade_options)}</select></label>
    <label>Field of study<select name="field">{''.join(field_options)}</select></label>
    <label>Eligibility<select name="tag">{''.join(tag_options)}</select></label>
    <label>Award amount<select name="amount">
      <option value="">Any stated amount</option>
      <option value="under-5000">Stated maximum under $5,000</option>
      <option value="mid">Stated maximum $5,000–$10,000</option>
      <option value="over-10000">Stated maximum over $10,000</option>
      <option value="varies">No single dollar maximum</option>
    </select></label>
    <label>Deadline<select name="when">
      <option value="">Any open record</option>
      <option value="week">Due this week</option>
      <option value="month">Due this month</option>
      <option value="30">Due in 30 days</option>
      <option value="dated">Has a calendar date</option>
      <option value="rolling">Rolling</option>
    </select></label>
    <label>Sort<select name="sort">
      <option value="closest">Closest deadline</option>
      <option value="amount">Highest stated maximum</option>
      <option value="name">Name</option>
    </select></label>
  </div>
</form>"""


def data_script(records) -> str:
    payload = []
    for record in records:
        payload.append(
            {
                "id": record["id"],
                "name": record["name"],
                "deadline": record.get("next_deadline"),
                "kind": record.get("countdown_kind"),
            }
        )
    return '<script type="application/json" id="award-data">' + json.dumps(payload) + "</script>"


def nearest(records):
    dated = [record for record in sort_by_closest(active(records)) if record.get("next_deadline")]
    return dated[0] if dated else None


def hero(records, as_of) -> str:
    item = nearest(records)
    if not item:
        box = "<div class='countdown'><p>No upcoming calendar deadline is in the verified set.</p></div>"
    else:
        box = f"""<div class="countdown">
        <p class="kicker">Next dated deadline</p>
        <span class="num" data-countdown="{esc(item.get('next_deadline'))}" data-kind="{esc(item.get('countdown_kind'))}">{esc(countdown_text(item))}</span>
        <p><a href="/scholarships/{esc(item['id'])}/">{esc(item['name'])}</a><br>{esc(pretty_date(item.get('next_deadline')))} · {esc(item.get('deadline_label'))}</p>
      </div>"""
    return f"""
<p class="kicker">United States only</p>
<div class="hero">
  <div>
    <h1>See the next U.S. scholarship deadline before it passes.</h1>
    <p class="lede">Every record names the award amount, the deadline the official page actually states, who can apply, the provider link, the source, and the day we checked it. Nothing on this site was copied from a scholarship search engine, and nothing was invented to fill a gap.</p>
    <p>Window calculated for {esc(as_of.strftime('%B %-d, %Y'))}. The countdown in your browser uses today's date. Passed fixed deadlines leave the open list.</p>
  </div>
  {box}
</div>"""


def home_page(records, origin, as_of) -> str:
    opened = sort_by_closest(active(records))
    description = "Search verified U.S. college scholarships and grants by deadline, state, grade level, major, and eligibility. No application fees. No invented awards."
    schema = {
        "@context": "https://schema.org",
        "@type": "WebSite",
        "name": SITE_NAME,
        "description": description,
        "inLanguage": "en-US",
        "potentialAction": {
            "@type": "SearchAction",
            "target": f"{origin}/?q={{search_term_string}}" if origin else "/?q={search_term_string}",
            "query-input": "required name=search_term_string",
        },
    }
    body = f"""
{hero(records, as_of)}
{affiliate_slot()}
{filter_form(records)}
<div class="results-head"><h2>Open awards</h2><p id="result-count">{len(opened)} awards</p></div>
{cards(opened)}
{sponsored_block()}
<p class="meta">Need a state list? Start with <a href="/states/florida/">scholarships for Florida students</a>, <a href="/eligibility/no-essay/">no-essay scholarships</a>, or <a href="/eligibility/no-gpa/">scholarships without GPA requirements</a>.</p>
<script type="application/ld+json">{json.dumps(schema)}</script>
{data_script(opened)}
"""
    return layout(f"{SITE_NAME} — U.S. college scholarships", description, body, "/", origin, as_of, "/")


def month_calendar(records, year, month) -> str:
    weeks = calendar.Calendar(firstweekday=6).monthdayscalendar(year, month)
    by_day = {}
    for record in records:
        iso = record.get("next_deadline")
        if not iso:
            continue
        current = parse_iso(iso)
        if current and current.year == year and current.month == month:
            by_day.setdefault(current.day, []).append(record)
    cells = []
    for name in ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"):
        cells.append(f'<div class="dow">{name}</div>')
    for week in weeks:
        for day in week:
            if day == 0:
                cells.append('<div class="day"></div>')
                continue
            hits = by_day.get(day, [])
            iso = date(year, month, day).isoformat()
            if hits:
                label = f"{len(hits)} deadline" if len(hits) == 1 else f"{len(hits)} deadlines"
                cells.append(
                    f'<div class="day has"><button type="button" data-day="{iso}">{day}<span class="pip">{esc(label)}</span></button></div>'
                )
            else:
                cells.append(f'<div class="day">{day}</div>')
    title = date(year, month, 1).strftime("%B %Y")
    return f'<div class="panel"><h3>{title}</h3><div class="calendar">{"".join(cells)}</div></div>'


def tracker_page(records, origin, as_of) -> str:
    opened = sort_by_closest(active(records))
    first = month_calendar(opened, as_of.year, as_of.month)
    nxt = date(as_of.year + (as_of.month == 12), 1 if as_of.month == 12 else as_of.month + 1, 1)
    second = month_calendar(opened, nxt.year, nxt.month)
    body = f"""
<p class="crumbs"><a href="/">Home</a> / Deadline tracker</p>
<p class="kicker">Calendar and countdown</p>
<h1>U.S. scholarship deadline tracker</h1>
<p class="lede">Sorted by the closest stated deadline. Rolling grants and school-set dates stay on the list without a countdown. Click a marked day to show only that date. Sponsored placements, if any, are outside this sort.</p>
{hero(records, as_of)}
<div class="cal-grid">{first}{second}</div>
{filter_form(records)}
<div class="results-head"><h2>Closest deadlines first</h2><p id="result-count">{len(opened)} awards</p></div>
{cards(opened)}
{sponsored_block()}
{affiliate_slot()}
{data_script(opened)}
"""
    return layout("Deadline tracker | " + SITE_NAME, "Calendar and countdown of verified U.S. scholarship deadlines, sorted by the closest date.", body, "/tracker/", origin, as_of, "/tracker/")


def deadline_page(records, origin, as_of, kind) -> str:
    opened = active(records)
    if kind == "week":
        start, end = this_week_bounds(as_of)
        title = "Deadlines this week"
        path = "/deadlines/this-week/"
        current = path
        intro = f"Deadlines from {pretty_date(start.isoformat())} through {pretty_date(end.isoformat())}."
    else:
        start, end = this_month_bounds(as_of)
        title = "Deadlines this month"
        path = "/deadlines/this-month/"
        current = path
        intro = f"Deadlines from {pretty_date(start.isoformat())} through the end of the month, {pretty_date(end.isoformat())}."
    chosen = [record for record in opened if in_window(record, start, end)]
    upcoming = [
        record
        for record in opened
        if record.get("next_deadline") and not in_window(record, start, end) and in_window(record, *next_days_bounds(as_of, 45))
    ]
    extra = ""
    if not chosen:
        extra = f'<h2>Nothing dated in this window</h2><p>That is an empty result, not a missing scholarship. These verified dates fall in the next 45 days.</p>{cards(sort_by_closest(upcoming[:8]))}'
    body = f"""
<p class="crumbs"><a href="/">Home</a> / {esc(title)}</p>
<h1>{esc(title)}</h1>
<p class="lede">{esc(intro)} The daily refresh rebuilds this window. A countdown on the tracker also updates in the browser.</p>
{cards(sort_by_closest(chosen))}
{extra}
<p><a href="/tracker/">Open the full deadline tracker</a></p>
"""
    return layout(f"{title} | {SITE_NAME}", intro, body, path, origin, as_of, current)


def state_index(records, origin, as_of) -> str:
    items = []
    for code, name in STATES:
        count = len(for_state(active(records), code, specific=True))
        items.append(f'<li><a href="/states/{slugify(name)}/">Scholarships for {esc(name)} students</a> <span class="meta">({count} state program{"s" if count != 1 else ""} verified)</span></li>')
    body = f"""
<p class="crumbs"><a href="/">Home</a> / States</p>
<h1>Scholarships by state</h1>
<p class="lede">Each page lists state-agency programs verified for that state, then national programs open to students there. A state with zero state programs is an honest gap, not a suggestion that no aid exists.</p>
<ul>{''.join(items)}</ul>
"""
    return layout("Scholarships by state | " + SITE_NAME, "U.S. state scholarship and grant pages for all 50 states and the District of Columbia.", body, "/states/", origin, as_of, "/states/")


def state_page(records, origin, as_of, code, name) -> str:
    opened = active(records)
    specific = for_state(opened, code, specific=True)
    national = [record for record in for_state(opened, code) if "ALL" in (record.get("states") or [])]
    slug = slugify(name)
    title = f"Scholarships for {name} students"
    body = f"""
<p class="crumbs"><a href="/">Home</a> / <a href="/states/">States</a> / {esc(name)}</p>
<p class="kicker">United States · {esc(name)}</p>
<h1>{esc(title)}</h1>
<p class="lede">State programs below were read from the state agency's own page. National programs are open to students in {esc(name)} and in other states. Awards for other countries are not listed.</p>
<h2>Verified {esc(name)} programs</h2>
{cards(specific) if specific else f'<p class="empty">No {esc(name)} agency scholarship was verified on {esc(as_of.strftime("%B %-d, %Y"))}. Check the state higher-education agency before assuming none exists. See <a href="/sources/">sources and pending checks</a>.</p>'}
<h2>National programs open to students in {esc(name)}</h2>
{cards(national)}
{affiliate_slot()}
"""
    description = f"Verified scholarships and grants for {name} students, plus nationwide U.S. programs they can use. Amounts, deadlines, and official links."
    return layout(f"{title} | {SITE_NAME}", description, body, f"/states/{slug}/", origin, as_of, "/states/")


def listing_page(records, origin, as_of, title, intro, path, chosen, current="/") -> str:
    body = f"""
<p class="crumbs"><a href="/">Home</a> / {esc(title)}</p>
<h1>{esc(title)}</h1>
<p class="lede">{intro}</p>
{cards(sort_by_closest(chosen))}
"""
    return layout(f"{title} | {SITE_NAME}", intro, body, path, origin, as_of, current)


def no_gpa_page(records, origin, as_of) -> str:
    opened = active(records)
    confirmed = [record for record in opened if record.get("gpa_policy") == "none"]
    silent = [record for record in opened if record.get("gpa_policy") == "not_mentioned"]
    mentioned = [record for record in opened if record.get("gpa_policy") == "mentioned"]
    body = f"""
<p class="crumbs"><a href="/">Home</a> / Scholarships without GPA requirements</p>
<h1>Scholarships without GPA requirements</h1>
<p class="lede">A record is called “no GPA requirement” only when the official rules we opened say there is no GPA minimum. Silence is not the same thing. Schools can still enforce Satisfactory Academic Progress on federal aid.</p>
<h2>Official rules that say there is no GPA minimum</h2>
{cards(confirmed) if confirmed else '<p class="empty">None of the official pages verified on this build use those words. We did not fill this section with programs that merely omit a GPA.</p>'}
<h2>GPA was not mentioned in the rules we verified</h2>
<p>These programs do not state a GPA figure on the page we checked. Do not read that as a promise that no GPA rule exists on another page or at the college.</p>
{cards(sort_by_closest(silent))}
<h2>GPA is discussed, without a number we could quote</h2>
{cards(sort_by_closest(mentioned)) if mentioned else '<p class="empty">None in the current verified set.</p>'}
"""
    return layout(
        "Scholarships without GPA requirements | " + SITE_NAME,
        "U.S. scholarships grouped by whether the official rules state a GPA minimum. No GPA claim is inferred from silence.",
        body,
        "/eligibility/no-gpa/",
        origin,
        as_of,
        "/eligibility/no-gpa/",
    )


def detail_page(record, origin, as_of) -> str:
    requirements = "".join(f"<li>{esc(item)}</li>" for item in record.get("eligibility_requirements") or [])
    gpa_line = {
        "none": "The official rules we verified say there is no GPA minimum.",
        "minimum": f"A GPA figure of {record.get('gpa_minimum')} appears in the official rules. Read the summary for which students it applies to.",
        "mentioned": "The official text discusses GPA but does not give a single number we could quote.",
        "not_mentioned": "The official text we verified does not mention a GPA. That is not a claim that no GPA rule exists.",
    }.get(record.get("gpa_policy"), "")
    if record.get("essay_required") is True:
        essay_line = "The provider requires an essay or a written response."
    elif record.get("essay_required") is False:
        essay_line = "The verified application path does not include a scholarship essay."
    else:
        essay_line = "The pages we verified do not say whether an essay is required."
    link_note = ""
    if record.get("link_status") in {"dead", "robots-disallow"}:
        link_note = f'<p class="warning">Link check: {esc(record.get("link_status"))}. Confirm the address on the provider’s site. Last check {esc(record.get("link_checked") or "not recorded")}.</p>'
    elif record.get("link_status") == "live":
        link_note = f'<p class="ok">Official link responded on {esc(record.get("link_checked"))}.</p>'
    elif record.get("link_status") == "blocked":
        link_note = '<p class="warning">The checker was refused (often HTTP 403). The page may still open in a browser. Confirm it before you apply.</p>'
    quotes = ""
    if record.get("amount_quote") or record.get("deadline_quote"):
        quotes = f"""<h2>Language from the source</h2>
        <blockquote><p>{esc(record.get('amount_quote') or '')}</p><p>{esc(record.get('deadline_quote') or '')}</p></blockquote>"""
    amount_schema = {}
    if record.get("amount_min") is not None or record.get("amount_max") is not None:
        amount_schema = {
            "@type": "MonetaryAmount",
            "currency": "USD",
        }
        if record.get("amount_min") is not None:
            amount_schema["minValue"] = record["amount_min"]
        if record.get("amount_max") is not None:
            amount_schema["maxValue"] = record["amount_max"]
    schema = {
        "@context": "https://schema.org",
        "@type": "MonetaryGrant",
        "name": record["name"],
        "description": record["eligibility_summary"],
        "url": record["official_url"],
        "funder": {"@type": "Organization", "name": record["provider"]},
        "areaServed": "US",
    }
    if amount_schema:
        schema["amount"] = amount_schema
    extra_dates = record.get("also_dates") or []
    extra = ""
    if extra_dates:
        extra = "<p>Other stated dates: " + ", ".join(esc(pretty_date(item)) for item in extra_dates) + ".</p>"
    status = record.get("status")
    banner = ""
    if status == "expired":
        banner = f'<p class="warning">This deadline has passed ({esc(record.get("expired_on") or "")}). It is not an open award. The provider has not posted a later date that we verified.</p>'
    body = f"""
<p class="crumbs"><a href="/">Home</a> / <a href="/tracker/">Tracker</a> / {esc(record['name'])}</p>
{banner}
<p class="kicker">{esc(record.get('source_kind', '').replace('-', ' '))}</p>
<h1>{esc(record['name'])}</h1>
<p class="meta">{esc(record.get('provider'))}</p>
{link_note}
<div class="fact-grid">
  <div class="fact"><span>Award amount</span><strong>{esc(money(record))}</strong></div>
  <div class="fact"><span>Deadline</span><strong data-countdown="{esc(record.get('next_deadline') or '')}" data-kind="{esc(record.get('countdown_kind'))}">{esc(countdown_text(record))}</strong><br>{esc(pretty_date(record.get('next_deadline')) if record.get('next_deadline') else record.get('deadline_label'))}<br>{esc(record.get('deadline_label'))}</div>
  <div class="fact"><span>Who it is for</span>{esc(grade_text(record))}<br>{esc(field_text(record))}<br>{esc('Nationwide' if 'ALL' in (record.get('states') or []) else ', '.join(STATE_NAME.get(code, code) for code in record.get('states') or []))}</div>
  <div class="fact"><span>Application fee</span>None. Legitimate scholarships do not charge one.</div>
</div>
<p>{esc(record.get('deadline_display'))}</p>
{extra}
<h2>Eligibility requirements</h2>
<ul>{requirements}</ul>
<ul>
  <li>{esc(gpa_line)}</li>
  <li>{esc(essay_line)}</li>
  <li>Eligibility tags: {esc(tag_text(record) or 'None beyond the summary.')}</li>
</ul>
<p><a class="button" href="{esc(record['official_url'])}">Official provider page</a></p>
<h2>Source and verification</h2>
<ul>
  <li>Source: {esc(record.get('source_name'))}</li>
  <li>Source page: <a href="{esc(record['source_url'])}">{esc(record['source_url'])}</a></li>
  <li>Last verified: <time datetime="{esc(record.get('last_verified'))}">{esc(record.get('last_verified'))}</time></li>
  <li>Link status: {esc(record.get('link_status') or 'unchecked')}</li>
</ul>
{quotes}
{'' if not record.get('notes') else '<h2>Notes from the check</h2><p>' + esc(record.get('notes')) + '</p>'}
{affiliate_slot()}
{sponsored_block()}
<script type="application/ld+json">{json.dumps(schema)}</script>
"""
    description = f"{record['name']}: {money(record)}. Deadline: {record.get('deadline_display')[:140]}"
    return layout(f"{record['name']} | {SITE_NAME}", description, body, f"/scholarships/{record['id']}/", origin, as_of, "/")


def guides_index(origin, as_of):
    body = """
<h1>Guides</h1>
<p class="lede">Short U.S. guides. They cite public federal pages and do not add scholarship deadlines of their own.</p>
<ul>
  <li><a href="/guides/fafsa-basics/">FAFSA basics</a></li>
  <li><a href="/guides/avoiding-scholarship-scams/">Avoiding scholarship scams</a></li>
  <li><a href="/guides/essay-tips/">Essay tips</a></li>
</ul>
"""
    return layout("Guides | " + SITE_NAME, "FAFSA basics, scholarship scam warnings, and essay tips for U.S. students.", body, "/guides/", origin, as_of, "/guides/")


def guide_fafsa(origin, as_of):
    body = """
<p class="crumbs"><a href="/guides/">Guides</a> / FAFSA basics</p>
<h1>FAFSA basics</h1>
<p>The Free Application for Federal Student Aid is the form used for the Federal Pell Grant and for many state grants in this directory. Federal Student Aid’s Pell Grant article says the FAFSA form is always free.</p>
<h2>What to do</h2>
<ul>
  <li>Submit the FAFSA yourself, on the official Federal Student Aid site. The FTC says only you and your family should complete it.</li>
  <li>Do not pay a company to fill it out. A fee is not required, and paying one does not create eligibility.</li>
  <li>List every college you are considering. Schools use the form to build aid offers.</li>
  <li>A college or state can set an earlier deadline than any federal processing window. This directory does not invent a single national FAFSA due date, because the federal deadline page we requested on November 30, 2026 did not return a date we could quote.</li>
  <li>Keep your FSA ID private. The FTC says not to share it, including with a consultant.</li>
</ul>
<p>Source: <a href="https://studentaid.gov/articles/dont-miss-out-on-pell-grants/">Federal Student Aid, “Don’t Miss Out on Federal Pell Grants”</a> and <a href="https://consumer.ftc.gov/articles/how-avoid-scholarship-and-financial-aid-scams">FTC, “How to avoid scholarship and financial aid scams”</a>.</p>
"""
    return layout("FAFSA basics | " + SITE_NAME, "How the free FAFSA works for U.S. federal and state student aid, without a paid preparer.", body, "/guides/fafsa-basics/", origin, as_of, "/guides/")


def guide_scams(origin, as_of):
    body = """
<p class="crumbs"><a href="/guides/">Guides</a> / Avoiding scholarship scams</p>
<h1>Avoiding scholarship scams</h1>
<p>The Federal Trade Commission says scholarship and financial-aid scams often start with a social post, email, or letter that claims you have been selected. Seminars and calls are often a high-pressure pitch to pay immediately.</p>
<h2>Rules worth memorizing</h2>
<ul>
  <li>Never pay to apply for a scholarship. The FTC says to walk away from a “processing cost,” “redemption fee,” or other upfront payment.</li>
  <li>Legitimate scholarships do not charge application fees. This directory rejects any listing that charges one.</li>
  <li>The FAFSA is always free to fill out and submit. You can be fined up to $20,000 and face jail time for false information on it, according to the FTC article.</li>
  <li>Never share your FSA ID.</li>
  <li>Unsolicited “you’ve been selected” messages that ask for a fee, a bank account, or a credit card are a warning sign.</li>
</ul>
<p>Source: <a href="https://consumer.ftc.gov/articles/how-avoid-scholarship-and-financial-aid-scams">FTC consumer advice, reviewed November 30, 2026</a>.</p>
<script type="application/ld+json">{"@context":"https://schema.org","@type":"FAQPage","mainEntity":[{"@type":"Question","name":"Do legitimate U.S. scholarships charge application fees?","acceptedAnswer":{"@type":"Answer","text":"No. The FTC tells students never to pay to apply for a scholarship, and this directory does not list awards that charge a fee."}}]}</script>
"""
    return layout("Avoiding scholarship scams | " + SITE_NAME, "FTC guidance for U.S. students: legitimate scholarships do not charge application fees.", body, "/guides/avoiding-scholarship-scams/", origin, as_of, "/guides/")


def guide_essays(origin, as_of):
    body = """
<p class="crumbs"><a href="/guides/">Guides</a> / Essay tips</p>
<h1>Essay tips</h1>
<p>This is general writing advice from Scholarship Deadline Tracker. It is not a provider’s prompt, and it does not create eligibility. If a record on this site says the verified application has no essay, do not add one unless the official form asks for it.</p>
<ul>
  <li>Answer the prompt that the provider published. A recycled essay that ignores the question is weaker than a short direct one.</li>
  <li>Use one specific scene, job, class, or family responsibility, then say what changed because of it.</li>
  <li>Name the course of study and the school type in plain words. Readers should not have to guess your plan.</li>
  <li>Cut throat-clearing. “I have always loved learning” can usually be deleted.</li>
  <li>Leave time to read the essay aloud and to confirm the deadline time zone on the provider’s page.</li>
  <li>Never pay a service that guarantees an award if you buy an essay.</li>
</ul>
<p>For programs that require an essay, the detail page says so only when the official instructions we opened said so.</p>
"""
    return layout("Scholarship essay tips | " + SITE_NAME, "Plain essay advice for U.S. scholarship applications. Not a provider prompt.", body, "/guides/essay-tips/", origin, as_of, "/guides/")


def about_page(origin, as_of, count):
    body = f"""
<h1>About</h1>
<p>{SITE_NAME} is a free, static directory of U.S. college scholarships and grants. It is for students who live in the United States or who attend U.S. schools, and for families and counselors helping them. It does not list awards whose applicants must be residents of another country.</p>
<p>There are {count} verified records in this build. Each one was taken from an official provider, foundation, state-agency, or federal page. Competing scholarship databases were not copied.</p>
<p>The site has not been launched. No domain has been purchased. Forms, affiliate boxes, sponsored placements, and deadline alerts are in test mode. They do not send email, charge a card, or sign anyone up with an ad network.</p>
<p>We are not the U.S. Department of Education, a state grant agency, a college, or a lender. Confirm every award on the official page before you apply. Amounts and dates change.</p>
<p><a href="/sources/">Read the sources and methodology</a>.</p>
"""
    return layout("About | " + SITE_NAME, "What Scholarship Deadline Tracker is: a free U.S. scholarship directory that has not been launched.", body, "/about/", origin, as_of, "/")


def sources_page(records, pending, origin, as_of):
    rows = []
    for record in sorted(records, key=lambda item: (item.get("source_kind") or "", item["name"])):
        rows.append(
            "<tr><td><a href=\"/scholarships/{id}/\">{name}</a></td><td>{kind}</td><td><a href=\"{url}\">{source}</a></td><td>{verified}</td><td>{status}</td><td>{link}</td></tr>".format(
                id=esc(record["id"]),
                name=esc(record["name"]),
                kind=esc(record.get("source_kind")),
                url=esc(record["source_url"]),
                source=esc(record.get("source_name")),
                verified=esc(record.get("last_verified")),
                status=esc(record.get("status")),
                link=esc(record.get("link_status")),
            )
        )
    pending_items = "".join(
        f"<li><strong>{esc(item['name'])}</strong> — {esc(item['source'])}. {esc(item['reason'])}</li>"
        for item in pending
    )
    body = f"""
<h1>Sources and methodology</h1>
<p>Records are added only from a public official page: a federal agency, a state higher-education agency, a college, a community foundation, or the scholarship provider’s own site. Pages from Fastweb, Scholarships.com, Bold.org, Niche, and similar aggregators are not a source.</p>
<h2>What a record must show</h2>
<ul>
  <li>Award amount, in the provider’s words. If the page has no dollar figure, the record says so and does not invent one.</li>
  <li>Deadline, including “rolling,” “school sets it,” or “no single date” when that is what the page says.</li>
  <li>Eligibility, the official link, the source, and the last-verified date.</li>
  <li>Application fee: none. A program that charges a fee is rejected.</li>
</ul>
<h2>Daily refresh</h2>
<p>A GitHub Actions workflow can run once a day. It recomputes recurring dates, removes fixed deadlines that have passed, drops duplicate official URLs, and requests each official link. A 404 or 410 is marked dead. A 401, 403, 405, or 429 is marked blocked, not dead. If robots.txt disallows the path, the job does not fetch the page. The workflow does not publish reader submissions.</p>
<h2>This build</h2>
<p>Verified on {esc(as_of.isoformat())}. Countdown dates use the calendar date stated by the provider, or a rule the provider stated in words, such as “the last Friday in January.” A rule is labeled on the record. Passed one-time dates stay on the expired page until a newer official date is checked.</p>
<h2>Verified records</h2>
<table>
<thead><tr><th>Award</th><th>Source type</th><th>Source</th><th>Verified</th><th>Status</th><th>Link</th></tr></thead>
<tbody>{''.join(rows)}</tbody>
</table>
<h2>Pending sources</h2>
<p>These were not published as scholarships.</p>
<ul>{pending_items}</ul>
"""
    return layout("Sources and methodology | " + SITE_NAME, "How Scholarship Deadline Tracker verifies U.S. awards, deadlines, and links.", body, "/sources/", origin, as_of, "/sources/")


def privacy_page(origin, as_of):
    body = """
<h1>Privacy</h1>
<p>This static site does not have accounts. The test-mode scholarship form and the test-mode deadline-alert form do not send what you type to a server, an email tool, or an advertiser. There is no payment form.</p>
<p>Pages do not set tracking cookies and do not load an ad network or an affiliate tracker. Fonts may be requested from Google Fonts when your browser loads the typefaces. If that request is blocked, the site still works with the fallback typefaces.</p>
<p>Official provider sites you open from a record have their own privacy practices. We do not control them.</p>
<p>If a later version starts sending email or storing submissions, this page has to change first, and that version is not approved for launch.</p>
"""
    return layout("Privacy | " + SITE_NAME, "Privacy notes for the U.S. Scholarship Deadline Tracker static site.", body, "/privacy/", origin, as_of, "/")


def terms_page(origin, as_of):
    body = """
<h1>Terms</h1>
<p>The directory is information for people looking at U.S. college aid. It is not an offer of a scholarship, not financial, legal, or admissions advice, and not a promise that you will receive money.</p>
<p>Award amounts, deadlines, and rules change. The official provider page controls. If this site and the provider disagree, follow the provider and tell us through the test form so a person can check it. Submissions are not auto-published.</p>
<p>Test-mode alerts, affiliate slots, and sponsored boxes do not create a paid contract. No fee is collected. Ranking is never paid.</p>
<p>Do not copy this compilation to build a competing scholarship database. Facts on a provider’s own page remain that provider’s to publish.</p>
<p>The site is limited to U.S. awards for U.S. students and U.S. schools. It is not launched and has no custom domain.</p>
"""
    return layout("Terms | " + SITE_NAME, "Terms for using Scholarship Deadline Tracker.", body, "/terms/", origin, as_of, "/")


def submit_page(origin, as_of):
    body = """
<h1>Submit a scholarship</h1>
<p class="test-note">Test mode. This form is for providers and agencies. It is not connected to a server. Nothing is emailed, stored, or published. A real queue would be moderated by a person before anything appeared. Reader submissions are never auto-published.</p>
<form>
  <div class="two">
    <label>Organization<input name="org" autocomplete="organization"></label>
    <label>Your work email<input name="email" type="email" autocomplete="email"></label>
  </div>
  <label>Scholarship name<input name="name"></label>
  <label>Official page URL<input name="url" type="url" placeholder="https://"></label>
  <div class="two">
    <label>Award amount, as published<input name="amount"></label>
    <label>Deadline, as published<input name="deadline"></label>
  </div>
  <label>Eligibility<textarea name="eligibility"></textarea></label>
  <label><input type="checkbox" name="fee" value="no"> This award does not charge an application fee</label>
  <p><button type="button" data-test-button="submit-note">Queue for review (test mode)</button></p>
  <p id="submit-note" class="test-note" hidden>Test mode: nothing was sent and nothing will be published. A moderator would have to verify the official page first.</p>
</form>
"""
    return layout("Submit a scholarship | " + SITE_NAME, "Provider form in test mode. Submissions are not published automatically.", body, "/submit/", origin, as_of, "/")


def alerts_page(origin, as_of):
    body = """
<h1>Premium deadline alerts</h1>
<p class="test-note">Test mode. Alerts are not for sale. This page does not send email, charge a card, or start a subscription. No price is collected.</p>
<p>A later version could warn a student before a saved deadline. That version needs the owner’s approval and a privacy update before it sends anything.</p>
<form>
  <label>Email<input type="email" name="email" autocomplete="email"></label>
  <label>State<select name="state"><option value="">Any</option></select></label>
  <label>How far ahead<select name="lead"><option>7 days</option><option>30 days</option></select></label>
  <p><button type="button" data-test-button="alert-note">Save alert (test mode)</button></p>
  <p id="alert-note" class="test-note" hidden>Test mode: no email was sent and no payment was started.</p>
</form>
"""
    return layout("Deadline alerts | " + SITE_NAME, "Test-mode deadline alerts. No email is sent and no payment is taken.", body, "/alerts/", origin, as_of, "/")


def expired_page(records, origin, as_of):
    rows = expired(records)
    body = f"""
<h1>Passed deadlines</h1>
<p class="lede">These fixed or cycle dates were on the official page and are now before {esc(as_of.strftime('%B %-d, %Y'))}. They are off the open tracker. Recurring rules roll forward instead of landing here. A program returns only when a newer official date is verified.</p>
{cards(rows) if rows else '<p class="empty">No verified deadline has expired in this build.</p>'}
"""
    return layout("Passed deadlines | " + SITE_NAME, "U.S. scholarship deadlines that have passed and were removed from the open list.", body, "/deadlines/expired/", origin, as_of, "/deadlines/this-month/")


def sitemap(origin, paths: list[str]) -> str:
    base = origin.rstrip("/")
    urls = []
    for path in paths:
        loc = f"{base}{path}" if base else path
        urls.append(f"  <url><loc>{esc(loc)}</loc></url>")
    return '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + "\n".join(urls) + "\n</urlset>\n"


def robots(origin) -> str:
    line = f"Sitemap: {origin.rstrip('/')}/sitemap.xml\n" if origin else ""
    return "User-agent: *\nAllow: /\n" + line


def render_site(records, out: Path, as_of: date, origin: str, pending: list[dict]):
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    assets = out / "assets"
    assets.mkdir()
    shutil.copy(ROOT / "static" / "css" / "site.css", assets / "site.css")
    shutil.copy(ROOT / "static" / "js" / "site.js", assets / "site.js")
    (assets / "favicon.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="6" fill="#fffaf2" stroke="#1c1915"/><text x="4" y="22" font-family="Georgia" font-size="14" fill="#8d2c2a">30</text></svg>'
    )
    paths = []

    def add(rel, content):
        write_page(out, rel, content)
        if rel in ("", "/"):
            paths.append("/")
        else:
            paths.append(rel if rel.endswith("/") else rel)

    opened = active(records)
    add("/", home_page(records, origin, as_of))
    add("/tracker/", tracker_page(records, origin, as_of))
    add("/deadlines/this-week/", deadline_page(records, origin, as_of, "week"))
    add("/deadlines/this-month/", deadline_page(records, origin, as_of, "month"))
    add("/deadlines/expired/", expired_page(records, origin, as_of))
    add("/states/", state_index(records, origin, as_of))
    for code, name in STATES:
        add(f"/states/{slugify(name)}/", state_page(records, origin, as_of, code, name))
    for key, label, title in GRADES:
        chosen = [record for record in opened if key in (record.get("grade_levels") or [])]
        intro = f"Verified U.S. awards whose official rules include {label.lower()}."
        add(f"/grades/{key}/", listing_page(records, origin, as_of, title, intro, f"/grades/{key}/", chosen))
    fields = sorted({field for record in opened for field in record.get("fields") or [] if field != "any"})
    major_links = []
    for field in fields:
        label = MAJORS.get(field, field)
        chosen = [record for record in opened if field in (record.get("fields") or [])]
        intro = f"Verified U.S. awards in {label.lower()}. Study-abroad awards in this directory are for U.S. undergraduates only."
        add(f"/majors/{field}/", listing_page(records, origin, as_of, f"{label} scholarships", intro, f"/majors/{field}/", chosen))
        major_links.append(f'<li><a href="/majors/{esc(field)}/">{esc(label)} scholarships</a> ({len(chosen)})</li>')
    add("/majors/", layout("Scholarships by major | " + SITE_NAME, "U.S. scholarships grouped by field of study.", f"<h1>Scholarships by major</h1><ul>{''.join(major_links)}</ul>", "/majors/", origin, as_of, "/"))
    for key, title in ELIGIBILITY:
        if key == "no-gpa":
            add("/eligibility/no-gpa/", no_gpa_page(records, origin, as_of))
            continue
        if key == "no-essay":
            chosen = [record for record in opened if record.get("essay_required") is False]
            intro = "Listed only when the official application we verified does not require a scholarship essay. Silence does not count."
        else:
            chosen = [record for record in opened if key in (record.get("eligibility_tags") or [])]
            intro = f"Verified U.S. awards tagged {title.lower()} from the official rules, not from an aggregator category."
            if not chosen:
                intro += " None of the pages checked in this build matched this category. The page stays up so the gap is visible."
        add(f"/eligibility/{key}/", listing_page(records, origin, as_of, title, intro, f"/eligibility/{key}/", chosen))
    for record in records:
        add(f"/scholarships/{record['id']}/", detail_page(record, origin, as_of))
    add("/guides/", guides_index(origin, as_of))
    add("/guides/fafsa-basics/", guide_fafsa(origin, as_of))
    add("/guides/avoiding-scholarship-scams/", guide_scams(origin, as_of))
    add("/guides/essay-tips/", guide_essays(origin, as_of))
    add("/about/", about_page(origin, as_of, len(records)))
    add("/sources/", sources_page(records, pending, origin, as_of))
    add("/privacy/", privacy_page(origin, as_of))
    add("/terms/", terms_page(origin, as_of))
    add("/submit/", submit_page(origin, as_of))
    add("/alerts/", alerts_page(origin, as_of))
    (out / "sitemap.xml").write_text(sitemap(origin, paths))
    (out / "robots.txt").write_text(robots(origin))
    (out / "data").mkdir()
    (out / "data" / "scholarships.json").write_text(json.dumps(records, indent=2))
    write_page(out, "/404.html", layout("Page not found | " + SITE_NAME, "That page is not in the directory.", "<h1>Page not found</h1><p><a href='/'>Back to the tracker</a></p>", "/404.html", origin, as_of, "/"))
    return paths
