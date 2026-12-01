"""Exact matching of flights, airlines and airports against the documented trial list.

The eligible rows come ONLY from the indexed primary document (``route_row`` chunks). The dictionaries
below are public geography (IATA codes, spellings): they say nothing about eligibility. Nothing here
is live: a match means "on the documented list", never "operating today".
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace

from app.rag.query import normalize_query

# IATA code: (English name, Hindi name, in India, other spellings). Hindi spellings are normalised to
# English by app.rag.multilingual before matching.
AIRPORTS: dict[str, tuple[str, str, bool, tuple[str, ...]]] = {
    "DEL": ("Delhi", "दिल्ली", True, ("new delhi", "dilli", "indira gandhi international")),
    "BOM": ("Mumbai", "मुंबई", True, ("bombay", "chhatrapati shivaji")),
    "BLR": ("Bengaluru", "बेंगलुरु", True, ("bangalore", "banglore", "bengalore", "kempegowda")),
    "HYD": ("Hyderabad", "हैदराबाद", True, ("hydrabad", "rajiv gandhi international")),
    "MAA": ("Chennai", "चेन्नई", True, ("madras", "chenai")),
    "COK": ("Cochin", "कोच्चि", True, ("kochi", "kochin", "nedumbassery")),
    "ATQ": ("Amritsar", "अमृतसर", True, ("amritsir",)),
    "CCU": ("Kolkata", "कोलकाता", True, ("calcutta",)),
    "AMD": ("Ahmedabad", "अहमदाबाद", True, ()),
    "GOI": ("Goa", "गोवा", True, ("dabolim", "mopa")),
    "PNQ": ("Pune", "पुणे", True, ()),
    "JAI": ("Jaipur", "जयपुर", True, ()),
    "LKO": ("Lucknow", "लखनऊ", True, ()),
    "TRV": ("Thiruvananthapuram", "तिरुवनंतपुरम", True, ("trivandrum",)),
    "CCJ": ("Kozhikode", "कोझिकोड", True, ("calicut",)),
    "CNN": ("Kannur", "कन्नूर", True, ()),
    "GAU": ("Guwahati", "गुवाहाटी", True, ()),
    "VNS": ("Varanasi", "वाराणसी", True, ()),
    "IXC": ("Chandigarh", "चंडीगढ़", True, ()),
    "PAT": ("Patna", "पटना", True, ()),
    "TRZ": ("Tiruchirappalli", "तिरुचिरापल्ली", True, ("trichy",)),
    "NMI": ("Navi Mumbai", "नवी मुंबई", True, ()),
    "NAG": ("Nagpur", "नागपुर", True, ()),
    "IDR": ("Indore", "इंदौर", True, ()),
    "BHO": ("Bhopal", "भोपाल", True, ()),
    "BBI": ("Bhubaneswar", "भुवनेश्वर", True, ()),
    "RPR": ("Raipur", "रायपुर", True, ()),
    "IXR": ("Ranchi", "रांची", True, ()),
    "SXR": ("Srinagar", "श्रीनगर", True, ()),
    "IXJ": ("Jammu", "जम्मू", True, ()),
    "IXL": ("Leh", "लेह", True, ()),
    "DED": ("Dehradun", "देहरादून", True, ()),
    "VTZ": ("Visakhapatnam", "विशाखापत्तनम", True, ()),
    "VGA": ("Vijayawada", "विजयवाड़ा", True, ()),
    "TIR": ("Tirupati", "तिरुपति", True, ()),
    "CJB": ("Coimbatore", "कोयंबटूर", True, ()),
    "IXM": ("Madurai", "मदुरै", True, ()),
    "IXE": ("Mangaluru", "मंगलुरु", True, ()),
    "HBX": ("Hubballi", "हुबली", True, ()),
    "STV": ("Surat", "सूरत", True, ()),
    "BDQ": ("Vadodara", "वडोदरा", True, ()),
    "RAJ": ("Rajkot", "राजकोट", True, ()),
    "UDR": ("Udaipur", "उदयपुर", True, ()),
    "JDH": ("Jodhpur", "जोधपुर", True, ()),
    "AGR": ("Agra", "आगरा", True, ()),
    "GAY": ("Gaya", "गया", True, ()),
    "IXB": ("Bagdogra", "बागडोगरा", True, ()),
    "IMF": ("Imphal", "इंफाल", True, ()),
    "IXA": ("Agartala", "अगरतला", True, ()),
    "DIB": ("Dibrugarh", "डिब्रूगढ़", True, ()),
    "SHL": ("Shillong", "शिलांग", True, ()),
    "AJL": ("Aizawl", "आइजोल", True, ()),
    "DMU": ("Dimapur", "दीमापुर", True, ()),
    "IXZ": ("Port Blair", "पोर्ट ब्लेयर", True, ()),
    "JLR": ("Jabalpur", "जबलपुर", True, ()),
    "GWL": ("Gwalior", "ग्वालियर", True, ()),
    "KNU": ("Kanpur", "कानपुर", True, ()),
    "GOP": ("Gorakhpur", "गोरखपुर", True, ()),
    "IXD": ("Prayagraj", "प्रयागराज", True, ()),
    "AYJ": ("Ayodhya", "अयोध्या", True, ()),
    "SAG": ("Shirdi", "शिरडी", True, ()),
    "ISK": ("Nashik", "नासिक", True, ()),
    "IXU": ("Aurangabad", "औरंगाबाद", True, ()),
    "KLH": ("Kolhapur", "कोल्हापुर", True, ()),
    "DHM": ("Dharamshala", "धर्मशाला", True, ()),
    "KUU": ("Kullu", "कुल्लू", True, ()),
    "CMB": ("Colombo", "कोलंबो", False, ("sri lanka",)),
    "DXB": ("Dubai", "दुबई", False, ()),
    "MLE": ("Malé", "माले", False, ("maldives",)),
    "KUL": ("Kuala Lumpur", "कुआलालंपुर", False, ("kualalumpur", "malaysia")),
    "SHJ": ("Sharjah", "शारजाह", False, ("sharja",)),
    "BKK": ("Bangkok", "बैंकॉक", False, ("suvarnabhumi",)),
    "HKT": ("Phuket", "फुकेत", False, ("phuket island", "fuket", "puket")),
    "DOH": ("Doha", "दोहा", False, ("qatar",)),
    "KWI": ("Kuwait City", "कुवैत सिटी", False, ("kuwait",)),
    "AUH": ("Abu Dhabi", "अबू धाबी", False, ()),
    "SIN": ("Singapore", "सिंगापुर", False, ()),
    "LHR": ("London", "लंदन", False, ("heathrow",)),
    "JFK": ("New York", "न्यूयॉर्क", False, ()),
    "SFO": ("San Francisco", "सैन फ़्रांसिस्को", False, ()),
    "ORD": ("Chicago", "शिकागो", False, ()),
    "YYZ": ("Toronto", "टोरंटो", False, ()),
    "YVR": ("Vancouver", "वैंकूवर", False, ()),
    "FRA": ("Frankfurt", "फ़्रैंकफ़र्ट", False, ()),
    "CDG": ("Paris", "पेरिस", False, ()),
    "AMS": ("Amsterdam", "एम्स्टर्डम", False, ()),
    "MEL": ("Melbourne", "मेलबर्न", False, ()),
    "SYD": ("Sydney", "सिडनी", False, ()),
    "HKG": ("Hong Kong", "हांगकांग", False, ("hongkong",)),
    "NRT": ("Tokyo", "टोक्यो", False, ()),
    "KTM": ("Kathmandu", "काठमांडू", False, ("nepal",)),
    "DAC": ("Dhaka", "ढाका", False, ()),
    "MCT": ("Muscat", "मस्कट", False, ("oman",)),
    "BAH": ("Bahrain", "बहरीन", False, ()),
    "RUH": ("Riyadh", "रियाद", False, ()),
    "JED": ("Jeddah", "जेद्दा", False, ()),
    "IST": ("Istanbul", "इस्तांबुल", False, ()),
    "DPS": ("Bali", "बाली", False, ("denpasar",)),
    "SGN": ("Ho Chi Minh City", "हो ची मिन्ह सिटी", False, ("ho chi minh",)),
    "HAN": ("Hanoi", "हनोई", False, ()),
    "MRU": ("Mauritius", "मॉरीशस", False, ()),
}
COUNTRIES = {"thailand": ("BKK", "HKT"), "uae": ("DXB", "SHJ", "AUH")}
AIRLINES: dict[str, tuple[str, str, str]] = {  # code: (name, Hindi name, spelling pattern)
    "IX": ("Air India Express", "एयर इंडिया एक्सप्रेस", r"air india express"),
    "AI": ("Air India", "एयर इंडिया", r"air ?india"),
    "6E": ("IndiGo", "इंडिगो", r"indi ?go|6e"),
    "QP": ("Akasa Air", "अकासा एयर", r"akasa(?: air)?"),
    "SG": ("SpiceJet", "स्पाइसजेट", r"spice ?jet"),
    "UK": ("Vistara", "विस्तारा", r"vistara"),
    "EK": ("Emirates", "एमिरेट्स", r"(?<!arab )emirates"),
    "QR": ("Qatar Airways", "क़तर एयरवेज़", r"qatar airways"),
    "EY": ("Etihad", "एतिहाद", r"etihad(?: airways)?"),
    "SQ": ("Singapore Airlines", "सिंगापुर एयरलाइंस", r"singapore airlines?"),
    "TG": ("Thai Airways", "थाई एयरवेज़", r"thai airways"),
    "LH": ("Lufthansa", "लुफ्थांसा", r"lufthansa"),
    "BA": ("British Airways", "ब्रिटिश एयरवेज़", r"british airways"),
    "UL": ("SriLankan Airlines", "श्रीलंकन एयरलाइंस", r"sri ?lankan(?: airlines?)?"),
    "MH": ("Malaysia Airlines", "मलेशिया एयरलाइंस", r"malaysia airlines?"),
    "G9": ("Air Arabia", "एयर अरेबिया", r"air arabia"),
    "FZ": ("flydubai", "फ़्लाईदुबई", r"fly ?dubai"),
    "WY": ("Oman Air", "ओमान एयर", r"oman air"),
    "GF": ("Gulf Air", "गल्फ़ एयर", r"gulf air"),
    "KU": ("Kuwait Airways", "कुवैत एयरवेज़", r"kuwait airways"),
    "AK": ("AirAsia", "एयरएशिया", r"air ?asia"),
}
_CODE_OF = {name.lower(): code for code, (name, _, _) in AIRLINES.items()}

_PLACES: dict[str, frozenset[str]] = {alias: frozenset({code})
                                      for code, (name, hindi, _, more) in AIRPORTS.items()
                                      for alias in (name.lower(), hindi, *more) if hindi != "गया" or alias != hindi}
_PLACES |= {name: frozenset(codes) for name, codes in COUNTRIES.items()}
_PLACE = re.compile(r"(?<![\w])(" + "|".join(re.escape(p) for p in sorted(_PLACES, key=len, reverse=True)) + r")(?![\w])")
# "Male" is also an English word: only a destination position counts ("to Male", not "male passengers").
_MALE = re.compile(r"(?:(?<=\bto )|(?<=\bfrom )|(?<=\bse ))male\b(?!\s+(?:passengers?|child\w*|travell?ers?|adults?|persons?))|\bmale(?= (?:maldives|ke liye|flight))")

_FLIGHT = re.compile(r"(?<![\w])(6 e|" + "|".join(c.lower() for c in AIRLINES) + r")[\s-]*0*(\d{3,4})(?![\w])")
_TRIAL_WORD = re.compile(r"\b(?:trials?|dy-?ipt|e?-?passports?|international)\b")
_BARE_FLIGHT = re.compile(r"\b(?:flights?(?: (?:number|no\.?|num))?|indi ?go(?: flight)?|air ?india(?: flight)?)\s*#?\s*(\d{3,4})(?![\w])")
_YEAR = re.compile(r"20[2-3]\d")
_ORIGIN_BEFORE = re.compile(r"\b(?:from|depart\w*(?: from)?|leav\w*|out of|ex|at|in)\s+(?:the\s+)?$")
_ORIGIN_AFTER = re.compile(r"\s*(?:\([a-z]{3}\)\s*)?(?:airport\s*)?(?:(?:se|to)\b|से(?:\s|$)|→|->|–|-(?=\s*[a-z]))")
_DEST_BEFORE = re.compile(r"(?:\b(?:to|into|towards|for|reach)|→|->|–|-)\s*(?:the\s+)?$")
_DEST_AFTER = re.compile(r"\s*(?:airport\s*)?(?:ke liye|के लिए|jaa?n[ea]|jaa?|जा\w*|tak\b|तक)")
_VIA_BEFORE = re.compile(r"\b(?:via|through|(?:connecting|layover|stopover|transit|change planes|stop)\s+(?:in|at|via|through))\s+$")
TRANSIT = re.compile(r"\b(?:transits?|(?<!data )transfers?|(?<!internet )connecting|layovers?|stopovers?|via|one[- ]stop|chang(?:e|es|ing) (?:of )?(?:planes?|flights?|aircraft))\b")
ARRIVAL = re.compile(r"\b(?:arrivals?|arriving|inbound|return(?:ing)? (?:flight|journey|trip)|coming back|flying back|landing in india|when (?:we|i) land)\b")
# A direction followed by a word that is not a known place ("Delhi to Nowhereville", "Delhi se Nowhereville ...").
_TO_WORD = re.compile(r"\bto\s+([a-z]{3,})\b")
_FROM_WORD = re.compile(r"(?:\bse\b|से)\s+([a-z]{3,}|[\u0900-\u0963\u0971-\u097f]{3,})")
_NOT_A_PLACE = frozenset(
    "the use fly be travel know check see ask get add share join take make avail board confirm have ensure this that any all every "
    "which what international domestic abroad overseas other foreign direct eligible trial digi yatra my our me you your airport "
    "flight flights flying direct air indigo kaunsi kaun koi sabhi saari all wali wale trial international digi yatra travel ke ki ka "
    "departure depart departing leave leaving can और या यात्रा उड़ान उड़ानें जाने जा की का के कौन सभी सारी वाली वाले".split())
_GAYA_VERB = re.compile(r"\b(?:ho|ban|bun|mil|aa|reh|rah|kho|bhool|bhul|ruk|atak|hat|nikal|chal|chala|kar|gir|toot|tut|khatam|diya|liya|kiya|"
                        r"phas|fas|badal|khul|de|le|mar|jal|pahunch|pohoch|ud|chhut|chut|bhej|bheja|bataya|banaya|lag|bhar|kat|mit|jud|"
                        r"dikh|bolaa?|likha|lagaya|hataya|band ho)\s+gaya\b(?!\s+(?:airport|se|to|from|ke liye|tak|flight|jaa?na))")
_AIRLINE_NAMES = "|".join(pattern for _, _, pattern in AIRLINES.values())
_PLACE_NAMES = "|".join(re.escape(p) for p in sorted(_PLACES, key=len, reverse=True))
_REPLACED = re.compile(rf"\b(?:instead of|rather than|not)\s+(?:{_AIRLINE_NAMES}|{_PLACE_NAMES})(?!\w)|"
                       rf"(?<!\w)(?:{_AIRLINE_NAMES}|{_PLACE_NAMES})\s+(?:ki jagah|ke badle|ke bajaye?|की जगह|के बदले|के बजाय)(?!\w)")
# Only a plain connector makes two departure airports alternatives ("Delhi or Mumbai", "Delhi se ya Mumbai se").
_ALTERNATIVES = re.compile(r"(?:\s*\([a-z]{3}\))?(?:\s*airports?)?(?:\s+(?:se|से))?\s*"
                           r"(?:,|/|,?\s*(?:\b(?:or|and|ya|aur)\b|या|और))\s*(?:from\s+|the\s+)*")
_CHOICE = re.compile(r"\b(?:or|and|ya|aur)\b|या|और|,|/")
_ELIGIBLE = re.compile(
    r"\b(?:eligib\w*|cover(?:ed|s)?|includ\w+|part of|listed|participat\w*|allowed|valid|support\w*|available|applicable|"
    r"applies|apply|qualif\w*|works?|working)\b|\b(?:can|sakt[aei]|could|may)\b.{0,60}\b(?:use|using|avail|fly|digi yatra)\b|"
    r"\b(?:use|avail|digi yatra)\b.{0,60}\b(?:can|sakt[aei])\b|\bwhich\b.{0,40}\b(?:flights?|routes?|airlines?)\b")
_LISTING = re.compile(r"\b(?:airlines?|routes?|flights?)\b")
_ALL = re.compile(r"\b(?:all|every|any|each)\b")
_MY_FLIGHT = re.compile(r"\b(?:my|this|a particular|our|meri|hamari|apni)\s+(?:[\w\u0900-\u097f]+\s+){0,3}?(?:flight|route|journey)\b")
# The question is (also) about something other than list membership: answer with full evidence instead.
_OTHER = re.compile(
    r"\bboarding gates?\b|\bpre-?sha\b|\bpesc\b|\bterminal entry\b|\btouch ?points?\b|\bchild\w*|\bminors?\b|\binfants?\b|"
    r"\bvisa\b|\bnfc\b|\bchip\b|\bscan\w*|\bupload\w*|\bboarding pass\b|\bbaggage\b|\bluggage\b|\bcredentials?\b|\baadhaar\b|"
    r"\blicen[cs]e\b|\bstatus\b|\bstatuses\b|\breject\w*|\bpending\b|\bnotif\w*|\bdelet\w*|\bdata\b|\bprivacy\b|\bstorage\b|\bwhere\b.{0,30}\bstored?\b|\bstored? (?:on|in|by)\b|"
    r"\bimmigration\b|\bdocuments?\b|\bmandatory\b|\bversion\b|\bdownload\w*|\bregist\w*|\bforeign\w*|\bemail\b|\bfeedback\b|"
    r"\berrors?\b|^when\b|\bwhen (?:do|does|did|is|are|will|should|can)\b|\bhow\b(?! about)|\bwhy\b|\bphysical\b|\bextend\w*|\bextension\b|\bcontinu\w*|\bwho\b|"
    r"\bwhat (?:happens|if|should|do|to)\b|\bkya kar\w*|क्या कर\w*|\b(?:steps?|procedure|process)\b|\bfail(?:s|ed|ing|ure)?\b|\bnot work\w*|\bstuck\b|\bproblems?\b")


_TRIAL_NAME = re.compile(r"\b(?:(?:e?-?passport|face|facial)\s+){1,2}(?:scan(?:ning)?|entry|check(?:ing)?)\s+trial\b")


@dataclass(frozen=True)
class Route:
    airline: str           # airline code
    origin: str
    destination: str | None  # None = every (direct international) destination
    flight: str | None       # digits only; None = every flight number
    text: str                # the exact documented row

    @property
    def label(self) -> str:
        return f"{self.airline} {self.flight}" if self.flight else ""


@dataclass
class RouteQuery:
    airlines: list[str] = field(default_factory=list)
    flights: list[tuple[str | None, str]] = field(default_factory=list)  # (airline code or None, digits)
    origins: list[frozenset[str]] = field(default_factory=list)
    destinations: list[frozenset[str]] = field(default_factory=list)
    transit: bool = False
    arrival: bool = False
    every: bool = False      # "are ALL IndiGo flights …"
    generic: bool = False    # "which airlines and flights are eligible?"
    personal: bool = False   # "is MY flight …": needs the flight number or at least both ends of the journey
    unspecified: bool = False  # "is my flight eligible?" without any detail
    eligibility: bool = False
    pure: bool = False       # only asks about list membership
    unclear: bool = False    # the direction of the journey cannot be read reliably

    @property
    def specific(self) -> bool:
        return bool(self.airlines or self.flights or self.origins or self.destinations)

    @property
    def domestic(self) -> bool:
        """An India-to-India journey."""
        return bool(self.origins and self.destinations) and all(
            AIRPORTS[c][2] for group in (*self.origins, *self.destinations) for c in group)

    @property
    def foreign_place(self) -> bool:
        return any(not AIRPORTS[c][2] for group in (*self.origins, *self.destinations) for c in group)


def parse_route_query(text: str) -> RouteQuery:
    q = normalize_query(text)
    r = RouteQuery()
    work = q

    def blank(m: re.Match) -> str:
        return " " * len(m.group())

    # Hinglish "ban gaya" / "ho gaya" ("became") is a verb, not the city of Gaya.
    work = _GAYA_VERB.sub(blank, work)
    # "<new> instead of <old>" / "<old> ki jagah <new>": drop the airline or place that is replaced.
    work = _REPLACED.sub(blank, work)
    for m in _FLIGHT.finditer(q):
        if not (_YEAR.fullmatch(m.group(2)) and m.group(1).isalpha()):
            r.flights.append((m.group(1).replace(" ", "").upper(), m.group(2)))
            work = work[:m.start()] + blank(m) + work[m.end():]
    for m in _BARE_FLIGHT.finditer(work):
        if not _YEAR.fullmatch(m.group(1)):
            r.flights.append((None, m.group(1)))
    for code, (_, _, pattern) in AIRLINES.items():
        if re.search(rf"(?<!\w)(?:{pattern})(?!\w)", work):
            r.airlines.append(code)
            work = re.sub(rf"(?<!\w)(?:{pattern})(?!\w)", blank, work)
    for code, _ in r.flights:
        if code and code not in r.airlines:
            r.airlines.append(code)
    # IATA codes: upper case in the original text, or a lower-case "del to hkt" pair.
    codes = {c for c in re.findall(r"(?<![A-Za-z])([A-Z]{3})(?![A-Za-z])", text) if c in AIRPORTS}
    if pair := re.search(r"\b([a-z]{3})\s*(?:to|se|→|->|–|-)\s*([a-z]{3})\b", work):
        if all(g.upper() in AIRPORTS for g in pair.groups()):
            codes |= {g.upper() for g in pair.groups()}
    spans = [(m.start(), m.end(), _PLACES[m.group(1)]) for m in _PLACE.finditer(work)]
    spans += [(m.start(), m.end(), frozenset({"MLE"})) for m in _MALE.finditer(work)]
    for code in codes:
        spans += [(m.start(), m.end(), frozenset({code})) for m in re.finditer(rf"(?<!\w){code.lower()}(?!\w)", work)]
    unknown: list[frozenset[str]] = []
    last_origin: int | None = None  # where the previous explicit origin ended
    last_place: int | None = None
    last_india: tuple[int, frozenset[str]] | None = None
    unclear = two_in_india = False
    for start, end, group in sorted(spans):
        between = work[last_place:start] if last_place is not None else ""
        follows_origin = last_origin is not None and last_origin == last_place
        before, after = work[max(0, start - 30):start], work[end:end + 20]
        if re.search(r"\($", before) and any(group <= known for known in (*r.origins, *r.destinations, *unknown)):
            continue  # "Chennai (MAA)": the same airport named twice
        if all(AIRPORTS[c][2] for c in group):
            if last_india and last_india[1] != group and not _ALTERNATIVES.fullmatch(work[last_india[0]:start]):
                two_in_india = True
            last_india = (end, group)
        if _VIA_BEFORE.search(before):
            r.transit = True
        elif _DEST_BEFORE.search(before) and not (before.rstrip().endswith("for") and all(AIRPORTS[c][2] for c in group)):
            r.destinations.append(group)
        elif follows_origin and not _CHOICE.search(between):
            # "X se Y ...": the place after an origin is where the journey goes, also in "X se Y Air India se",
            # where the second "se" belongs to the airline.
            r.destinations.append(group)
        elif _ORIGIN_AFTER.match(after):
            r.origins.append(group)
            last_origin = end
        elif _DEST_AFTER.match(after):
            r.destinations.append(group)
        elif _ORIGIN_BEFORE.search(before):
            r.origins.append(group)
        else:
            if last_place is not None and not _CHOICE.search(between):
                unclear = True
            unknown.append(group)
        last_place = end
    for group in unknown:  # direct departures only: an Indian airport is the origin, a foreign one the destination
        if group in (*r.origins, *r.destinations):
            continue
        (r.origins if all(AIRPORTS[c][2] for c in group) else r.destinations).append(group)
    for group in [g for g in r.origins if not any(AIRPORTS[c][2] for c in g)]:
        if not r.destinations:  # "in Phuket" describes where the passenger is going
            if not re.search(r"\bfrom\b|\bse\b|से", work):
                r.origins.remove(group)
                r.destinations.append(group)
    if r.origins and not r.destinations:
        # Never treat a journey to an unrecognised place as "every destination".
        known = {w for name in _PLACES for w in name.split()}
        for pattern in (_TO_WORD, _FROM_WORD):
            for m in pattern.finditer(work):
                word = m.group(1)
                if word not in known and word not in _NOT_A_PLACE and word.upper() not in AIRPORTS and not _ELIGIBLE.match(word):
                    r.unclear = True
    # Fail safe, whatever the wording: two Indian places that are not plain alternatives, and no foreign
    # destination, may be a domestic journey. That never gets a fixed eligibility answer.
    if (two_in_india and not r.destinations) or (not r.destinations and re.search(r"(?<!\w)गया\s+(?:के लिए|तक|जा\w*)", q)):
        r.unclear = True
    if unclear and len([g for g in r.origins if all(AIRPORTS[c][2] for c in g)]) > 1 and not r.destinations:
        r.unclear = True  # two Indian places in an unknown direction: never guess an eligibility answer
    r.transit = r.transit or bool(TRANSIT.search(work))
    foreign_origin = any(not AIRPORTS[c][2] for g in r.origins for c in g)
    only_india = bool(r.destinations) and not r.origins and all(AIRPORTS[c][2] for g in r.destinations for c in g)
    r.arrival = foreign_origin or bool(ARRIVAL.search(work)) or only_india
    # Naming a flight or an airline's route together with the trial asks whether it is on the list.
    r.eligibility = bool(_ELIGIBLE.search(work)) or bool(_TRIAL_WORD.search(q) and (
        r.flights or (r.airlines and (r.origins or r.destinations)))) or bool(
        # Without a route or number, only an explicit mention of the trial makes it a list question.
        re.search(r"\btrials?\b|\bdy-?ipt\b", q) and (
            _MY_FLIGHT.search(q) or (r.airlines and re.search(r"\bflights?\b", work)))) or bool(
        r.flights and re.search(r"\blists?\b", work))
    r.every = bool(_ALL.search(work))
    r.personal = bool(_MY_FLIGHT.search(q))
    r.generic = not r.specific and r.eligibility and bool(_LISTING.search(work)) and bool(
        re.search(r"\b(?:which|what|list|all|any|every)\b", work))
    r.unspecified = not r.specific and not r.generic and r.eligibility and bool(_MY_FLIGHT.search(q))
    # "The face scan trial" names the trial. It doesn't ask about scanning.
    r.pure = r.eligibility and not r.unclear and not _OTHER.search(_TRIAL_NAME.sub(" trial ", work))
    return r


def merge_route_query(current: RouteQuery, previous: RouteQuery | None) -> RouteQuery:
    """Resolve a short follow-up ("What about from Mumbai?") against the user's previous route question."""
    if previous is None or not current.specific or not previous.specific:
        return current
    if current.flights:  # a new flight number replaces the whole previous journey
        return replace(current, eligibility=True, pure=current.pure or previous.pure)
    airlines = current.airlines or previous.airlines
    return replace(current, airlines=airlines, origins=current.origins or previous.origins,
                   destinations=current.destinations or previous.destinations, eligibility=True,
                   pure=current.pure or previous.pure)


@dataclass
class RouteVerdict:
    """kind: listed | not_listed | mismatch | airline | origin | transit | arrival | details | list"""
    kind: str
    rows: list[Route] = field(default_factory=list)
    flight: tuple[str | None, str] | None = None
    airline: str | None = None   # the airline the verdict is about, when named
    origin: str | None = None
    destination: str | None = None


class RouteTable:
    def __init__(self, rows: list[Route]) -> None:
        self.rows = rows
        self.airlines = list(dict.fromkeys(r.airline for r in rows))
        self.origins = list(dict.fromkeys(r.origin for r in rows))
        self.places = set(self.origins) | {r.destination for r in rows if r.destination}

    @classmethod
    def from_chunks(cls, chunks: list[dict]) -> RouteTable:
        rows = []
        for c in chunks:
            data = c["route"] if isinstance(c["route"], dict) else json.loads(c["route"])
            origin = re.fullmatch(r"([A-Z]{3}) \(.+\)", data["origin"])
            dest = re.fullmatch(r"([A-Z]{3}) \(.+\)", data["destination"])
            flight = re.fullmatch(r"([A-Z0-9]{2}) (\d{3,4})", data["flight"])
            airline = _CODE_OF.get(data["airline"].lower())
            if (airline is None or origin is None or (dest is None) != (data["destination"] == "All")
                    or (flight is None) != (data["flight"] == "All") or (flight and flight.group(1) != airline)
                    or origin.group(1) not in AIRPORTS or (dest and dest.group(1) not in AIRPORTS)):
                raise ValueError("Route row cannot be interpreted exactly; fix the document or the matcher")
            rows.append(Route(airline, origin.group(1), dest.group(1) if dest else None,
                              flight.group(2) if flight else None, c["text"]))
        return cls(rows)

    def _select(self, q: RouteQuery, *, airline: str | None = None) -> list[Route]:
        return [r for r in self.rows
                if (airline is None or r.airline == airline)
                and (not q.origins or any(r.origin in g for g in q.origins))
                and (not q.destinations or (r.destination is None and any(not AIRPORTS[c][2] for g in q.destinations for c in g))
                     or any(r.destination in g for g in q.destinations))]

    def match(self, q: RouteQuery) -> list[RouteVerdict]:
        """One verdict per flight (or one for the whole question). Never extrapolates beyond a row."""
        one = lambda groups: next(iter(groups[0])) if len(groups) == 1 and len(groups[0]) == 1 else None  # noqa: E731
        origin, dest = one(q.origins), one(q.destinations)
        if q.transit:
            return [RouteVerdict("transit", origin=origin, destination=dest)]
        if q.arrival:
            return [RouteVerdict("arrival", origin=origin, destination=dest)]
        out: list[RouteVerdict] = []
        if q.domestic:  # "every destination" means every INTERNATIONAL destination
            return [RouteVerdict("not_listed", origin=origin, destination=dest)]
        for code, number in q.flights:
            # Without a code, the airline named in the question (or the only listed flight with that number).
            named = code or next((a for a in q.airlines), None)
            listed = [r for r in self.rows if r.flight == number and (named is None or r.airline == named)]
            base = dict(flight=(named, number), airline=named, origin=origin, destination=dest)
            if listed:
                row = listed[0]
                # One flight must fit everything named; with several flights, each must fit one of the places.
                fits = all if len(q.flights) == 1 else any
                ok = (all(a == row.airline for a in q.airlines) and (not q.origins or fits(row.origin in g for g in q.origins))
                      and (not q.destinations or fits(row.destination in g for g in q.destinations)))
                out.append(RouteVerdict("listed" if ok else "mismatch", [row], **base | {"airline": row.airline}))
            elif named and named not in self.airlines:
                out.append(RouteVerdict("airline", **base))
            elif named and (blanket := [r for r in self.rows if r.airline == named and r.flight is None]):
                fits = [r for r in blanket if any(r.origin in g for g in q.origins)]
                kind = "listed" if fits else ("not_listed" if q.origins else "details")
                out.append(RouteVerdict(kind, fits or blanket, **base))
            else:
                out.append(RouteVerdict("not_listed" if named else "details", **base))
        if out:
            return out
        for code in q.airlines:
            if code not in self.airlines:
                out.append(RouteVerdict("airline", airline=code, origin=origin, destination=dest))
        known = [a for a in q.airlines if a in self.airlines]
        if out and not known:
            return out
        if q.unspecified:
            return [RouteVerdict("details")]
        if q.personal and not q.destinations and not out:
            # One person's flight cannot be judged from the airline or the departure airport alone.
            return [RouteVerdict("details", self._select(q, airline=known[0] if len(known) == 1 else None),
                                 airline=known[0] if len(known) == 1 else None, origin=origin)]
        if q.origins and not any(o in self.origins for g in q.origins for o in g):
            return [*out, RouteVerdict("origin", origin=origin, destination=dest)]
        for code in known or [None]:
            rows = self._select(q, airline=code)
            narrowed = bool(q.origins or q.destinations)
            kind = ("listed" if narrowed else "list") if rows else "not_listed"
            if not rows and code:
                rows = [r for r in self.rows if r.airline == code]
            out.append(RouteVerdict(kind, rows, airline=code, origin=origin, destination=dest))
        return out
