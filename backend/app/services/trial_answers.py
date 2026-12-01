"""Fixed bilingual wording around exact document matches (flight list, closed trial window).

No model is involved, so every provider returns the same facts. Flights, airports and dates come from
the indexed primary document; a condition is shown only if the document still states it.
"""

from __future__ import annotations

from datetime import date

from app.rag.retriever import RetrievedChunk, Retriever
from app.rag.routes import AIRLINES, AIRPORTS, Route, RouteVerdict
from app.rag.tiers import Facet

_HI_MONTHS = "जनवरी फ़रवरी मार्च अप्रैल मई जून जुलाई अगस्त सितंबर अक्टूबर नवंबर दिसंबर".split()


def day(iso: str, locale: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d.day} {_HI_MONTHS[d.month - 1]} {d.year}" if locale == "hi" else f"{d.day} {d:%B} {d.year}"


def ended_note(ends: str, locale: str) -> str:
    return (f"दस्तावेज़ के अनुसार ट्रायल {day(ends, locale)} को समाप्त हो गया। इसे आगे बढ़ाने या इसकी जगह नई सुविधा शुरू होने की "
            "कोई सत्यापित जानकारी मेरे पास नहीं है। यात्रा से पहले अपनी एयरलाइन और आधिकारिक डिजी यात्रा वेबसाइट से पुष्टि करें।"
            if locale == "hi" else
            f"The documented trial ended on {day(ends, locale)}. I don't have verified information about an extension or a "
            "replacement. Check with your airline and the official Digi Yatra website before you travel.")


def after_note(ends: str, locale: str) -> str:
    return (f"दस्तावेज़ में ट्रायल की अवधि {day(ends, locale)} तक है। उसके बाद की उपलब्धता या अवधि बढ़ने की कोई सत्यापित जानकारी मेरे पास नहीं है।"
            if locale == "hi" else
            f"The documented trial period runs until {day(ends, locale)}. I don't have verified information about "
            "an extension or availability after that date.")


def history_note(starts: str, ends: str, locale: str) -> str:
    return (f"यह ट्रायल {day(starts, locale)} से {day(ends, locale)} तक था और अब समाप्त हो चुका है। नीचे दी गई जानकारी उसी अवधि की है।"
            if locale == "hi" else
            f"This trial ran from {day(starts, locale)} to {day(ends, locale)} and has ended. The details below apply to that period.")


def _place(code: str, locale: str) -> str:
    return f"{AIRPORTS[code][1 if locale == 'hi' else 0]} ({code})"


def _airline(code: str | None, locale: str) -> str:
    if code is None:
        return "यह एयरलाइन" if locale == "hi" else "this airline"
    return AIRLINES[code][1 if locale == "hi" else 0]


def _row(r: Route, locale: str) -> str:
    hi = locale == "hi"
    if r.flight is None or r.destination is None:
        return (f"- {_airline(r.airline, locale)}: {_place(r.origin, locale)} से सभी सीधी अंतरराष्ट्रीय उड़ानें" if hi else
                f"- {_airline(r.airline, locale)}: all direct international flights from {_place(r.origin, locale)}")
    return (f"- {_airline(r.airline, locale)} {r.label}: {_place(r.origin, locale)} से {_place(r.destination, locale)}" if hi else
            f"- {_airline(r.airline, locale)} {r.label}: {_place(r.origin, locale)} to {_place(r.destination, locale)}")


def _verdict(v: RouteVerdict, facet: Facet, locale: str, past: bool) -> tuple[str, list[Route]]:
    hi = locale == "hi"
    number = f"{v.flight[0] or ''} {v.flight[1]}".strip() if v.flight else ""
    subject = f"{_airline(v.flight[0], locale)} {number}" if v.flight and v.flight[0] else (
        (f"उड़ान {number}" if hi else f"Flight {number}") if v.flight else "")
    yes, no = ("", "") if past else (("हाँ। ", "नहीं। ") if hi else ("Yes. ", "No. "))
    if v.kind == "transit":
        return (no + ("ट्रांज़िट या ट्रांसफ़र यात्राएँ ट्रायल में शामिल नहीं हैं। केवल सूचीबद्ध सीधी अंतरराष्ट्रीय प्रस्थान उड़ानें शामिल हैं।" if hi else
                      "Transit and transfer journeys are not eligible. The trial covers only listed direct international departures.")), []
    if v.kind == "arrival":
        return (no + ("भारत आने वाली उड़ानें ट्रायल में शामिल नहीं हैं। यह केवल भारत से पात्र अंतरराष्ट्रीय प्रस्थान के लिए है।" if hi else
                      "Arrivals are not part of the trial. It covers only eligible international departures from India.")), []
    if v.kind == "airline":
        return (no + (f"{_airline(v.airline, locale)} दस्तावेज़ की भाग लेने वाली एयरलाइनों में नहीं है।" if hi else
                      f"{_airline(v.airline, locale)} is not one of the airlines on the documented list.")), []
    if v.kind == "origin":
        place = _place(v.origin, locale) if v.origin else ("यह हवाई अड्डा" if hi else "This airport")
        return (no + (f"{place} दस्तावेज़ के प्रस्थान हवाई अड्डों में नहीं है।" if hi else
                      f"{place} is not one of the documented departure airports.")), []
    if v.kind == "mismatch":
        r = v.rows[0]
        return (no + (f"{_airline(r.airline, locale)} {r.label} दस्तावेज़ की सूची में केवल इस रूट के लिए है:" if hi else
                      f"{_airline(r.airline, locale)} {r.label} is listed only for this route, which differs from the one you gave:")), v.rows
    if v.kind == "details":
        if v.rows:  # an airline listed for every flight, but only from certain airports
            return ((f"यह प्रस्थान हवाई अड्डे पर निर्भर है। {subject} के लिए दस्तावेज़ की सूची में केवल ये शामिल हैं:" if hi else
                     f"It depends on the departure airport. For {subject}, the documented list covers only:"), v.rows)
        return (("सूची में जाँचने के लिए एयरलाइन, उड़ान संख्या, प्रस्थान हवाई अड्डा और गंतव्य बताएँ। पीएनआर या पासपोर्ट नंबर साझा न करें।" if hi else
                 "To check the documented list, tell me the airline, flight number, departure airport and destination. "
                 "Don't share your PNR or passport number."), [])
    if v.kind == "not_listed":
        if facet.route.domestic:
            return (no + ("यह घरेलू यात्रा है। ट्रायल केवल भारत से पात्र सीधी अंतरराष्ट्रीय उड़ानों के लिए है।" if hi else
                          "This is a domestic journey. The trial covers only listed direct international flights from India.")), []
        if v.flight:
            lead = (f"{subject} दस्तावेज़ में दी गई ट्रायल सूची में नहीं है।" if hi else f"{subject} is not on the documented trial list.")
        elif v.airline:
            lead = (f"{_airline(v.airline, locale)} की यह यात्रा दस्तावेज़ की सूची में नहीं है।" if hi else
                    f"That journey on {_airline(v.airline, locale)} is not on the documented trial list.")
        else:
            lead = "यह यात्रा दस्तावेज़ की सूची में नहीं है।" if hi else "That journey is not on the documented trial list."
        if v.rows:
            lead += (" इस एयरलाइन के लिए सूची में ये हैं:" if hi else " For this airline, the list covers:")
        return no + lead, v.rows
    blanket = [r for r in v.rows if r.flight is None]
    if v.kind == "listed" and v.flight and not blanket:
        return (yes + (f"{subject} दस्तावेज़ की ट्रायल सूची में है:" if hi else f"{subject} is on the documented trial list:")), v.rows
    if v.kind == "listed" and v.flight:
        return ((f"{subject} शामिल है, बशर्ते यह सीधी अंतरराष्ट्रीय उड़ान हो। दस्तावेज़ की सूची:" if hi else
                 f"{subject} is covered only if it is a direct international flight. The documented list says:"), v.rows)
    if facet.route.every and any(r.flight for r in v.rows):
        return (no + ("सभी उड़ानें शामिल नहीं हैं। दस्तावेज़ की सूची में केवल ये हैं:" if hi else
                      "Not every flight is eligible. The documented list covers only:")), v.rows
    if facet.route.every and blanket and not facet.route.origins:
        return (no + ("हर हवाई अड्डे से नहीं। दस्तावेज़ की सूची में केवल ये हैं:" if hi else
                      "Not from every airport. The documented list covers only:")), v.rows
    return (("दस्तावेज़ की ट्रायल सूची में ये उड़ानें हैं:" if hi else "The documented trial list covers:"), v.rows)


def route_answer(r: Retriever, facet: Facet, locale: str, *, active: bool) -> tuple[str, list[RetrievedChunk]] | None:
    """A complete cited answer to a question that only asks whether flights are on the list."""
    p = r.primary
    if p is None or p.routes is None or p.route_parent is None or not p.starts or not p.ends:
        return None
    hi = locale == "hi"
    sources = [r.record_hit(p.route_parent)]
    parts: list[str] = [] if active else [history_note(p.starts, p.ends, locale)]
    seen: set[str] = set()
    verdicts = p.routes.match(facet.route)
    asks_details = all(v.kind == "details" and not v.rows for v in verdicts)
    if all(v.kind == "arrival" for v in verdicts):  # cite the record that actually limits the direction
        if scope := p.find("only for eligible international departure"):
            sources = [r.record_hit(scope)]
    for v in verdicts:
        lead, rows = _verdict(v, facet, locale, past=not active)
        lines = [_row(x, locale) for x in rows if x.text not in seen]
        seen |= {x.text for x in rows}
        mark = lead if asks_details or lead.endswith(":") else f"{lead.rstrip('.।')} [1]{'।' if hi else '.'}"
        parts.append("\n".join([mark, *(f"{line} [1]" for line in lines)]))
    if active and not asks_details and any(v.kind in ("listed", "list", "details") for v in verdicts):
        if who := p.find("indian citizen", "chip-enabled epassport", "credential"):
            sources.append(r.record_hit(who))
            parts.append("आपका भारतीय नागरिक होना, चिप वाला वैध ई-पासपोर्ट होना और ऐप में ई-पासपोर्ट क्रेडेंशियल बनाना भी ज़रूरी है [2]।" if hi else
                         "You must also be an Indian citizen with a valid chip-enabled ePassport and an ePassport credential in the app [2].")
        if gate := p.find("do not assume boarding-gate availability"):
            sources.append(r.record_hit(gate))
            n = len(sources)
            parts.append(f"टर्मिनल प्रवेश पर सुविधा मिलने का मतलब यह नहीं कि बोर्डिंग गेट पर भी मिलेगी [{n}]।" if hi else
                         f"Availability at terminal entry doesn't mean it will be available at the boarding gate [{n}].")
    if active and not asks_details:
        parts.append(
            f"यह {day(p.published, locale)} की सूची है और {day(p.starts, locale)} से {day(p.ends, locale)} तक के ट्रायल के लिए है। "
            "यह उड़ान की मौजूदा स्थिति नहीं बताती; अपनी एयरलाइन से पुष्टि करें।" if hi else
            f"This is the list dated {day(p.published, locale)}, for the trial from {day(p.starts, locale)} to "
            f"{day(p.ends, locale)}. It doesn't show live flight status, so confirm with your airline.")
    elif not active:
        parts.append(ended_note(p.ends, locale))
    return "\n\n".join(parts), [] if asks_details else sources
