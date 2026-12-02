"""Deterministic, publication-gated answers for Indian civil aviation statistics."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from sqlalchemy import select

from app.db.models import KnowledgePublication, OfficialRecord
from app.rag.clock import india_today
from app.rag.multilingual import digits
from app.schemas.chat import Source
from app.services.numbers import plain, quantity, requested_scale
from app.sync.aviation import METRICS, STAT, financial_year, month_period
from app.sync.extract import EN_MONTHS, HI_MONTHS

_AIRPORTS = {"Delhi": "delhi|new delhi|del|दिल्ली", "Mumbai": "mumbai|bombay|bom|मुंबई",
             "Kolkata": "kolkata|calcutta|ccu|कोलकाता", "Chennai": "chennai|madras|maa|चेन्नई",
             "Trivandrum": "trivandrum|thiruvananthapuram|trv|तिरुवनंतपुरम",
             "Bengaluru": "bengaluru|bangalore|blr|बेंगलुरु", "Hyderabad": "hyderabad|hyd|हैदराबाद",
             "Cochin": "kochi|cochin|cok|कोच्चि", "Goa": "goa|goi|gox|गोवा"}
_AIRLINES = {"IndiGo": "indigo|इंडिगो", "Air India": "air india|एयर इंडिया", "Akasa Air": "akasa|अकासा",
             "SpiceJet": "spicejet|स्पाइसजेट"}
_SCOPE = r"\b(domestic|international|gharelu|antarrashtriya)\b|घरेलू|अंतरराष्ट्रीय|अंतर्राष्ट्रीय"
_FOLLOW = re.compile(r"^(?:and |what about |how about |aur |और |पिछल[ेी]|previous |last year|how (?:much did|did) (?:it|that)|"
                     r"kitna (?:badha|increase)|कितन[ाी] बढ़|domestic\b|international\b|घरेलू|अंतरराष्ट्रीय)", re.I)
_PROCEDURE = re.compile(r"\b(?:eligible|eligibility|trial|registration|register|aadhaar|passport|e-gate|aaj|live|delay|boarding pass|"
                        r"verify my|can i use|will it work)\b|पात्रता|पंजीकरण|पासपोर्ट|उड़ान संख्या|आज", re.I)
_COUNT = r"how many|how much|number of|count|statistics|traffic|volume|growth|grew|grown|growth rate|"
_COUNT += r"kitne|kitna|kitni|aankde|कितन[ेीा]|संख्या|आंकड़े|आँकड़े|वृद्धि"
_GROWTH = r"\b(?:grow|growth|grew|grown|increase|increased|decrease|compare|comparison|yoy|year.over.year|badha)\b|वृद्धि|बढ़|तुलना"
_INDIAN = r"\b(?:india|indian|dgca|moca|aai)\b|भारत|भारतीय"
_FOREIGN = r"\b(?:united states|u\.?s\.?a\.?|united kingdom|china|japan|australia|canada|europe|dubai|worldwide|global)\b"
_DY = r"digi\s*-?\s*yatra|डिजी\s*यात्रा"
_MONTHS = {**EN_MONTHS, **HI_MONTHS}


@dataclass(frozen=True)
class Query:
    metric: str
    scope: str | None = None
    period_type: str | None = None
    start: str | None = None
    end: str | None = None
    airport: str | None = None
    airline: str | None = None
    growth: bool = False
    ranking: bool = False
    years: int = 1
    comparison: tuple[str, str] | None = None


def _entity(q: str, names: dict[str, str]) -> str | None:
    return next((name for name, terms in names.items() if re.search(rf"(?<!\w)(?:{terms})(?!\w)", q)), None)


def _period(q: str) -> tuple[str | None, str | None, str | None]:
    if m := re.search(r"\b(20\d\d)\s*[-–—/]\s*(20\d\d|\d\d)\b", q):
        y = int(m[1])
        if int(m[2][-2:]) == (y + 1) % 100 and "calendar" not in q:
            return ("fy", *financial_year(y))
    for match in re.finditer(r"(\S+)\s+(20\d\d)\b", q):
        token = match[1]
        month = _MONTHS.get(token) or (EN_MONTHS.get(token[:3]) if token in (
            "january", "february", "march", "april", "june", "july", "august", "september",
            "october", "november", "december") else None)
        if month:
            return ("month", *month_period(int(match[2]), month))
    if m := re.search(r"\b(20\d\d)\b", q):
        y = int(m[1])
        return ("fy", *financial_year(y)) if re.search(r"\bfy\b|fiscal|financial year|वित्तीय", q) else (
            "cy", f"{y}-01-01", f"{y}-12-31")
    if re.search(r"\b(?:monthly|each month)\b|मासिक", q):
        return "month", None, None
    if re.search(r"\b(?:calendar.year)\b|कैलेंडर", q):
        return "cy", None, None
    if re.search(r"\b(?:annual|yearly|financial year|fiscal|each year|every year)\b|हर साल|वार्षिक|वित्तीय", q):
        return "fy", None, None
    return None, None, None


def parse(question: str, prior: Query | None = None) -> Query | None:
    q = digits(question).casefold()
    # Current operations and passenger-policy questions stay on the original route.
    if _PROCEDURE.search(q) or re.search(r"\b(?:today|yesterday|right now|weather|flight status|gate assignment|forecast|predicted)\b|बीता कल|अभी", q):
        return None
    if re.search(_FOREIGN, q):
        return None
    growth = bool(re.search(_GROWTH, q))
    ranking = bool(re.search(r"busiest|most passengers|सबसे व्यस्त|सबसे ज़्यादा यात्री", q))
    scope = None
    if match := re.search(_SCOPE, q):
        scope = "domestic" if match[0] in ("domestic", "gharelu", "घरेलू") else "international"
    airport, airline = _entity(q, _AIRPORTS), _entity(q, _AIRLINES)
    kind, start, end = _period(q)
    previous = bool(re.search(r"previous year|last year|pichl[aei] saal|पिछल[ेाी] (?:वर्ष|साल)", q))
    if prior and _FOLLOW.search(q) and len(q.split()) <= 13 and not re.search(_DY, q):
        if previous and prior.start and prior.end:
            return replace(prior, scope=scope or prior.scope, start=_shift(prior.start, -1),
                           end=_shift(prior.end, -1), growth=growth, comparison=(prior.start, prior.end))
        if growth and not start and prior.start and prior.end and prior.comparison and prior.comparison[0] > prior.start:
            return replace(prior, scope=scope or prior.scope, start=prior.comparison[0], end=prior.comparison[1],
                           growth=True, comparison=(prior.start, prior.end))
        if not start and (scope or growth or previous):
            return replace(prior, scope=scope or prior.scope, growth=growth, years=1,
                           start=prior.start, end=prior.end, period_type=prior.period_type)
    metric = None
    if re.search(_DY, q) and re.search(_COUNT + r"|adoption|downloads|journeys|users|milestone|processing time|कवरेज", q):
        if re.search(r"download|डाउनलोड", q):
            metric = "dy_downloads"
        elif re.search(r"registered users|user base|users|how many people|kitne log|कितने लोग|उपयोगकर्ता", q):
            metric = "dy_users"
        elif re.search(r"airport|हवाई अड्ड", q) and not re.search(r"list|which|terminal|कौन", q):
            metric = "dy_planned_airports" if re.search(r"planned|expansion|प्रस्तावित|विस्तार", q) else "dy_airports"
        elif re.search(r"processing|seconds|सेकंड", q):
            metric = "dy_processing"
        elif re.search(r"passengers|journeys|used|use kar|यात्री|यात्राएँ|इस्तेमाल", q):
            metric = "dy_journeys"
    elif re.search(r"\budan\b|उड़ान योजना", q):
        metric = ("udan_routes" if re.search(r"routes|मार्ग", q) else "udan_airports" if re.search(r"airports|हवाई अड्ड", q)
                  else "udan_passengers" if re.search(r"passengers|यात्री", q) else "initiative")
    elif re.search(r"aviation|विमानन", q) and re.search(r"initiatives|schemes|legislation|licensing|sustainab|पहल|योजना", q):
        metric = "initiative"
    elif airport or airline or scope or re.search(_INDIAN, q) or ranking:
        if re.search(r"market share|बाज़ार हिस्सेदारी|बाजार हिस्सेदारी", q):
            metric, scope = "market_share", "domestic"
        elif re.search(r"aircraft movements?|विमान(?:ों)? का आवागमन", q):
            metric = "aircraft_movements"
        elif re.search(r"departing flights|flight departures|प्रस्थान करने वाली उड़ान", q) and re.search(_COUNT, q):
            metric = "flight_departures"
        elif re.search(r"fleet strength|fleet size|विमानों का बेड़ा", q):
            metric = "fleet"
        elif re.search(_COUNT, q) and re.search(r"airports?|हवाई अड्ड", q) and not re.search(r"passengers?|handled|throughput|यात्री", q):
            if re.search(r"planned|customs|terminal|प्रस्तावित|टर्मिनल", q):
                return None
            metric = "operational_airports" if re.search(r"operational|परिचालन", q) else "airports"
        elif ranking or (re.search(_COUNT, q) and re.search(r"passengers?|flyers|traffic|footfall|aviation|यात्री|विमानन", q)):
            airport_metric = airport or ranking or re.search(r"airport|throughput|footfall|handled|हवाई अड्ड", q)
            if (kind == "month" and "traffic" in q and not re.search(r"carried|carrier|airline", q)) or (
                not scope and growth and re.search(r"aviation|विमानन", q)
            ):
                airport_metric = True
            metric = "airport_throughput" if airport_metric else "passengers_carried"
    if not metric:
        return None
    if kind == "cy" and (metric.startswith(("dy_", "udan_")) or metric in ("airports", "operational_airports", "market_share")):
        kind = None
    n = re.search(r"\b(?:past|last) (\d|five|three|two) years\b|पिछले (\d) साल", q)
    years = max(1, min(9, int(n[2]) if n and n[2] else int(n[1]) if n and n[1].isdigit()
                       else {"five": 5, "three": 3, "two": 2}.get(n[1], 1) if n else 1))
    if growth and years > 1 and kind is None:
        kind = "fy"
    return Query(metric, scope, kind, start, end, airport, airline, growth, ranking, years)


def _shift(value: str | None, years: int) -> str | None:
    if not value:
        return None
    if len(value) < 10:
        return str(int(value[:4]) + years) + value[4:]
    d = date.fromisoformat(value)
    try:
        return d.replace(year=d.year + years).isoformat()
    except ValueError:  # leap-day comparison uses the end of February
        return d.replace(year=d.year + years, day=28).isoformat()


def resolve(question: str, user_history: list[str]) -> Query | None:
    current = None
    for turn in user_history[-6:]:
        current = parse(turn, current)
    return parse(question, current)


def _period_label(d):
    start, end = d["period_start"], d["period_end"]
    if d["period_type"] == "fy":
        return f"FY {start[:4]}–{end[2:4]}"
    if d["period_type"] == "month":
        return end[:7]
    return f"{start} to {end}" if start and start != end else end


def _source(i: int, row: OfficialRecord) -> Source:
    d = (row.media or {}).get("observation") or {}
    url = row.url + (f"#page={d['page']}" if d.get("page") else "")
    return Source(id=i, title=f"{row.organization} — {row.title}"[:160], source_file=row.source_id,
                  section=d.get("table") or row.title, snippet=d.get("definition", row.body[:230]), url=url,
                  score=1.0, verification_status="verified", source_type="government", source_tier=2,
                  published_on=row.published_on)


def _shown(d, hi=False, scale=None):
    qualifier = d["qualifier"]
    unit = d["reported_unit"]
    value = Decimal(d["value"])
    if unit == "percent":
        shown = f"{plain(value)}%"
    elif unit == "second":
        shown = f"{plain(value)} {'सेकंड' if hi else 'seconds'}"
    else:
        shown = quantity(value, hi=hi, scale=scale, exact=unit == "number")
    if hi:
        if qualifier == "more than":
            return f"{shown} से अधिक"
        qualifier = {"approximately": "लगभग", "at least": "कम से कम", "provisional": "अनंतिम"}.get(qualifier, qualifier)
    return f"{qualifier} {shown}" if qualifier else shown


def _statement(d, hi, scale):
    period, shown = _period_label(d), _shown(d, hi, scale)
    if d["series"] == "moca_international_carried":
        return (
            f"{period} में भारतीय और विदेशी अनुसूचित एयरलाइनों ने भारत आने-जाने वाले **{shown} अंतरराष्ट्रीय यात्रियों** को यात्रा कराई [1]। "
            "इसमें भारत आने और भारत से जाने वाले दोनों यात्री शामिल हैं।"
            if hi else
            f"During {period}, scheduled Indian and foreign airlines carried **{shown} international passengers** "
            "on routes to and from India [1]. The figure includes both directions."
        )
    if d["series"] == "moca_domestic_carried":
        return (f"{period} में अनुसूचित घरेलू एयरलाइनों ने **{shown} यात्रियों** को यात्रा कराई [1]।" if hi else
                f"During {period}, scheduled domestic airlines in India carried **{shown} passengers** [1].")
    label = METRICS[d["metric"]][int(hi)]
    scope = {"domestic": "घरेलू" if hi else "domestic", "international": "अंतरराष्ट्रीय" if hi else "international"}.get(d["scope"], "")
    subject = " · ".join(filter(None, (scope, d["airport"] or d["airline"])))
    description = f"{label} ({subject})" if subject else label
    if d["period_type"] in ("as_of", "reported_year", "reported_month"):
        when = f"{period} तक" if hi else f"As of {period}"
    else:
        when = f"{period} में" if hi else f"In {period}"
    return (f"{when} {description} का आधिकारिक आंकड़ा **{shown}** था [1]।" if hi else
            f"{when}, the official figure for {description.lower() if not subject else description} was **{shown}** [1].") + f"\n\n{d['definition']}"


def _published(db, record_type, metric=None):
    with db.session() as session:
        published = session.scalar(select(KnowledgePublication.record_ids).where(KnowledgePublication.status == "active"))
        if not published:
            return []
        today = india_today().isoformat()
        query = select(OfficialRecord).where(
            OfficialRecord.id.in_(published), OfficialRecord.status == "verified", OfficialRecord.source_kind == record_type,
            (OfficialRecord.expires_on.is_(None) | (OfficialRecord.expires_on >= today)),
            (OfficialRecord.effective_from.is_(None) | (OfficialRecord.effective_from <= today)),
        )
        if metric:
            query = query.where(OfficialRecord.media["observation"]["metric"].as_string() == metric)
        return list(session.scalars(query.order_by(OfficialRecord.id)))


def _select(query, rows):
    all_matches = [(r, r.media["observation"]) for r in rows if r.media and "observation" in r.media]
    if query.metric in ("dy_airports", "dy_planned_airports"):
        # The PIB coverage snapshot can refer specifically to domestic airports.
        return [(r, d) for r, d in all_matches if d["metric"] == query.metric
                and (query.scope is None or d["scope"] == query.scope)]
    filtered = [(r, d) for r, d in all_matches if d["metric"] == query.metric and d["scope"] == (query.scope or "combined")
                and d["airport"] == query.airport and d["airline"] == query.airline]
    if query.metric == "market_share" and not query.airline:
        filtered = [(r, d) for r, d in all_matches if d["metric"] == "market_share" and d["scope"] == "domestic"]
    return filtered


def _closest(query, series):
    if not query.end:
        return max(series, key=lambda x: x[1]["period_end"])
    def date_key(value):
        return date.fromisoformat((value + "-01-01")[:10] if len(value) == 4 else value + "-01" if len(value) == 7 else value)

    return min(series, key=lambda x: abs((date_key(x[1]["period_end"]) - date_key(query.end)).days))


def answer(db, query: Query, question: str, locale: str) -> tuple[str, list[Source]] | None:
    hi = locale == "hi"
    scale = requested_scale(question)
    if query.metric == "initiative":
        rows = _published(db, "aviation_info")
        wanted = {"regional": "regional", "udan": "regional", "उड़ान": "regional", "legislation": "legislation",
                  "licensing": "licensing", "sustainab": "sustainable"}
        topic = next((v for k, v in wanted.items() if k in question.casefold()), None)
        rows = [r for r in rows if topic is None or topic in r.title.casefold()][:4]
        if not rows:
            return None
        text = "\n\n".join(f"**{row.title}** — {row.body} [{i}]" for i, row in enumerate(rows, 1))
        return text, [_source(i, r) for i, r in enumerate(rows, 1)]
    rows = _published(db, STAT, query.metric)
    if query.ranking:
        return _ranking(query, rows, hi, scale)
    series = _select(query, rows)
    if not series:
        return None
    if query.period_type:
        series = [item for item in series if item[1]["period_type"] == query.period_type]
        if not series:
            return None
    elif query.metric in ("passengers_carried", "airport_throughput", "aircraft_movements"):
        preferred = ("month", "fy", "cy", "day") if query.airport else ("fy", "cy", "month", "day")
        for kind in preferred:
            if matching := [x for x in series if x[1]["period_type"] == kind]:
                series = matching
                break
    exact = [(r, d) for r, d in series if query.end is None or (d["period_start"], d["period_end"]) == (query.start, query.end)
             or (query.period_type is None and d["period_end"][:4] == query.end[:4])]
    missing = not exact
    row, d = _closest(query, exact or series)
    # Multiple sources can report comparable series with incompatible definitions or inconsistent values.
    same = [(r, data) for r, data in exact if data["period_end"] == d["period_end"]]
    if query.metric == "market_share" and not query.airline:
        shares = sorted(same or [(r, data) for r, data in series if data["period_end"] == d["period_end"]],
                        key=lambda item: Decimal(item[1]["value"]), reverse=True)
        lead = "घरेलू एयरलाइन बाज़ार हिस्सेदारी" if hi else "Domestic airline market share"
        if missing:
            lead = ("मांगी गई अवधि का आंकड़ा उपलब्ध नहीं है। " if hi else "The requested period is unavailable. ") + lead
        return (f"**{lead}** · {_period_label(d)} [1]\n\n" + "\n".join(
            f"- {item['airline']}: {_shown(item, hi, scale)}" for _, item in shares), [_source(1, row)])
    conflicts = {(x["series"], x["value"], x["qualifier"]) for _, x in same}
    if len(conflicts) > 1:
        lead = "सरकारी स्रोत अलग आंकड़े या परिभाषाएँ देते हैं।" if hi else "Official sources report differing figures or definitions."
        same = same[:5]
        return (lead + "\n\n" + "\n".join(f"- {_shown(x, hi, scale)} · {_period_label(x)} · {x['definition']} [{i}]"
                                             for i, (_, x) in enumerate(same, 1)),
                [_source(i, r) for i, (r, _) in enumerate(same, 1)])
    prefix = "मांगी गई अवधि का प्रकाशित आंकड़ा उपलब्ध नहीं है। निकटतम उपलब्ध अवधि" if hi else "No approved figure is available for the requested period. Closest available period"
    intro = (prefix + f" {_period_label(d)}.\n\n") if missing else ""
    answer_text = intro + _statement(d, hi, scale)
    if query.end is None:
        answer_text += "\n\nयह नवीनतम अनुमोदित रिपोर्टिंग अवधि है।" if hi else "\n\nThis is the latest approved reporting period for this series."
    if query.growth and not missing:
        compare_start, compare_end = query.comparison or (_shift(d["period_start"], -query.years), _shift(d["period_end"], -query.years))
        prior = [item for item in series if item[1]["series"] == d["series"] and item[1]["period_type"] == d["period_type"]
                 and (item[1]["period_start"], item[1]["period_end"]) == (compare_start, compare_end)]
        if len(prior) == 1 and not d["qualifier"] and not prior[0][1]["qualifier"]:
            earlier, old = prior[0]
            old_value = Decimal(old["value"])
            delta = Decimal(d["value"]) - old_value
            pct = (delta * 100 / old_value).quantize(Decimal("0.01")) if old_value else None
            label = "तुलना" if hi else "Comparison"
            if d["unit"] == "%":
                change = f"{'+' if delta > 0 else ''}{plain(delta)} {'प्रतिशत अंक' if hi else 'percentage points'}"
            else:
                unit = {"passengers": "यात्री", "passenger movements": "यात्री आवागमन"}.get(d["unit"], d["unit"]) if hi else d["unit"]
                signed = "+" if delta > 0 else ""
                amount = quantity(delta, hi=hi, scale=scale, exact=d["reported_unit"] == "number")
                change = f"{signed}{amount} {unit}" + (f" ({pct:+f}%)" if pct is not None else "")
            return (answer_text + f"\n\n{label} — {_period_label(old)}: {_shown(old, hi, scale)} [2]. {change}.",
                    [_source(1, row), _source(2, earlier)])
        answer_text += "\n\nतुलना के लिए समान परिभाषा वाला आंकड़ा उपलब्ध नहीं है।" if hi else (
            "\n\nA comparable prior observation with exact, unqualified values is unavailable.")
    return answer_text, [_source(1, row)]


def _ranking(query, rows, hi, scale):
    found = {}
    for row in rows:
        d = (row.media or {}).get("observation", {})
        if d.get("metric") == "airport_throughput" and d.get("airport") and d["period_type"] == (query.period_type or "month"):
            if not query.end or query.end == d["period_end"]:
                found.setdefault((d["period_end"], d["series"], d["airport"], row.url), {})[d["scope"]] = row, d
    if not found:
        return None
    latest = max(key[0] for key in found)
    needed = {query.scope} if query.scope and query.scope != "combined" else {"domestic", "international"}
    scored = [(sum(Decimal(parts[scope][1]["value"]) for scope in needed), key[2], parts)
              for key, parts in found.items() if key[0] == latest and needed <= parts.keys()]
    if not scored:
        return None
    value, airport, parts = max(scored, key=lambda item: item[0])
    picked = [parts[scope] for scope in sorted(needed)]
    source = picked[0][0]
    lead = "प्रकाशित तालिका में तुलना किए गए हवाई अड्डों में" if hi else "Among the individual airports compared in the published table"
    return (f"{lead}, **{airport}** — **{quantity(value, hi=hi, scale=scale, exact=True)}** {'यात्री आवागमन' if hi else 'passenger movements'} "
            f"({_period_label(picked[0][1])}) [1].", [_source(1, source)])
