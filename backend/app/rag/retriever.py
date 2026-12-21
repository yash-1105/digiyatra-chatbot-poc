"""Hybrid retrieval: vector similarity (LanceDB) + BM25 keyword ranking, with
approval filtering, duplicate suppression, per-source caps and score thresholds."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from dataclasses import dataclass, field, replace

import numpy as np

from app.db.session import utcnow
from app.rag import clock, credentials, evidence, tiers
from app.rag.embeddings import Embedder, features, tokenize
from app.rag.multilingual import HINGLISH, TERMS
from app.rag.phrases import PhraseIndex, own_phrases, video_link_only
from app.rag.query import INTENT_TERMS, SCOPED_INTENTS, intent_match, normalize_query, query_intent
from app.rag.spelling import Spelling
from app.rag.store import LEGACY, OFFICIAL, PRIMARY, KnowledgeIndex, tier_of
from app.security.privacy import published_values

# Query expansion for common passenger phrasings (applied to keyword ranking only).
SYNONYMS: dict[str, str] = {
    "register": "registration enrol enrollment",
    "registration": "register enrol enrollment",
    "enrol": "registration enrollment",
    "enroll": "registration enrollment",
    "sign up": "registration register",
    "signup": "registration register",
    "don't have": "without",
    "do not have": "without",
    "doesn't have": "without",
    "does not have": "without",
    "no aadhaar": "without aadhaar",
    "launched": "introduced",
    "launch": "introduced",
    "started": "introduced",
    "kid": "child minor",
    "kids": "children minor",
    "child": "minor dependent",
    "children": "minor dependent",
    "son": "child minor",
    "daughter": "child minor",
    "baby": "infant",
    "infants": "infant",
    "toddler": "infant child",
    "wife": "spouse adult pnr",
    "husband": "spouse adult pnr",
    "family": "minor dependent adult",
    "delete": "uninstall remove",
    "remove": "delete uninstall",
    "deactivate": "delete uninstall",
    "aadhar": "aadhaar",
    "adhaar": "aadhaar",
    "adhar": "aadhaar",
    "bp": "boarding pass",
    "ticket": "boarding pass",
    "hindi": "language regional",
    "tamil": "language regional",
    "languages": "language",
    "abroad": "international",
    "foreigner": "foreign citizens",
    "nri": "foreign international",
    "otp": "otp",
    "safe": "security privacy",
    "hack": "security breach",
    "stored": "storage store",
    "lost": "lose change phone",
    "new phone": "change phone device",
    "cities": "airports",
    "city": "airport",
    "gates": "gate e-gate",
    "crash": "crashing freezing hanging",
    "selfie": "selfie face capture",
    "photo": "selfie photo",
    "turban": "turban",
    "complaint": "customer care support contact email",
    "contact": "customer care email support",
    "email": "customercare email contact",
    "announced": "announcement announce news update",
    "announce": "announcement news update",
    "recently": "latest announcement news update",
    "recent": "latest announcement news update",
    "latest": "recent announcement news update",
    "news": "announcement update",
    "follow": "official channel account social media",
    "changed": "change lose mobile phone",
    "consent": "consent permission",
}
# Original-corpus categories whose rules were written for domestic journeys with Aadhaar.
DOMESTIC_RULES = {"registration", "eligibility", "airports", "airport_journey"}
TRIAL_TEXT = re.compile(r"\bdy-?ipt\b|\binternational\b.{0,60}\btrials?\b|\be-?passport\b.{0,60}\btrials?\b", re.I | re.S)
DATED_KINDS = {"social_post", "government"}
# Metadata-aware adjustments (cheap, deterministic): policies outrank promotional posts for
# sensitive topics; dated official items help "latest" questions; channel cards answer "follow".
SENSITIVE_Q = re.compile(r"privacy|personal data|biometric|retention|purge|delet|consent|stored|storage|security|"
                         r"eligib|mandatory|fee|cost|charge")
ANNOUNCE_Q = re.compile(r"announc|latest|recent|news|update|launched|new airport")
FOLLOW_Q = re.compile(r"follow|official (?:channel|account|page|handle|social)|social media|youtube channel|twitter|\bx\b|linkedin")


@dataclass
class RetrievedChunk:
    chunk_id: str
    source_file: str
    doc_title: str
    section: str
    text: str
    question: str | None
    score: float
    vector_score: float
    keyword_score: float
    coverage: float
    time_sensitive: bool
    as_of: str | None
    verification_status: str
    conflict_ids: list[str]
    urls: list[str]
    category: str
    extra: dict = field(default_factory=dict)
    tier: int = LEGACY


@dataclass
class Plan:
    """Result of the primary stage: what each part of the question still needs."""
    facets: list[tiers.Facet]
    hits: dict[int, list[RetrievedChunk]]  # facet position -> evidence found so far
    # Set by stage 1: the primary document (or newer official evidence replacing it) is part of the answer.
    used: bool = False
    unanswered: int = 0  # parts beyond the limit: the passenger is told to ask them separately

    @property
    def expired(self) -> list[tiers.Facet]:
        return [f for f in self.facets if f.status == "expired"]

    @property
    def open(self) -> list[int]:
        return [i for i, f in enumerate(self.facets) if f.status in ("open", "partial")]

    def evidence(self) -> list[RetrievedChunk]:
        """Every facet's best passage first, then the supporting ones; no duplicates."""
        out, seen = [], set()
        for depth in range(max((len(h) for h in self.hits.values()), default=0)):
            for hits in self.hits.values():
                if depth < len(hits) and hits[depth].chunk_id not in seen:
                    seen.add(hits[depth].chunk_id)
                    out.append(hits[depth])
        return out


class BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.4, b: float = 0.75) -> None:
        self.k1, self.b = k1, b
        self.docs = [Counter(d) for d in docs]
        self.lens = [len(d) for d in docs]
        self.avgdl = (sum(self.lens) / len(self.lens)) if self.lens else 0.0
        df: Counter = Counter()
        for d in self.docs:
            df.update(d.keys())
        n = len(docs)
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}

    def max_score(self, terms: list[str]) -> float:
        """Upper bound of a document's score for these terms; unseen terms count with maximal IDF,
        so queries about things absent from the corpus get low normalised scores."""
        n = len(self.docs)
        unseen_idf = math.log(1 + (n + 0.5) / 0.5)
        return sum(self.idf.get(t, unseen_idf) * (self.k1 + 1) for t in set(terms))

    def scores(self, query: list[str]) -> list[float]:
        out = []
        for d, dl in zip(self.docs, self.lens):
            s = 0.0
            for t in query:
                tf = d.get(t)
                if not tf:
                    continue
                s += self.idf.get(t, 0.0) * tf * (self.k1 + 1) / (tf + self.k1 * (1 - self.b + self.b * dl / (self.avgdl or 1)))
            out.append(s)
        return out


def expand_query(query: str) -> str:
    query = normalize_query(query)
    low = query
    extra = [v for k, v in SYNONYMS.items() if re.search(rf"\b{re.escape(k)}\b", low) and v]
    if intent := query_intent(query):
        extra.append(INTENT_TERMS[intent])
    return query + (" " + " ".join(extra) if extra else "")


VIDEO_CONCEPTS = {
    "registration": {"regist", "registration", "register", "enrol", "enroll", "enrollment", "onboard", "signup"},
    "aadhaar": {"aadhaar"},
    "digilocker": {"digilocker"},
    "dependent": {"dependent", "minor", "child", "children", "kid", "infant", "family"},
    "delete": {"delete", "deletion", "remove", "uninstall", "deactivate"},
    "boarding": {"boarding"},
    "privacy": {"privacy", "data", "safety", "security", "secure", "sovereign", "safe"},
    "epassport": {"epassport", "passport", "nfc", "international", "trial", "dy", "ipt"},
}


def video_concepts(text: str) -> set[str]:
    terms = set(tokenize(text)) | set(re.findall(r"[a-z]+", text.lower()))
    found = {name for name, words in VIDEO_CONCEPTS.items() if terms & words}
    if re.search(r"smart\s*share|स्मार्ट\s*शेयर", text, re.I):
        found.add("smart_share")
    return found


def _jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def _lapsed(c: dict) -> bool:
    """Past the YouTube retention serving deadline (local clock only; see app/sync/retention.py)."""
    return bool(c.get("retain_until")) and utcnow().isoformat(timespec="seconds") >= c["retain_until"]


# Triggered by a single common word ("register"), so a clearly better passage may overrule it.
BROAD_INTENTS = {"registration"}


class Retriever:
    def __init__(
        self,
        index: KnowledgeIndex,
        embedder: Embedder,
        *,
        candidates: int = 30,
        vector_weight: float = 0.45,
        min_score: float = 0.15,
        max_per_source: int = 2,
        adaptive: bool = True,
    ) -> None:
        self.adaptive = adaptive  # EVIDENCE_SELECTION=adaptive; False keeps the earlier fixed selection
        self.index = index
        self.embedder = embedder
        self.candidates = candidates
        self.vector_weight = vector_weight
        self.min_score = min_score
        self.max_per_source = max_per_source
        self.reload()

    def reload(self) -> None:
        everything = sorted(self.index.all_chunks(approved_only=True), key=lambda c: (c["order"], c["chunk_id"]))
        # Tier 1 has its own matcher, so its wording never shifts the ranking of the other tiers.
        self._chunks = [c for c in everything if tier_of(c) != PRIMARY]
        primary = [c for c in everything if tier_of(c) == PRIMARY]
        self._indexed_texts = {c["text"] for c in self._chunks}
        self.published = published_values(c["text"] for c in everything)  # contacts that answers may repeat
        self._relevance_cache: dict[tuple[str | None, str], float] = {}
        self._positions = {c["chunk_id"]: i for i, c in enumerate(self._chunks)}
        self._by_id = {c["chunk_id"]: c for c in everything}
        self._faq_groups: dict[tuple, list[dict]] = {}
        for c in self._chunks:
            if c.get("question"):
                self._faq_groups.setdefault((c["source_file"], c["section"], c["question"]), []).append(c)
        self.corpus_revision = hashlib.sha256(json.dumps([tiers.POLICY_VERSION, everything], sort_keys=True, default=str).encode()).hexdigest()
        # URLs and file paths otherwise drown out the short FAQ / store-listing text.
        self._tokens = [tokenize(normalize_query(re.sub(r"https?://\S+", " ", c["embed_text"]))) for c in self._chunks]
        self._bm25 = BM25(self._tokens)
        self._phrases = PhraseIndex(
            [(c["chunk_id"], [*json.loads(c.get("search_phrases") or "[]"), *([c["question"]] if c.get("question") else [])]
              if c.get("search_phrases") else own_phrases(c)) for c in everything
             if c["record_type"] not in ("route_row", "video", "account_profile") and not video_link_only(c["text"])],
            lambda text: [w for w in tokenize(normalize_query(text)) if w not in ("digi", "yatra")])
        self._count = len(everything)
        self._has_official = any(tier_of(c) == OFFICIAL and c.get("record_type") not in ("video", "account_profile")
                                 for c in self._chunks)
        self.primary = tiers.PrimaryKnowledge(primary, self._tokens) if primary else None
        self._spelling = self._build_spelling(everything)
        # Claim types in the original corpus that newer, reviewed knowledge has replaced. This stays true
        # after that knowledge expires: an ended trial never turns old "domestic only" text back into fact.
        self._superseded = set(self.primary.superseded_claims) if self.primary else set()
        self._counts = []  # verified airport totals or lists; they replace the old answer only while applicable
        for c in self._chunks:
            if tier_of(c) == OFFICIAL and c.get("record_type") != "video":
                if c["category"] == "international_trial":
                    self._superseded.add("international_scope")
                if tiers.replaces_airport_list(c):
                    self._counts.append(c)
        # The primary document states today's domestic credentials, which replaces "other IDs may come later".
        if self.primary and any(tiers.DOMESTIC_RULE.search(c["text"]) for c in self.primary.records):
            self._superseded.add("credential_options")
        rows = [c for c in self._chunks if c["record_type"] not in ("video", "account_profile")]
        self._pool = evidence.LexicalPool(rows + (self.primary.records if self.primary else []),
                                          self.embedder, BM25) if self.adaptive and rows else None
        self._legacy_claims = {c["chunk_id"]: claims for c in self._chunks
                               if tier_of(c) == LEGACY and (claims := tiers.legacy_claims(c))}
        # One answer may be stored in several passages, and search puts them back together. A replaced claim in one
        # part therefore applies to every part of that same answer (never to the rest of the document).
        for parts in self._faq_groups.values():
            if claims := set().union(*(self._legacy_claims.get(c["chunk_id"], set()) for c in parts)):
                self._legacy_claims |= {c["chunk_id"]: claims for c in parts}

    def _relevance(self, intent: str | None, text: str) -> float:
        """``intent_match`` for an indexed passage, computed once per index. Only indexed text is remembered,
        never a question, and it is discarded with the index (so deleted knowledge cannot outlive it)."""
        if text not in self._indexed_texts:
            return intent_match(intent, {"text": text})
        key = (intent, text)
        if key not in self._relevance_cache:
            self._relevance_cache[key] = intent_match(intent, {"text": text})
        return self._relevance_cache[key]

    @staticmethod
    def _build_spelling(chunks: list[dict]) -> Spelling:
        """Vocabulary of the indexed knowledge, plus place/airline names and the bilingual word lists."""
        def words(text: str) -> set[str]:
            return set(re.findall(r"[a-z]+|[\u0900-\u0963\u0971-\u097f]+", text.lower()))

        counts = Counter(w for c in chunks for w in words(c["embed_text"]))
        hindi = set().union(*(words(k) for k in TERMS))
        english = set().union(*(words(v) for v in (*TERMS.values(), *HINGLISH.values())), *(words(k) for k in SYNONYMS))
        names = set().union({"trial"}, *(words(n) for n in tiers.place_and_airline_names()))
        headings = set().union(*(words(c["question"]) for c in chunks if c.get("question")))
        # Correct only towards words the knowledge really uses: repeated, or part of an FAQ question.
        english |= set(tiers.CORE_WORDS)
        domain = set(tiers.CORE_WORDS) | {w for w, n in counts.items() if n >= 2 and len(w) >= 5} | {w for w in headings | hindi if len(w) >= 5}
        known = set(counts) | english | set().union(*(words(k) for k in HINGLISH)) | set(tiers.EVERYDAY_WORDS)
        return Spelling(domain, names, known)

    def correct(self, text: str) -> str:
        """Spelling-tolerant form of a (redacted) question, for matching only."""
        return self._spelling.correct(text)

    @property
    def chunk_count(self) -> int:
        return self._count

    def lookup(self, chunk_id: str) -> dict | None:
        """Citation lookup: only approved, indexed chunks resolve."""
        if chunk_id.endswith(":domestic") and (rule := self.domestic_credentials()) and rule.chunk_id == chunk_id:
            return self._by_id.get(chunk_id.removesuffix(":domestic"))
        c = self._by_id.get(chunk_id)
        return None if c is None or _lapsed(c) else c

    @staticmethod
    def _hit(c: dict, score: float, vs=0.0, kw=0.0, coverage=0.0) -> RetrievedChunk:
        provenance = {k: c.get(k) for k in ("source_kind", "platform", "start_s", "publication_date") if c.get(k)}
        if tier_of(c) == PRIMARY:
            provenance |= {k: c.get(k) for k in ("source_id", "document_type", "effective_from", "expires_on",
                                                 "record_id", "scope")}
        return RetrievedChunk(
            chunk_id=c["chunk_id"],
            source_file=c["source_file"],
            doc_title=c["doc_title"],
            section=c["section"],
            text=c["text"],
            question=c.get("question"),
            score=round(score, 4),
            vector_score=round(vs, 4),
            keyword_score=round(kw, 4),
            coverage=round(coverage, 4),
            time_sensitive=bool(c.get("time_sensitive")),
            as_of=c.get("as_of"),
            verification_status=c.get("verification_status") or "not_applicable",
            conflict_ids=list(c.get("conflict_ids") or []),
            urls=list(c.get("urls") or []),
            category=c.get("category") or "",
            extra=provenance,
            tier=tier_of(c),
        )

    # ------------------------------------------------------------------ staged, three-tier retrieval
    @staticmethod
    def _active(c: dict) -> bool:
        today = clock.india_today().isoformat()
        return not ((c.get("expires_on") and today > c["expires_on"])
                    or (c.get("effective_from") and today < c["effective_from"]))

    @staticmethod
    def _applies(facet: tiers.Facet, m: tiers.Match) -> bool:
        """Scope check: a trial rule never answers a question about another kind of journey."""
        if facet.scope == "trial":
            return True
        # Every subject named must be addressed: "Digi Yatra is voluntary" does not answer "is Aadhaar mandatory?"
        strict = m.coverage >= tiers.COVERED and m.score >= tiers.GENERAL_SCORE and not m.missing
        if m.chunk["scope"] == "all_journeys":
            return strict
        if facet.scope == "domestic":
            return False
        if m.chunk["scope"] == "shared":
            return strict
        # The question repeats a heading that does not itself name the trial.
        heading = m.chunk.get("question") or ""
        return m.exact >= tiers.EXACT and tiers.scope_of(heading, tiers.RouteQuery()) == "neutral"

    def newer_official(self, facet: tiers.Facet) -> list[dict]:
        """Verified, applicable official trial records dated after the primary document that answer this facet."""
        p = self.primary
        if p is None or facet.scope != "trial" or facet.historical:
            return []
        found = [(p.covers(facet, c["text"]), c.get("publication_date") or "", c["chunk_id"], c) for c in self._chunks
                 if tier_of(c) == OFFICIAL and c.get("record_type") not in ("video", "account_profile")
                 and (c.get("publication_date") or "") > p.published and not _lapsed(c) and self._active(c)
                 and (c["category"] == "international_trial" or TRIAL_TEXT.search(c["text"]))]
        # The newest statement wins over an older, slightly better worded one.
        # Once the document's window has closed, a current official trial statement is always relevant.
        closed = not self.window_open()
        return [c for cov, _, _, c in sorted(found, key=lambda x: x[1:3], reverse=True)
                if closed or cov >= tiers.COVERED][:2]

    def plan(self, question: str, previous: list[str] | None = None, *, follow_up: bool = False) -> Plan:
        """Stage 1: match every part of the question against the primary document and judge coverage."""
        plan = Plan(tiers.analyse(question, previous, follow_up), {})
        if len(plan.facets) > 1:
            plan.unanswered = max(0, len(tiers.split_facets(question)) - len(plan.facets))
        for facet in plan.facets:
            facet.similar = self._phrases.scores(facet.text)
            if facet.earlier:  # a short follow-up only makes sense together with the question before it
                both = self._phrases.scores(f"{facet.earlier} {facet.text}")
                facet.similar = {k: max(v, both[k]) for k, v in facet.similar.items()}
        for i, facet in enumerate(plan.facets):
            plan.hits[i] = self._primary_stage(facet) if self.primary else []
        plan.used = any(plan.hits.values())
        return plan

    def _primary_stage(self, facet: tiers.Facet) -> list[RetrievedChunk]:
        question = credentials.follow_up(facet.text, facet.earlier, trial=facet.scope == "trial")
        if question and question.pure and question.kind != "international" and (rule := self.domestic_credentials()):
            # Domestic and trial rules are separate passages, so neither can be read as the other.
            facet.status, facet.tiers = "covered", [PRIMARY]
            extra = None
            if self.window_open():
                extra = (self.primary.trial_credential_rule if question.kind == "both"
                         else self.primary.domestic_rule if question.subject == "epassport" else None)
            return [rule, *([self.record_hit(extra)] if extra else [])]
        return self._trial_stage(facet)

    def _trial_stage(self, facet: tiers.Facet) -> list[RetrievedChunk]:
        p = self.primary
        assert p is not None
        if (procedure := tiers.airport_procedure(facet)) and (record := next(
                (c for c in p.records if "tag:process" in tiers.record_tags(c)), None)):
            if newer := self.newer_official(facet):
                facet.status, facet.tiers = "superseded", [OFFICIAL]
                return [self._hit(c, 1.0) for c in newer]
            if not facet.historical and (not self._active(record) or tiers.mentions_after(facet.text, p.ends or "")):
                facet.status = "expired"
                return []
            facet.status, facet.tiers = "covered", [PRIMARY]
            facet.airport_procedure = procedure
            return [self.record_hit(record)]
        route = (p.routes is not None and facet.scope == "trial" and facet.route.eligibility
                 and (facet.route.specific or facet.route.generic))
        ranked = [m for m in (replace(m, phrase=facet.similar.get(m.chunk["chunk_id"], 0.0)) for m in p.rank(facet))
                  if self._applies(facet, m)]
        # At least one subject word must agree too: familiar wording around an unknown subject ("lounge") is not enough.
        similar = max((m for m in ranked if facet.scope == "trial" and m.matched), key=lambda m: (m.phrase, m.chunk["chunk_id"]), default=None)
        # A record that doesn't address a known subject of the question ("visa FEE") needs a closer match.
        if similar and similar.phrase < (tiers.PHRASE_ON_TOPIC if similar.missing else tiers.PHRASE_RELATED):
            similar = None
        by_words = [m for m in ranked if m.coverage >= tiers.RELATED]
        if not (ranked and ranked[0].coverage >= tiers.COVERED):  # no confident word match: use both signals
            ranked.sort(key=lambda m: (round(tiers.rank_score(m), 6), m.chunk["chunk_id"]), reverse=True)
        matches = [m for m in ranked if m.coverage >= tiers.RELATED]
        if (not matches and facet.scope != "trial" and tiers.asks_credentials(facet.text)
                and "minor" not in tiers.terms(f"{facet.earlier} {facet.text}") and (rule := self.domestic_credentials())):
            facet.status, facet.tiers = "partial", [PRIMARY]  # more than the rule is asked: the lower tiers add the rest
            return [rule]
        if not matches and facet.scope == "trial" and (not facet.inherited or facet.context):
            # A long, informal trial question: unfamiliar words must not hide the closest records. They are
            # related evidence only ("partial"), so the lower tiers are still searched.
            best = max((m.weight for m in ranked), default=0.0)
            matches = [m for m in sorted(ranked, key=lambda m: (round(m.weight, 6), m.score, m.chunk["chunk_id"]), reverse=True)
                       if (m.matched >= 2 or m.heading > 0) and m.weight >= tiers.RELATED_WEIGHT and m.weight >= 0.6 * best][:3]
        if similar and all(m.chunk is not similar.chunk for m in matches):
            strong = not by_words and similar.phrase >= tiers.PHRASE_STRONG + tiers.PHRASE_MARGIN
            matches = [similar, *matches] if strong else [*matches, similar]
        if route and p.route_parent:
            table = tiers.Match(p.route_parent, 1.0, 1.0, 1.0)
            rest = [m for m in matches if m.chunk is not p.route_parent]
            matches = [table, *(rest if not facet.route.pure else [])]
        if facet.scope != "trial":  # a closed trial never ends the answer to another kind of question
            matches = [m for m in matches if self._active(m.chunk)]
        newer = self.newer_official(facet)
        usable = [m for m in matches if self._active(m.chunk)]
        if matches and not self._active(matches[0].chunk) and facet.historical:
            usable = matches
        elif matches and not self._active(matches[0].chunk):
            # The best answer was bound to a window that is closed: only a lasting record that answers
            # the question by itself may replace it.
            usable = [m for m in usable if m.coverage >= tiers.COVERED and tiers.rank_score(m) >= 0.85 * tiers.rank_score(matches[0])]
        if newer:
            facet.status = "superseded"
            kept = [m for m in usable[:2] if not any(tiers.contradicts(n["text"], m.chunk["text"]) for n in newer)]
            return [*(self._hit(c, 1.0) for c in newer), *(self._primary_hit(m, facet) for m in kept[:1])]
        if not matches:
            if facet.scope == "trial" and not facet.inherited and not facet.historical and not self.window_open():
                facet.status = "expired"
            return []
        if not usable:
            facet.status = "expired"
            return []
        lead = usable[0]
        picked = [lead]
        if lead.coverage < tiers.RELATED:
            picked = usable[:3]
        if lead.chunk is p.route_parent and route and not facet.route.pure:
            picked += usable[1:2]  # the question is about more than the list
        for m in usable[1:]:  # only near-equal answers are strictly necessary support
            if len(picked) < 2 and (m.coverage >= tiers.COVERED or m.phrase >= tiers.PHRASE_RELATED) and (
                    tiers.rank_score(m) >= 0.85 * tiers.rank_score(lead)):
                picked.append(m)
        # The record whose search phrases fit best is always part of the evidence.
        if similar and all(m.chunk is not similar.chunk for m in picked) and len(picked) < 3 and not (route and facet.route.pure) and (
                self._active(similar.chunk) or facet.historical):
            picked.append(similar)
        # A word found only inside an answer is related evidence; the subject itself must match to be complete.
        if len(picked) < 2 and facet.scope == "trial":
            picked += [m for m in p.complement(facet, lead) if self._active(m.chunk) or facet.historical]
        covered = lead.coverage >= tiers.COVERED and lead.score >= tiers.COVERED_SCORE and lead.heading > 0
        if query_intent(facet.text) == "app_download" and not intent_match("app_download", lead.chunk):
            covered = False  # a download question needs the store links themselves
        elif facet.scope != "trial" and lead.chunk["scope"] != "all_journeys":
            covered = False  # the trial rule leads, but the question did not name the trial
        if tiers.asks_extension(facet.text) or (lead.chunk is p.window_record and not facet.historical
                                                and tiers.mentions_after(facet.text, p.ends or "")):
            covered = False  # a verified statement about a later date must be looked up too
        if not covered and facet.scope == "trial" and lead.coverage < tiers.COVERED and len(picked) < 4 and self._active(
                p.summary) and all(m.chunk is not p.summary for m in picked):
            # Uncertain match: the document's own summary states who, when and where.
            picked.append(tiers.Match(p.summary, 0.0, 0.0, 0.0))
        if not covered and facet.scope == "trial" and not facet.historical and not self.window_open():
            # After the window closes, a lasting record may answer only the question it fully covers. A
            # loosely related one would hide the fact that matters most: the trial has ended.
            facet.status = "expired"
            return []
        facet.status = "covered" if covered else "partial"
        facet.tiers = [PRIMARY]
        return [self._primary_hit(m, facet) for m in picked]

    def domestic_credentials(self) -> RetrievedChunk | None:
        """The one sentence of the primary document that states the domestic credential rule.

        The record around it belongs to the trial and expires with it. This sentence does not: the domestic
        rule was confirmed separately (see ``app.rag.credentials``). Nothing is reworded or added."""
        record = self.primary.domestic_rule if self.primary else None
        found = credentials.DOMESTIC_SENTENCE.search(record["text"]) if record else None
        if record is None or found is None:
            return None
        hit = self._hit(record, 1.0)
        return replace(hit, chunk_id=f"{hit.chunk_id}:domestic", text=found.group().strip(), question=None,
                       section="Domestic journeys: supported credentials", time_sensitive=False,
                       extra=hit.extra | {"effective_from": None, "expires_on": None, "historical": False})

    def window_open(self) -> bool:
        """Is the primary document's trial window open today (Indian date)?"""
        return bool(self.primary) and self._active({"effective_from": self.primary.starts, "expires_on": self.primary.ends})

    def record_hit(self, c: dict) -> RetrievedChunk:
        """Citation for a specific primary record."""
        hit = self._hit(c, 1.0)
        hit.extra["historical"] = not self._active(c)
        return hit

    def _primary_hit(self, m: tiers.Match, facet: tiers.Facet) -> RetrievedChunk:
        hit = self._hit(m.chunk, m.score, coverage=m.coverage)
        hit.extra["historical"] = not self._active(m.chunk)
        return hit

    def complete(self, plan: Plan, supplements: dict[int, RetrievedChunk], top_k: int) -> list[RetrievedChunk]:
        """Stages 2 and 3 for the parts the primary document left open, then adaptive evidence selection."""
        decided = [f.status for f in plan.facets]  # what the deterministic stage decided
        self._complete_by_rules(plan, supplements)
        for i, facet in enumerate(plan.facets):
            text = f"{facet.context} {facet.text}".strip()
            # A part that the primary document covers is complete: nothing is added, from any tier.
            if (self._pool is not None and decided[i] not in ("covered", "expired", "superseded")
                    and not self._keeps_its_evidence(text, facet)):
                current = plan.hits[i]
                fixed = i in supplements or bool(current and (current[0].chunk_id.endswith(":domestic") or (
                    current[0].tier == PRIMARY and current[0].score >= tiers.WORDS_CONFIDENT)))
                plan.hits[i] = self._select(text, facet, current, evidence.PER_PART, fixed=fixed)
            facet.tiers = sorted({h.tier for h in plan.hits[i]})
        return plan.evidence()[:top_k]

    def _complete_by_rules(self, plan: Plan, supplements: dict[int, RetrievedChunk]) -> None:
        for i in plan.open:
            facet = plan.facets[i]
            partial = facet.status == "partial"
            extra = supplements.get(i)
            if extra is not None:
                plan.hits[i].append(extra)
                facet.status = "covered"
                continue
            query = f"{facet.context} {facet.text}".strip()
            found = self._lower_by_rules(query, 1 if partial else 2, facet=facet)
            lead = facet.similar.get(plan.hits[i][0].chunk_id, 0.0) if plan.hits[i] else 0.0
            # Only a WEAK primary match gives way. A strong word match stays first, whatever the phrases say.
            weak = bool(plan.hits[i]) and plan.hits[i][0].score < tiers.WORDS_CONFIDENT
            if partial and weak and found and facet.scope != "trial" and facet.similar.get(found[0].chunk_id, 0.0) >= max(
                    tiers.PHRASE_STRONG, lead + tiers.PHRASE_MARGIN):
                plan.hits[i] = [*found, *plan.hits[i]]  # a weak primary match never outranks a clearly better answer
            else:
                plan.hits[i].extend(found)
            if found:
                facet.status = "covered"

    # ------------------------------------------------------------------ adaptive evidence selection
    def _keeps_its_evidence(self, text: str, facet: tiers.Facet) -> bool:
        """Precise topics, official accounts and questions about the past keep exactly the evidence of their rule."""
        intent = query_intent(text)
        return bool((intent and intent not in BROAD_INTENTS) or facet.historical or FOLLOW_Q.search(normalize_query(text)))

    def _selectable(self, c: dict, facet: tiers.Facet) -> bool:
        """The deterministic rules first. Similarity never brings back what they exclude."""
        if (not self._active(c) and not facet.historical) or _lapsed(c) or self._blocked(c, facet):
            return False
        if video_link_only(c["text"]):
            return False
        if self.is_old_airport_answer(c["chunk_id"]):
            return False  # never extra evidence, whatever else is asked
        if tier_of(c) == PRIMARY:
            assert self.primary is not None
            if facet.scope == "domestic" and c["scope"] == "trial":
                return False  # a trial rule never answers a question about domestic journeys
            if c is self.primary.route_parent and not (facet.route.eligibility and facet.scope == "trial"):
                return False  # the flight table is only used through exact flight matching
        return True

    def _select(self, text: str, facet: tiers.Facet, current: list[RetrievedChunk], limit: int, *,
                fixed: bool) -> list[RetrievedChunk]:
        """Nothing is stored on the object, so simultaneous requests can't affect each other."""
        pool = self._pool
        assert pool is not None
        # Only the primary document's own rules decide that it is related to a question. Similarity may then
        # choose among its records, but never brings them into a question that it doesn't address.
        related = any(h.tier == PRIMARY for h in current)
        keep = np.array([(related or tier_of(c) != PRIMARY) and self._selectable(c, facet) for c in pool.rows], dtype=bool)
        if not keep.any():
            return current
        words, similar = pool.scores(text, expand_query(text)), self._phrases.scores(text)
        parent = self.primary.route_parent if self.primary else None
        base = words + tiers.PHRASE_WEIGHT * np.array([similar.get(i, 0.0) for i in pool.ids])
        fit = np.array([evidence.journey_fit(c, facet, parent) for c in pool.rows])
        score = np.full(len(pool.rows), -99.0)
        score[keep] = evidence.standard(base[keep]) + evidence.METADATA * fit[keep]
        newer = [c["text"] for c in self.newer_official(facet)]
        order = [i for i in np.argsort(-score, kind="stable")[:limit * 2] if keep[i] and not (
            tier_of(pool.rows[i]) == PRIMARY and any(tiers.contradicts(n, pool.rows[i]["text"]) for n in newer))]
        if order:  # source priority decides between near-equal candidates only
            near = [i for i in order if score[i] >= score[order[0]] - evidence.TIER_MARGIN]
            order = sorted(near, key=lambda i: tier_of(pool.rows[i])) + [i for i in order if i not in near]
            if facet.scope == "neutral":
                # The question doesn't mention the trial: a trial rule may be its best match, never an extra.
                order = [i for n, i in enumerate(order) if n == 0 or not (
                    tier_of(pool.rows[i]) == PRIMARY and pool.rows[i]["scope"] == "trial")]
        found = []
        for i in order[:limit]:
            hit = self._hit(pool.rows[i], float(min(1.0, words[i])))
            if hit.tier == PRIMARY:
                hit.extra["historical"] = not self._active(pool.rows[i])
            found.append(replace(hit, extra=hit.extra | {"best_phrase": True}))
        scores = {pool.ids[i]: float(score[i]) for i in np.flatnonzero(keep)}
        merged = evidence.merge(current, found, scores, fixed=fixed, trial=facet.scope == "trial")
        chosen = frozenset(h.chunk_id for h in current if h.tier == PRIMARY)
        return evidence.enough(text, merged, scores, pool, chosen)

    def lower(self, query: str, top_k: int = 5, *, facet: tiers.Facet | None = None) -> list[RetrievedChunk]:
        """Tiers 2 and 3 by rule. For one question part, adaptive selection then decides what is sent."""
        current = self._lower_by_rules(query, top_k, facet=facet)
        if self._pool is None or facet is None:
            return current
        if self._keeps_its_evidence(query, facet):
            return current[:evidence.PROTECTED_LIMIT]
        return self._select(query, facet, current, top_k, fixed=False)[:top_k]

    def _lower_by_rules(self, query: str, top_k: int = 5, *, facet: tiers.Facet | None = None) -> list[RetrievedChunk]:
        """Stage 2 (verified official), then stage 3 (original corpus) only if stage 2 is not enough."""
        official = (self.search(query, top_k, tiers_allowed=frozenset({OFFICIAL}), facet=facet)
                    if self._has_official else [])
        official = [h for h in official if h.extra.get("source_kind") != "account_profile" or FOLLOW_Q.search(normalize_query(query))]
        if official and official[0].score >= tiers.OFFICIAL_SCORE and tiers.coverage_of(
                query, [official[0].text], self._bm25.idf) >= tiers.OFFICIAL_COVERED:
            best_legacy = self.search(query, 1, tiers_allowed=frozenset({LEGACY}), facet=facet)
            if not best_legacy or official[0].score >= 0.8 * best_legacy[0].score:
                return official
        return self.search(query, top_k, facet=facet)

    def related_videos(self, query: str, k: int = 1) -> list[RetrievedChunk]:
        """Metadata-only official videos for recommendation (never used as answer evidence).

        Matching uses concept groups shared by the question and the verified video TITLE. A specific
        concept in the question (e.g. ePassport, privacy, dependents) must appear in the title, so a
        generic enrolment video is never offered for an unrelated topic and nothing is inferred."""
        q = video_concepts(normalize_query(query))  # no intent expansion: it would add unrelated concepts
        if not q:
            return []
        specific = q - {"registration"}
        today = clock.india_today().isoformat()
        scored = []
        for c in self._chunks:
            if c.get("record_type") != "video" or _lapsed(c) or (c.get("expires_on") and today > c["expires_on"]):
                continue
            t = video_concepts(normalize_query(c["doc_title"]))
            if not specific <= t or not q & t:  # every specific concept must be in the verified title
                continue
            scored.append((len(q & t) * 10 - len(t - q), c["chunk_id"], c))
        scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
        return [self._hit(c, 1.0) for _, _, c in scored[:k]]

    def approved_passage(self, source_file: str, *, question: str | None = None,
                         section: str | None = None) -> RetrievedChunk | None:
        """Look up one focused passage in the same in-memory approved index used by search."""
        for row in self._chunks:
            if row["source_file"] == source_file and not _lapsed(row) and not row.get("current_use") and (
                (question and row.get("question") == question) or (section and row["section"].endswith(section))
            ):
                return self._hit(row, 1.0)
        return None

    def _blocked(self, c: dict, facet: tiers.Facet | None) -> bool:
        """Original-corpus passages that newer knowledge replaced, or whose rules are domestic-only."""
        if tier_of(c) != LEGACY:
            return False
        if c.get("current_use"):  # reviewed: out of date, or only for questions about the past
            return True
        claims = self._legacy_claims.get(c["chunk_id"], set())
        if claims & self._superseded:
            return True
        if "airport_count" in claims and any(self._active(x) and not _lapsed(x) for x in self._counts):
            return True
        return bool(self.primary and facet and facet.scope == "trial" and not facet.inherited
                    and c.get("category") in DOMESTIC_RULES)

    def is_old_airport_answer(self, chunk_id: str) -> bool:
        """Is this passage (any part of) the original airport answer, which newer verified information replaces?"""
        return "airport_count" in self._legacy_claims.get(chunk_id, set())

    def search(self, query: str, top_k: int = 5, *, tiers_allowed: frozenset[int] = frozenset({OFFICIAL, LEGACY}),
               facet: tiers.Facet | None = None, archive: bool = False) -> list[RetrievedChunk]:
        """Ranked search over tiers 2 and 3 (tier 1 is only reachable through ``plan``). ``archive`` also
        returns replaced passages, for answers that label them as historical."""
        if not query.strip() or not self._chunks:
            return []
        expanded = expand_query(query)
        q_terms = list(dict.fromkeys(tokenize(expanded)))
        q_core = set(tokenize(normalize_query(query))) - {"digi", "yatra"}
        intent = query_intent(query)
        q_norm = normalize_query(query)
        similar = facet.similar if facet and facet.similar else self._phrases.scores(query)
        if intent == "airport_catalog" and not tiers.only_about_airport_coverage(query):
            intent = None  # "which queue at the airport?" does not ask for the airport list
        allowed = {c["chunk_id"]: similar.get(c["chunk_id"], 0.0) for c in self._chunks
                   if tier_of(c) in tiers_allowed and not self._blocked(c, facet)}
        best = max(allowed.values(), default=0.0)
        if intent in BROAD_INTENTS and best >= tiers.PHRASE_STRONG and best >= tiers.PHRASE_MARGIN + max(
                (v for cid, v in allowed.items() if self._relevance(intent, self._by_id[cid]["text"])), default=0.0):
            intent = None  # the guessed intent does not include the passage that clearly matches best

        # A precise intent rule (or a question about the official accounts) keeps its ranking. Elsewhere,
        # search phrases help to choose the passages.
        fuse = intent is None and not FOLLOW_Q.search(q_norm)
        # 1) keyword ranking over all approved chunks
        bm = self._bm25.scores(q_terms)
        # Absolute normalisation against the original (unexpanded) query terms.
        bm_max = self._bm25.max_score(tokenize(normalize_query(query))) * 0.6

        # 2) vector candidates (approval filter applied inside LanceDB)
        vec_rows = self.index.vector_search(self.embedder.embed_query(expanded), self.candidates, approved_only=True,
                                             tiers=tiers_allowed)
        vec_score = {r["chunk_id"]: r["vector_score"] for r in vec_rows}

        candidate_ids = set(vec_score)
        ranked_bm = sorted(range(len(bm)), key=lambda i: bm[i], reverse=True)[: self.candidates]
        candidate_ids.update(self._chunks[i]["chunk_id"] for i in ranked_bm if bm[i] > 0)
        # An approved FAQ that directly addresses a recognized intent gets a chance
        # even if colloquial wording missed both initial candidate lists.
        candidate_ids.update(c["chunk_id"] for c in self._chunks if self._relevance(intent, c["text"]))
        if fuse:
            candidate_ids.update(sorted(allowed, key=lambda cid: (allowed[cid], cid), reverse=True)[:10])

        scored: list[RetrievedChunk] = []
        contact = "tag:contact" in tiers.question_tags(query)
        today = clock.india_today().isoformat()
        for cid in candidate_ids:
            i = self._positions.get(cid)
            if i is None:
                continue  # not approved / not in memory
            c = self._chunks[i]
            if c.get("record_type") == "video" or c.get("source_kind") == "aviation_info":
                continue  # Video links and aviation initiatives have dedicated opt-in routes.
            if (tier_of(c) not in tiers_allowed or _lapsed(c) or c.get("current_use") == "excluded"
                    or (not archive and self._blocked(c, facet))):
                continue
            # Applicability is checked locally on every request: an expired trial or a not-yet-
            # effective notice is never served, even before the next synchronisation runs.
            if (c.get("expires_on") and today > c["expires_on"]) or (c.get("effective_from") and today < c["effective_from"]):
                continue
            kw = min(1.0, bm[i] / bm_max) if bm_max > 0 else 0.0
            doc_terms = set(self._tokens[i])
            coverage = len(q_core & doc_terms) / len(q_core) if q_core else 0.0
            vs = vec_score.get(cid, 0.0)
            score = self.vector_weight * vs + (1 - self.vector_weight) * (0.5 * kw + 0.5 * coverage)
            relevance = self._relevance(intent, c["text"])
            score = min(1.0, score + 0.55 * relevance)
            if contact and re.search(r"[\w.+-]+@[\w.-]+\.\w+", c["text"]):
                score = min(1.0, score + 0.25)
            kind = c.get("source_kind")
            if kind == "social_post" and SENSITIVE_Q.search(q_norm):
                score *= 0.8
            elif kind in ("social_post", "government") and ANNOUNCE_Q.search(q_norm):
                score = min(1.0, score + 0.08)
            if kind == "account_profile" and not FOLLOW_Q.search(q_norm):
                score *= 0.5
            scored.append(
                self._hit(c, score, vs, kw, coverage)
            )
        scored.sort(key=lambda r: ((self._relevance(intent, r.text) if intent in SCOPED_INTENTS else r.score),
                                   (r.score if intent in SCOPED_INTENTS else self._relevance(intent, r.text)),
                                   r.keyword_score, r.vector_score, r.as_of or "", r.chunk_id), reverse=True)

        if intent in SCOPED_INTENTS:
            scored = [r for r in scored if self._relevance(intent, r.text)]

        # Platform/download questions need store evidence, not nearby device-error FAQs.
        if intent in {"app_download", "boarding_upload", "boarding_pdf", "boarding_scan", "airport_catalog", "airport_planned"}:
            direct = [r for r in scored if self._relevance(intent, r.text) >= (0.8 if intent == "boarding_scan" else 0.9)]
            if direct:
                scored = direct

        # Reassemble approved parts of the SAME FAQ before caps/budgets. A short
        # count/link fragment must not displace its actual list or procedure.
        assembled, seen_groups = [], set()
        for hit in scored:
            key = (hit.source_file, hit.section, hit.question)
            if hit.question and key in seen_groups:
                continue
            seen_groups.add(key)
            parts = self._faq_groups.get(key, [])
            if len(parts) > 1:
                bodies = list(dict.fromkeys(re.sub(r"^Q:.*?\nA:\s*", "", p["text"], flags=re.S) for p in parts))
                dates = {p.get("as_of") for p in parts}
                hit = replace(hit, text=f"Q: {hit.question}\nA: " + "\n\n".join(bodies),
                    time_sensitive=any(p.get("time_sensitive") for p in parts),
                    as_of=next(iter(dates)) if len(dates) == 1 else None,
                    verification_status="unverified" if any(p.get("verification_status") == "unverified" for p in parts) else hit.verification_status,
                    conflict_ids=list(dict.fromkeys(cid for p in parts for cid in p.get("conflict_ids", []))),
                    urls=list(dict.fromkeys(url for p in parts for url in p.get("urls", []))),
                    extra={"source_chunks": [p["chunk_id"] for p in parts]})
            assembled.append(hit)
        scored = assembled

        # The passage that clearly fits the question's wording best is always among the first two. It leads
        # only where the word match is weak and fits the wording far less; small differences change nothing.
        top = max(allowed, key=lambda cid: (allowed[cid], cid), default=None)
        at = next((i for i, r in enumerate(scored) if r.chunk_id == top), 0)
        if fuse and at > 0 and best >= tiers.PHRASE_STRONG:
            lead = scored[0]
            leads = lead.score < tiers.WORDS_CONFIDENT and best >= allowed.get(lead.chunk_id, 0.0) + tiers.PHRASE_LEAD
            best_hit = scored.pop(at)
            scored.insert(0 if leads else 1, replace(best_hit, extra=best_hit.extra | {"best_phrase": True}))

        # 3) threshold, duplicate suppression, per-source cap
        selected: list[RetrievedChunk] = []
        seen_feats: list[set[str]] = []
        per_source: Counter = Counter()
        for r in scored:
            if r.score < self.min_score and not (fuse and allowed.get(r.chunk_id, 0.0) >= tiers.PHRASE_MIN):
                continue
            feats = set(features(r.text))
            dup = next((j for j, s in enumerate(seen_feats) if _jaccard(feats, s) > 0.6), None)
            if dup is not None:
                # Near-duplicate dated official items (e.g. an updated announcement): the newer one wins.
                old = selected[dup]
                if (r.extra.get("source_kind") in DATED_KINDS and old.extra.get("source_kind") in DATED_KINDS
                        and (r.as_of or "") > (old.as_of or "")):
                    selected[dup], seen_feats[dup] = r, feats
                continue
            if per_source[r.source_file] >= self.max_per_source:
                continue
            selected.append(r)
            seen_feats.append(feats)
            per_source[r.source_file] += 1
            if len(selected) >= top_k:
                break
        if fuse:  # results stay ordered by score, also where a phrase match ranks first
            floor = 0.0
            for j in range(len(selected) - 1, -1, -1):
                floor = max(floor, selected[j].score)
                selected[j] = replace(selected[j], score=floor)
        return selected

    def retry_search(self, query: str, top_k: int = 5, *, facet: tiers.Facet | None = None) -> list[RetrievedChunk]:
        """Second lexical/FAQ phrasing pass, with identical approval and score filters."""
        intent = query_intent(query)
        alternate = query if intent in SCOPED_INTENTS else INTENT_TERMS.get(intent, expand_query(query))
        hits = self.search(alternate, max(top_k, 10), facet=facet)
        hits.sort(key=lambda h: (bool(h.question), self._relevance(intent, h.text), h.score), reverse=True)
        return hits[:top_k]
