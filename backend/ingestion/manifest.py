"""Approval manifest loading. The manifest is the single source of truth for what may be indexed."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

VALID_STATUSES = {"approved", "local_test", "draft", "historical", "irrelevant", "non_knowledge", "review_required", "duplicate"}


PRIMARY_SCOPES = ("all_journeys", "shared")


@dataclass
class PrimarySpec:
    """Tier 1 classification of one supplied primary document (see docs/PRIORITY_KNOWLEDGE_RETRIEVAL_REPORT.md)."""

    source_id: str
    source_sha256: str
    source_version: str
    document_type: str
    authority: str
    language: str
    publication_date: str
    effective_from: str
    expires_on: str
    provenance: str
    supersedes: list[str] = field(default_factory=list)
    # Headings whose answers stay valid after the window closes; every other record expires with it.
    stable: list[str] = field(default_factory=list)
    # Headings that also answer questions which do not mention the trial (default: trial questions only).
    scopes: dict[str, list[str]] = field(default_factory=dict)
    topics: dict[str, list[str]] = field(default_factory=dict)
    approval: dict = field(default_factory=dict)


@dataclass
class FileRule:
    status: str
    category: str = "uncategorised"
    reason: str = ""
    notes: str = ""
    drop_sections: list[str] = field(default_factory=list)
    drop_patterns: list[str] = field(default_factory=list)
    time_sensitive: bool = False
    as_of: str | None = None
    verification_status: str | None = None
    in_manifest: bool = True
    primary: PrimarySpec | None = None


@dataclass
class Conflict:
    id: str
    topic: str
    files: list[str]
    description: str
    guidance: str
    keywords: list[str]


@dataclass
class Manifest:
    files: dict[str, FileRule]
    conflicts: list[Conflict]
    approval_authority: str
    redact_terms: list[str] = field(default_factory=list)

    def rule_for(self, filename: str) -> FileRule:
        rule = self.files.get(filename)
        if rule is None:
            return FileRule(
                status="review_required",
                category="unknown",
                reason="File is not listed in the approval manifest.",
                in_manifest=False,
            )
        return rule


def _primary(name: str, status: str, spec: dict) -> PrimarySpec | None:
    """Validate a tier 1 entry. Fails closed: no approval without a named approver of these exact bytes."""
    data = spec.get("primary")
    if data is None:
        if status == "local_test":
            raise ValueError(f"Manifest entry {name!r}: only primary documents may use 'local_test'")
        return None
    p = PrimarySpec(**data)
    if not re.fullmatch(r"[0-9a-f]{64}", p.source_sha256) or not re.fullmatch(r"[a-z0-9-]{3,48}", p.source_id):
        raise ValueError(f"Manifest entry {name!r}: invalid primary source id or hash")
    if not date.fromisoformat(p.effective_from) <= date.fromisoformat(p.expires_on):
        raise ValueError(f"Manifest entry {name!r}: invalid effective window")
    date.fromisoformat(p.publication_date)
    if set(p.scopes) - set(PRIMARY_SCOPES):
        raise ValueError(f"Manifest entry {name!r}: unknown scope")
    if status == "approved":
        a = p.approval
        if (a.get("state") != "approved" or not str(a.get("approved_by") or "").strip()
                or a.get("approved_sha256") != p.source_sha256):
            raise ValueError(f"Manifest entry {name!r} is 'approved' without a recorded approver and matching hash; "
                             "use `python -m app.cli approve-source`")
        date.fromisoformat(a["approved_on"])
    return p


def approve_source(path: Path, raw_dir: Path, filename: str, sha256: str, approver: str, today: date,
                   basis: str | None = None) -> None:
    """Record a named person's approval of one exact file version. Never called automatically."""
    if not re.fullmatch(r"[^\W\d_][\w .,'@()-]{1,79}", approver):
        raise ValueError("Give the approver's real name or role")
    if basis is not None and not 10 <= len(basis.strip()) <= 400:
        raise ValueError("The basis must be 10 to 400 characters")
    data = json.loads(path.read_text(encoding="utf-8"))
    entry = data["files"].get(filename)
    if not entry or "primary" not in entry or entry["status"] != "local_test":
        raise ValueError("Not a primary document awaiting approval")
    actual = hashlib.sha256((raw_dir / filename).read_bytes()).hexdigest()
    if not actual == sha256 == entry["primary"]["source_sha256"]:
        raise ValueError("SHA-256 mismatch: the file, the manifest and --sha256 must all agree")
    entry["status"] = "approved"
    entry["primary"]["approval"] = {"state": "approved", "approved_by": approver, "approved_on": today.isoformat(),
                                    "approved_sha256": sha256} | ({"basis": basis.strip()} if basis else {})
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.chmod(0o600)
    tmp.replace(path)


def load_manifest(path: Path) -> Manifest:
    data = json.loads(path.read_text(encoding="utf-8"))
    files: dict[str, FileRule] = {}
    for name, spec in data.get("files", {}).items():
        status = spec.get("status")
        if status not in VALID_STATUSES:
            raise ValueError(f"Manifest entry {name!r} has invalid status {status!r}")
        files[name] = FileRule(
            status=status,
            category=spec.get("category", "uncategorised"),
            reason=spec.get("reason", ""),
            notes=spec.get("notes", ""),
            drop_sections=list(spec.get("drop_sections", [])),
            drop_patterns=list(spec.get("drop_patterns", [])),
            time_sensitive=bool(spec.get("time_sensitive", False)),
            as_of=spec.get("as_of"),
            verification_status=spec.get("verification_status"),
            primary=_primary(name, status, spec),
        )
    conflicts = [
        Conflict(
            id=c["id"],
            topic=c["topic"],
            files=list(c["files"]),
            description=c["description"],
            guidance=c["guidance"],
            keywords=[k.lower() for k in c.get("keywords", [])],
        )
        for c in data.get("known_conflicts", [])
    ]
    return Manifest(
        files=files,
        conflicts=conflicts,
        approval_authority=data.get("approval_authority", ""),
        redact_terms=list(data.get("redact_terms", {}).get("terms", [])),
    )
