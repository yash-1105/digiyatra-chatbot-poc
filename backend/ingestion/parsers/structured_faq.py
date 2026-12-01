"""Structural parser for a primary (tier 1) FAQ document in Markdown.

Unlike the general parser it never splits a question from its complete answer:
  * every "### question?" heading + its full body (paragraphs, ordered steps, bullets, tables) = one record;
  * every other heading with its own body (overview, step-by-step guides) = one record;
  * every row of a flight table (Airline / Origin / Destination / Flight) is ALSO emitted, verbatim, as a
    ``route_row`` child of its question, for exact (non-lexical) matching.
"""

from __future__ import annotations

import re
from datetime import datetime

from ingestion.models import ParsedRecord

_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_AS_OF = re.compile(r"^As of (\d{1,2} [A-Z][a-z]+ \d{4})$")
ROUTE_COLUMNS = {"airline": "airline", "origin airport": "origin", "destination airport": "destination",
                 "flight no.": "flight"}


def document_date(raw: str) -> str | None:
    """The document's own 'As of <date>' line (ISO), if present."""
    for line in raw.splitlines():
        if m := _AS_OF.match(line.strip()):
            return datetime.strptime(m.group(1), "%d %B %Y").date().isoformat()
    return None


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _route_rows(body: list[str]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    columns: list[str | None] | None = None
    for line in body:
        if not line.lstrip().startswith("|"):
            columns = None
            continue
        cells = _cells(line)
        if columns is None:
            columns = [ROUTE_COLUMNS.get(c.lower()) for c in cells]
        elif set(columns) == set(ROUTE_COLUMNS.values()) and not all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
            if len(cells) != len(columns) or not all(cells):
                raise ValueError("Malformed route table row")
            rows.append({k: v for k, v in zip(columns, cells) if k})
    return rows


def parse_structured_faq(raw: str) -> list[ParsedRecord]:
    records: list[ParsedRecord] = []
    headings: list[tuple[int, str]] = []
    body: list[str] = []

    def flush() -> None:
        nonlocal body
        text = "\n".join(body).strip()
        rows = _route_rows(body)
        body = []
        if not headings or headings[-1][0] == 1:
            return  # document title and its "As of" line are metadata
        title = headings[-1][1]
        path = [h for level, h in headings if level > 1]
        if title.endswith("?"):
            if not text:
                raise ValueError("FAQ question without an answer")
            records.append(ParsedRecord("faq", path[:-1], text, question=title))
        elif text:
            records.append(ParsedRecord("section", path, text))
        for row in rows:
            records.append(ParsedRecord("route_row", path, " | ".join(row.values()), extra=row | {"parent": title}))

    for line in raw.splitlines():
        if m := _HEADING.match(line):
            flush()
            level = len(m.group(1))
            headings = [h for h in headings if h[0] < level] + [(level, m.group(2))]
        else:
            body.append(line)
    flush()
    return records
