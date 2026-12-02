"""Strict extractors for audited official aviation series, stored outside the text index."""

from __future__ import annotations

import calendar
import re
from decimal import Decimal

from lxml import html

from app.security.guardrails import assess_input
from app.sync import extract as X
from app.sync.policy import Candidate, key_for

STAT = "aviation_stat"
UNITS = {"number": 1, "lakh": 100_000, "crore": 10_000_000, "million": 1_000_000, "billion": 1_000_000_000,
         "percent": 1, "second": 1}
METRICS = {
    "passengers_carried": ("Passengers carried", "यात्रियों की संख्या", "passengers"),
    "airport_throughput": ("Airport passenger throughput", "हवाई अड्डा यात्री आवागमन", "passenger movements"),
    "aircraft_movements": ("Aircraft movements", "विमानों का आवागमन", "movements"),
    "flight_departures": ("Departing flights", "प्रस्थान करने वाली उड़ानें", "departures"),
    "airports": ("Airport network", "हवाई अड्डा नेटवर्क", "airports"),
    "operational_airports": ("Operational airports", "परिचालन वाले हवाई अड्डे", "airports"),
    "fleet": ("Fleet strength", "विमानों का बेड़ा", "aircraft"),
    "market_share": ("Domestic airline market share", "घरेलू एयरलाइन बाज़ार हिस्सेदारी", "%"),
    "dy_journeys": ("Digi Yatra journeys", "डिजी यात्रा से की गई यात्राएँ", "journeys"),
    "dy_downloads": ("Digi Yatra app downloads", "डिजी यात्रा ऐप डाउनलोड", "downloads"),
    "dy_users": ("Digi Yatra reported users", "डिजी यात्रा के रिपोर्ट किए गए उपयोगकर्ता", "users"),
    "dy_airports": ("Reported Digi Yatra airport coverage", "डिजी यात्रा की रिपोर्ट की गई हवाई अड्डा कवरेज", "airports"),
    "dy_planned_airports": ("Planned Digi Yatra airport expansion", "डिजी यात्रा के विस्तार की योजना", "airports"),
    "dy_processing": ("Average airport entry processing time", "हवाई अड्डा प्रवेश का औसत समय", "seconds"),
    "udan_passengers": ("Passengers reported under UDAN", "उड़ान योजना के रिपोर्ट किए गए यात्री", "passengers"),
    "udan_routes": ("Routes reported under UDAN", "उड़ान योजना के रिपोर्ट किए गए मार्ग", "routes"),
    "udan_airports": ("Locations reported under UDAN", "उड़ान योजना के रिपोर्ट किए गए स्थान", "locations"),
}
PIB_STATS = {"2267024", "2331200", "2089984", "2052596", "1932916", "1917919", "2285671"}
NUM = r"\d+(?:,\d+)*(?:\.\d+)?"
FY = r"(20\d\d)[–-](\d\d)"

COVERAGE_NOTICE = "Dated airport count only. The report does not establish a complete airport or terminal roster."
DOMESTIC = "Scheduled domestic airlines, passengers carried."
INTERNATIONAL = "Passengers carried on international routes by scheduled Indian and foreign carriers."
THROUGHPUT = "Passenger movements handled by airports. A journey can be counted at more than one airport."
SCHEDULED_INDIAN = "Scheduled Indian operators, combined domestic and international operations only."


def exact_value(raw: str, unit: str) -> Decimal:
    if not re.fullmatch(NUM, raw) or unit not in UNITS:
        raise ValueError("invalid reported number or unit")
    if "," in raw and not re.fullmatch(
        r"(?:\d{1,3}(?:,\d{3})+|\d{1,2}(?:,\d{2})*,\d{3})(?:\.\d+)?", raw
    ):
        raise ValueError("invalid digit grouping")
    return Decimal(raw.replace(",", "")) * UNITS[unit]


def financial_year(year: int) -> tuple[str, str]:
    return f"{year:04}-04-01", f"{year + 1:04}-03-31"


def month_period(year: int, month: int) -> tuple[str, str]:
    return f"{year:04}-{month:02}-01", f"{year:04}-{month:02}-{calendar.monthrange(year, month)[1]:02}"


def observation(spec, metric, raw, unit, period, *, scope="combined", series, definition, table,
                period_type="as_of", published=None, qualifier="", page=None, airport=None, airline=None):
    start, end = period
    value = exact_value(raw, unit)
    if value < 0 or (unit == "percent" and value > 100) or (start and start > end):
        raise ValueError("invalid observation")
    label, _, normalized_unit = METRICS[metric]
    data = {
        "metric": metric, "series": series, "label": label, "reported_value": raw, "reported_unit": unit,
        "value": format(value, "f"), "unit": normalized_unit, "period_start": start, "period_end": end,
        "period_type": period_type, "scope": scope, "geography": "India", "airport": airport, "airline": airline,
        "definition": definition, "table": table, "page": page, "qualifier": qualifier, "validation": "source-specific",
    }
    identity = "|".join(str(x or "") for x in (metric, series, scope, period_type, start, end, airport, airline))
    reported = f"{qualifier + ' ' if qualifier else ''}{raw}{' ' + unit if unit != 'number' else ''}"
    body = f"{label} ({series}, {scope}, {airport or airline or 'India'}, {start or 'as of'}–{end}): {reported}."
    return Candidate(key_for(spec.source_id, STAT, identity), STAT, label, table, None, body,
                     f"page={page}" if page else None, "en", published, None, None, None,
                     ["validated source layout; named approval and publication required"],
                     url=spec.url, extra={"source_kind": STAT, "topic": "aviation_stats", "observation": data})


def parse_dashboard(spec, doc):
    groups = {
        "domestic": {"Aircraft movements": "aircraft_movements", "Airport footfalls": "airport_throughput",
                     "Departing flights": "flight_departures"},
        "international": {"Aircraft movements": "aircraft_movements", "Airport footfalls": "airport_throughput",
                          "Departing flights": "flight_departures"},
        "udan": {"Airports": "udan_airports", "Routes": "udan_routes", "Passengers": "udan_passengers"},
    }
    rows = []
    for scope, fields in groups.items():
        panel = doc.xpath(f"//*[@id='{scope}']")
        if not panel:
            continue
        text = " ".join(panel[0].text_content().split())
        when = re.match(r"(?:On|Till) (\d{1,2}) ([A-Za-z]+) (\d{4})\b", text)
        day = X.parse_date(*when.groups()) if when else None
        if not day:
            continue
        for card in panel[0].xpath(".//*[contains(concat(' ', normalize-space(@class), ' '), ' metric-title ')]"):
            title = [" ".join(x.text_content().split()) for x in card.xpath("./h3|./h4")]
            if len(title) != 2 or title[0] not in fields:
                continue
            n = re.fullmatch(rf"({NUM})(?: (Lakhs?|Crores?))?", title[1], re.I)
            if not n:
                continue
            metric = fields[title[0]]
            definition = {
                "airport_throughput": THROUGHPUT,
                "aircraft_movements": "Arrivals and departures combined.",
                "flight_departures": "Departing flights only.",
                "udan_airports": "Cumulative locations in the Ministry's UDAN dashboard, including non-airport facilities.",
                "udan_routes": "Cumulative routes reported under the Regional Connectivity Scheme.",
                "udan_passengers": "Cumulative passenger count reported under the Regional Connectivity Scheme.",
            }[metric]
            rows.append(observation(
                spec, metric, n[1], n[2].lower().rstrip("s") if n[2] else "number",
                (None if scope == "udan" else day, day), scope="combined" if scope == "udan" else scope,
                series="moca_udan" if scope == "udan" else "moca_daily",
                definition=definition, table=scope, period_type="as_of" if scope == "udan" else "day",
            ))
    return rows


def parse_performance(spec, ex):
    rows = []
    sections = {s.heading: " ".join(s.text.split()) for s in ex.sections}
    if m := re.search(r"airport network increased from (\d+) airports in (20\d\d) to (\d+) in (20\d\d)",
                      sections.get("Expanding Airports and Connectivity", ""), re.I):
        for count, year in ((m[1], m[2]), (m[3], m[4])):
            rows.append(observation(spec, "airports", count, "number", (None, year), series="moca_airport_network",
                                    definition="Airports in the Ministry's reported network. " + COVERAGE_NOTICE,
                                    table="Expanding Airports and Connectivity", period_type="reported_year"))
    text = sections.get("Supporting Passenger and Cargo Movement", "")
    for pattern, scope, definition in (
        (rf"Scheduled domestic airlines carried ({NUM}) million passengers in financial year {FY}, compared with ({NUM}) million in {FY}",
         "domestic", DOMESTIC),
        (rf"International routes served by scheduled Indian and foreign carriers carried ({NUM}) million passengers in {FY}, compared with ({NUM}) million in the preceding financial year",
         "international", INTERNATIONAL),
    ):
        if m := re.search(pattern, text, re.I):
            year = int(m[2])
            if int(m[3]) != (year + 1) % 100 or (scope == "domestic" and (int(m[5]), int(m[6])) != (year - 1, year % 100)):
                continue
            for y, value in ((year, m[1]), (year - 1, m[4])):
                rows.append(observation(spec, "passengers_carried", value, "million", financial_year(y), scope=scope,
                                        series=f"moca_{scope}_carried", definition=definition,
                                        table="Supporting Passenger and Cargo Movement", period_type="fy"))
    if m := re.search(rf"By ([A-Za-z]+) (20\d\d), passengers had used the facility more than ({NUM}|eight) crore times",
                      sections.get("Improving Passenger Services", ""), re.I):
        month = X.EN_MONTHS.get(m[1].lower()[:3])
        if month:
            rows.append(observation(spec, "dy_journeys", "8" if m[3].lower() == "eight" else m[3], "crore",
                                    (None, f"{m[2]}-{month:02}"), series="dy_journeys",
                                    definition="Reported uses of the facility. Repeat journeys can be included.",
                                    table="Improving Passenger Services", period_type="reported_month", qualifier="more than"))
    # Keep a handful of clearly headed descriptive passages under the normal document approval path.
    for heading in ("Strengthening Regional Air Services", "Developing Aviation Skills and Digital Licensing",
                    "Modernising Aviation Legislation", "Advancing Sustainable Aviation"):
        if (body := sections.get(heading, "")) and len(body) < 1800 and not assess_input(body).injection:
            rows.append(Candidate(key_for(spec.source_id, "section", heading), "section", heading,
                                  heading, None, body, None, "en", ex.published_on, None, None, None,
                                  url=spec.url, extra={"topic": "aviation_initiatives", "source_kind": "aviation_info"}))
    return rows


def parse_pib(spec, ex, raw: bytes | None = None):
    if not ex.published_on:
        return []
    text = " ".join(" ".join(s.text.split()) for s in ex.sections)
    release = spec.url.rsplit("=", 1)[-1]
    patterns = {
        "2267024": (
            ("dy_journeys", rf"enabled over ({NUM}) crore seamless journeys", "crore", "more than"),
            ("dy_downloads", rf"with over ({NUM}) crore downloads", "crore", "more than"),
            ("dy_airports", rf"active at ({NUM}) airports", "number", ""),
        ),
        "2331200": (
            ("dy_journeys", rf"enabled more than ({NUM}) million journeys", "million", "more than"),
            ("dy_users", rf"platform has over ({NUM}) million users", "million", "more than"),
            ("dy_airports", rf"million journeys across ({NUM}) domestic airports", "number", ""),
        ),
        "2089984": (
            ("dy_journeys", rf"({NUM})\+ crore journeys have been completed", "crore", "more than"),
            ("dy_downloads", rf"({NUM})\+ lakh users downloaded the app", "lakh", "more than"),
        ),
        "2052596": (("dy_downloads", rf"Over ({NUM}) lakh users have already downloaded the app", "lakh", "more than"),),
    }
    rows = []
    definitions = {"dy_journeys": "Reported journeys using Digi Yatra, including repeat journeys.",
                   "dy_users": "Reported users, without a published definition of registration or unique active use.",
                   "dy_downloads": "Reported app downloads or users downloading the app, as worded in the release.",
                   "dy_airports": COVERAGE_NOTICE}
    for metric, pattern, unit, qualifier in patterns.get(release, ()):
        matches = set(re.findall(pattern, text, re.I))
        if len(matches) == 1:
            rows.append(observation(spec, metric, matches.pop(), unit, (None, ex.published_on),
                                    series=metric, definition=definitions[metric], table=f"PIB release {release}",
                                    published=ex.published_on, qualifier=qualifier,
                                    scope="domestic" if metric == "dy_airports" and release == "2331200" else "combined"))
    # The article supplies a before/after comparison but does not date the baseline.
    if release == "2267024":
        m = re.search(rf"reduced average airport entry processing times from ({NUM}) seconds down to just ({NUM}) seconds", text)
        if m:
            rows.append(observation(spec, "dy_processing", m[2], "second", (None, ex.published_on),
                                    series="dy_entry_time", definition=f"Average airport entry processing time reported by PIB; "
                                    f"undated baseline {m[1]} seconds.", table=f"PIB release {release}", published=ex.published_on))
    if release == "2089984":
        m = re.search(rf"2024 \(January-November\).*?carrying a total of ({NUM}) million scheduled passengers.*?"
                      rf"carrying total of ({NUM}) million scheduled passengers.*?2023 \(January-November\)", text, re.I)
        if m:
            for year, raw in ((2024, m[1]), (2023, m[2])):
                rows.append(observation(spec, "passengers_carried", raw, "million", (f"{year}-01-01", f"{year}-11-30"),
                                        period_type="cumulative", scope="domestic", series="moca_domestic_carried",
                                        definition=DOMESTIC, table=f"PIB release {release}", published=ex.published_on))
    if release == "2331200" and (m := re.search(r"further (\d+) domestic airports are planned to be covered by (20\d\d)", text)):
        rows.append(observation(spec, "dy_planned_airports", m[1], "number", (None, ex.published_on), scope="domestic",
                                series="dy_expansion_plans", definition=f"Additional airports planned by {m[2]}. This is a forecast.",
                                table=f"PIB release {release}", published=ex.published_on))
    if release == "2285671" and (m := re.search(r"operational airports increased from (\d+) in (\d{4}) to (\d+) as of (\d+)th ([A-Za-z]+) (\d{4})", text, re.I)):
        as_of = X.parse_date(m[4], m[5], m[6])
        if as_of:
            for when, value in ((m[2], m[1]), (as_of, m[3])):
                rows.append(observation(spec, "operational_airports", value, "number", (None, when),
                                        series="pib_operational_airports", definition=COVERAGE_NOTICE, table=f"PIB release {release}",
                                        published=ex.published_on, period_type="as_of" if len(when) == 10 else "reported_year"))
    if release == "1932916":
        m = re.search(rf"In the month of May 2022, passenger count was ({NUM}) lakh, which in May 2023 rose to ({NUM}) lakh", text)
        if m:
            for year, value in ((2022, m[1]), (2023, m[2])):
                rows.append(observation(spec, "passengers_carried", value, "lakh", month_period(year, 5), scope="domestic",
                                        series="moca_domestic_carried", definition=DOMESTIC, table=f"PIB release {release}",
                                        published=ex.published_on, period_type="month"))
    if release == "1917919" and raw is not None:
        rows.extend(parse_market_share(spec, html.fromstring(raw), ex.published_on))
    return rows


def parse_market_share(spec, doc, published):
    for table in doc.xpath("//table"):
        rows = [[" ".join(c.text_content().split()) for c in row.xpath("./td|./th")] for row in table.xpath(".//tr")]
        if len(rows) < 6 or not all(x in " ".join(sum(rows[:2], [])) for x in ("2019", "2023", "Market Share", "Pax carried")):
            continue
        data = [r for r in rows[2:] if len(r) == 5 and r[0]]
        if len({r[0] for r in data}) != len(data) or not all(all(re.fullmatch(rf"{NUM}|-", n) for n in r[1:]) for r in data):
            continue
        result = []
        for year, col in ((2019, 2), (2023, 4)):
            shares = [(r[0], r[col]) for r in data if r[col] != "-"]
            if abs(sum(exact_value(value, "percent") for _, value in shares) - 100) > 1:
                return []
            for name, value in shares:
                result.append(observation(spec, "market_share", value, "percent", (f"{year}-01-01", f"{year}-03-31"),
                                          scope="domestic", series="dgca_domestic_share", airline="IndiGo" if name.casefold() == "indigo" else name,
                                          definition="Share of reported passengers carried by scheduled domestic airlines for January–March.",
                                          table="Market share of Scheduled Domestic Airlines", published=published,
                                          period_type="cumulative"))
        return result
    return []


def parse_economic_survey(spec, pages):
    if len(pages) != 1:
        return []
    text = pages[0]
    if not all(x in text for x in ("Table 1.29: Growth of Civil Aviation", "P: Provisional", "Scheduled Indian Operators")):
        return []
    header = next((line.split() for line in text.splitlines() if line.startswith("2013-14 ")), [])
    if not header or not all(re.fullmatch(r"20\d\d-\d\d(?:\(P\))?", col) for col in header):
        return []
    if [int(col[:4]) for col in header] != list(range(2013, 2013 + len(header))):
        return []
    rows = []
    for metric, label, unit, series, definition in (
        ("fleet", r"1\. Total fleet strength \(number\)", "number", "economic_survey_fleet", "Fleet strength reported in Economic Survey Table 1.29."),
        ("passengers_carried", r"3\. Number of passengers\s+carried \(lakh\)", "lakh", "scheduled_indian_carried", SCHEDULED_INDIAN),
        ("airport_throughput", r"Total at Indian airports", "lakh", "economic_survey_throughput", THROUGHPUT),
    ):
        m = re.search(rf"^{label}\s+([\d. ]+)$", text, re.M | re.I)
        if not m or len(values := m[1].split()) != len(header):
            return []
        for col, value in zip(header, values, strict=True):
            year = int(col[:4])
            if col.endswith("(P)"):
                continue  # the table does not identify the provisional column's cutoff
            if int(col[5:7]) != (year + 1) % 100:
                return []
            rows.append(observation(spec, metric, value, unit, financial_year(year), series=series, definition=definition,
                                    table="Economic Survey 2025–26, Table 1.29 (printed p.58)", page=1, period_type="fy"))
    return rows


def parse_mospi(spec, pages):
    """Accept the three actual/target columns only when all row totals reconcile."""
    for page, text in enumerate(pages, 1):
        heading = re.search(r"Table\s*-\s*(\d+): Airport-wise Passenger Traffic handled - ([A-Za-z]+) (20\d\d)\s*\(In Numbers\)", text)
        if not heading or not (month := X.EN_MONTHS.get(heading[2].lower()[:3])):
            continue
        year = int(heading[3])
        # Layout puts the headings after the table. The first numbered block is monthly.
        if not re.search(rf"Actual\s+{heading[2]}\s+{year - 1}\b", text) or not re.search(r"PAX\s+Traffic", text):
            continue
        total_pattern = r"^Total\s+\(International\+Domestic\)[ \t]+(\d+)[ \t]+(\d+)[ \t]+(\d+)[ \t]+-?\d+\.\d+[ \t]+-?\d+\.\d+[ \t]*$"
        total = re.search(total_pattern, text, re.M)
        if not total:
            continue
        rows = {}
        name = None
        for line in text[:total.start()].splitlines():
            found = re.fullmatch(r"(?:(Mumbai|Kolkata|Delhi|Chennai|Trivandrum|Others|Total) )?(International|Domestic) "
                                 r"(\d+) (\d+) (\d+) -?\d+\.\d+ -?\d+\.\d+", " ".join(line.split()))
            if found:
                label, scope, target, current, prior = found.groups()
                name = label or name
                if (name, scope) in rows:
                    return []
                rows[name, scope] = (int(target), int(current), int(prior))
        places = ("Mumbai", "Kolkata", "Delhi", "Chennai", "Trivandrum", "Others")
        scopes = ("Domestic", "International")
        if set(rows) != {(p, s) for p in (*places, "Total") for s in scopes}:
            continue
        if any(abs(sum(rows[p, s][i] for p in places) - rows["Total", s][i]) > 1 for s in scopes for i in range(3)):
            continue
        if any(abs(sum(rows["Total", s][i] for s in scopes) - int(total[i + 1])) > 1 for i in range(3)):
            continue
        results = []
        for offset, col in ((0, 1), (1, 2)):
            period = month_period(year - offset, month)
            for place in (*places[:-1], "Total"):
                for scope in scopes:
                    results.append(observation(spec, "airport_throughput", str(rows[place, scope][col]), "number", period,
                                               scope=scope.lower(), series="mospi_airport_traffic", definition=THROUGHPUT,
                                               table=f"MoSPI airport-wise traffic, Table {heading[1]}", page=page,
                                               period_type="month", airport=None if place == "Total" else place))
            results.append(observation(spec, "airport_throughput", total[col + 1], "number", period,
                                       series="mospi_airport_traffic", definition=THROUGHPUT,
                                       table=f"MoSPI airport-wise traffic, Table {heading[1]}", page=page, period_type="month"))
        return results
    return []


def extract_html(spec, raw: bytes) -> list[Candidate]:
    ex = X.extract_html(raw.decode("utf-8", "replace"))
    if ex.blocked:
        return []
    if spec.source_id == "moca-dashboard":
        return parse_dashboard(spec, html.fromstring(raw))
    if spec.source_id == "moca-performance":
        return parse_performance(spec, ex)
    if spec.url.rsplit("=", 1)[-1] in PIB_STATS:
        return parse_pib(spec, ex, raw)
    return []
