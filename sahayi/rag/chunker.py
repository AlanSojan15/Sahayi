"""Heading-aware chunking.

A chunk never crosses a heading, so its text is about one thing, and it carries the heading path
("Shipping policy > Delivery times") so the retriever and the model know where it came from.
Long sections are packed line by line up to `max_words`, repeating the last line as overlap.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .loader import Doc

HEADING = re.compile(r"^(#{1,4})\s+(.*\S)\s*$")


@dataclass
class Chunk:
    doc_id: str
    ord: int
    heading: str
    text: str

    @property
    def source_id(self) -> str:
        return f"{self.doc_id}#{self.ord}"


def _sections(doc: Doc) -> list[tuple[str, list[str]]]:
    stack: list[tuple[int, str]] = []
    sections: list[tuple[str, list[str]]] = []
    current: list[str] = []
    path = doc.title

    def flush():
        lines = [ln for ln in current if ln.strip()]
        if lines:
            sections.append((path, list(lines)))
        current.clear()

    for line in doc.body.splitlines():
        m = HEADING.match(line)
        if not m:
            current.append(line)
            continue
        flush()
        level, title = len(m.group(1)), m.group(2)
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, title))
        names = [t for _, t in stack]
        path = " > ".join(names if names[0] == doc.title else [doc.title, *names])
    flush()
    return sections


def chunk_doc(doc: Doc, max_words: int = 100, overlap_lines: int = 1) -> list[Chunk]:
    chunks: list[Chunk] = []
    for heading, lines in _sections(doc):
        group: list[str] = []
        count = 0
        for line in lines:
            n = len(line.split())
            if group and count + n > max_words:
                chunks.append(Chunk(doc.id, len(chunks), heading, "\n".join(group)))
                group = group[-overlap_lines:] if overlap_lines else []
                count = sum(len(g.split()) for g in group)
            group.append(line)
            count += n
        if group:
            chunks.append(Chunk(doc.id, len(chunks), heading, "\n".join(group)))
    return chunks
