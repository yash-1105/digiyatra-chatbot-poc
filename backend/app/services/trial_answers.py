"""Fixed bilingual wording around exact document matches (flight list, closed trial window).

No model is involved, so every provider returns the same facts. Flights, airports and dates come from
the indexed primary document; a condition is shown only if the document still states it.
"""

from __future__ import annotations

from datetime import date

from app.rag.credentials import CredentialQuestion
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
    if v.kind == "details" and v.rows and not v.flight:
        return (("यह आपकी उड़ान पर निर्भर है। जाँचने के लिए उड़ान संख्या और गंतव्य बताएँ। पीएनआर या पासपोर्ट नंबर साझा न करें। सूची में ये शामिल हैं:" if hi else
                 "It depends on your exact flight. Tell me the flight number and destination so I can check, but don't share your "
                 "PNR or passport number. The documented list covers only:"), v.rows)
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


def credential_answer(r: Retriever, questions: list[CredentialQuestion], locale: str) -> tuple[str, list[RetrievedChunk]] | None:
    """Fixed, cited answer to questions that only ask which credential is accepted. No model is involved, so
    every provider gives the same domestic and international rules. None if a needed rule is not documented."""
    hi, p, rule = locale == "hi", r.primary, r.domestic_credentials()
    if p is None or rule is None or not questions or not all(q.pure for q in questions):
        return None
    trial, who = p.trial_credential_rule, p.find("indian citizen", "chip-enabled epassport", "credential")
    physical = p.find("physical epassport", "mandatory")
    regular = p.find("epassport-based vc is required", "regular international travel process")
    if any(q.kind != "domestic" or q.subject == "epassport" for q in questions) and not (trial and who and physical and p.starts and p.ends):
        return None
    sources: list[RetrievedChunk] = []

    def cite(hit: RetrievedChunk) -> str:
        if hit.chunk_id not in {s.chunk_id for s in sources}:
            sources.append(hit)
        return f"[{[s.chunk_id for s in sources].index(hit.chunk_id) + 1}]"

    parts: list[str] = []

    def add(english: str, hindi: str) -> None:
        text = hindi if hi else english
        if text not in parts:
            parts.append(text)

    open_ = r.window_open()
    for q in questions:
        if q.kind != "international":
            n = cite(rule)
            if q.subject == "epassport" and p.domestic_rule is not None:
                m = cite(r.record_hit(p.domestic_rule))
                if open_:
                    add(f"No. During the trial, the ePassport credential is only for eligible international journeys {m}.",
                        f"नहीं। ट्रायल के दौरान ई-पासपोर्ट क्रेडेंशियल केवल पात्र अंतरराष्ट्रीय यात्राओं के लिए है {m}।")
                else:
                    add(f"{ended_note(p.ends, locale)} During the trial, the ePassport credential was only for eligible "
                        f"international journeys {m}.",
                        f"{ended_note(p.ends, locale)} ट्रायल के दौरान ई-पासपोर्ट क्रेडेंशियल केवल पात्र अंतरराष्ट्रीय यात्राओं के लिए था {m}।")
            elif q.subject == "aadhaar" and q.missing:
                add("Yes, for domestic journeys you can use a supported Driving Licence credential instead of Aadhaar. "
                    "You still need to complete the app's registration and verification steps.",
                    "हाँ, घरेलू यात्रा के लिए आधार की जगह समर्थित ड्राइविंग लाइसेंस क्रेडेंशियल इस्तेमाल कर सकते हैं। "
                    "ऐप में पंजीकरण और सत्यापन के चरण पूरे करने होंगे।")
            elif q.subject == "aadhaar":
                add("Aadhaar is supported for domestic journeys, but it isn't the only option.",
                    "घरेलू यात्रा के लिए आधार मान्य है, लेकिन यह अकेला विकल्प नहीं है।")
            elif q.subject == "licence" and q.missing:
                add("For domestic journeys, you can use Aadhaar instead of a Driving Licence.",
                    "घरेलू यात्रा के लिए ड्राइविंग लाइसेंस की जगह आधार इस्तेमाल कर सकते हैं।")
            elif q.subject == "licence" and not q.details:
                add("Yes, Driving Licence is accepted for domestic journeys. You still need to complete the app's "
                    "registration and verification steps.",
                    "हाँ, घरेलू यात्रा के लिए ड्राइविंग लाइसेंस मान्य है। ऐप में पंजीकरण और सत्यापन के चरण पूरे करने होंगे।")
            elif q.subject == "other":
                add("I don't have verified information that this ID is accepted.",
                    "यह पहचान पत्र मान्य है या नहीं, इसकी सत्यापित जानकारी मेरे पास नहीं है।")
            add(f"Supported credentials for domestic journeys: Aadhaar and Driving Licence {n}.",
                f"घरेलू यात्रा के लिए समर्थित क्रेडेंशियल: आधार और ड्राइविंग लाइसेंस {n}।")
            if q.details:
                add("I don't have verified information about which types or formats of licence are accepted. Check in the Digi Yatra app.",
                    "किस प्रकार या प्रारूप का लाइसेंस मान्य है, इसकी सत्यापित जानकारी मेरे पास नहीं है। डिजी यात्रा ऐप में जाँचें।")
        if q.kind == "domestic":
            continue
        assert trial and who and physical and p.starts and p.ends
        if not open_:
            t, w = cite(r.record_hit(trial)), cite(r.record_hit(who))
            add(f"International trial: {ended_note(p.ends, locale)}", f"अंतरराष्ट्रीय ट्रायल: {ended_note(p.ends, locale)}")
            add(f"During the trial, passengers needed a chip-enabled Indian ePassport and an ePassport credential {w}. "
                f"Aadhaar and Driving Licence credentials were not used {t}.",
                f"ट्रायल के दौरान भारतीय यात्री के पास चिप वाला ई-पासपोर्ट और ई-पासपोर्ट क्रेडेंशियल होना ज़रूरी था {w}। "
                f"आधार और ड्राइविंग लाइसेंस क्रेडेंशियल इस्तेमाल नहीं होते थे {t}।")
            continue
        if q.kind == "international":
            if q.subject == "epassport" and q.missing:
                g = f" {cite(r.record_hit(regular))}" if regular else ""
                # The second statement is made only with its source. The first one follows from the rule cited below.
                add("Without a chip-enabled ePassport, you can't join the international trial."
                    + (f" You can still travel using the regular process{g}." if regular else ""),
                    "चिप वाले ई-पासपोर्ट के बिना अंतरराष्ट्रीय ट्रायल में शामिल नहीं हो सकते।"
                    + (f" सामान्य प्रक्रिया से यात्रा कर सकते हैं{g}।" if regular else ""))
            elif q.subject in ("aadhaar", "licence") and not q.missing:
                add("No, not for the international trial.", "नहीं, अंतरराष्ट्रीय ट्रायल के लिए नहीं।")
        t, w = cite(r.record_hit(trial)), cite(r.record_hit(who))
        add(f"The international trial needs a valid chip-enabled Indian ePassport and an ePassport credential created in the app {w}. "
            f"Aadhaar and Driving Licence credentials can't replace it {t}.",
            f"अंतरराष्ट्रीय ट्रायल के लिए वैध चिप वाला भारतीय ई-पासपोर्ट और ऐप में बना ई-पासपोर्ट क्रेडेंशियल ज़रूरी है {w}। "
            f"आधार या ड्राइविंग लाइसेंस क्रेडेंशियल इसकी जगह नहीं ले सकते {t}।")
        add(f"The trial runs from {day(p.starts, 'en')} to {day(p.ends, 'en')}. The other passenger, airline, route and airport "
            f"conditions also apply. Carry your physical passport {cite(r.record_hit(physical))} and complete the usual "
            "airline, security and immigration checks.",
            f"ट्रायल {day(p.starts, 'hi')} से {day(p.ends, 'hi')} तक है। यात्री, एयरलाइन, रूट और हवाई अड्डे की दूसरी शर्तें भी लागू हैं। "
            f"अपना भौतिक पासपोर्ट साथ रखें {cite(r.record_hit(physical))} और एयरलाइन, सुरक्षा व इमिग्रेशन की सामान्य जाँच पूरी करें।")
    return "\n\n".join(parts), sources
