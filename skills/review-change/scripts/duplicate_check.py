#!/usr/bin/env python3
"""Duplicate-block detection core (issue #125).

Finds blocks of MIN_BLOCK_LINES consecutive normalized lines that occur at
two distinct, non-overlapping locations in a corpus of text documents.

Normalization (mirrored from #124 grooming): every line is stripped of
leading/trailing whitespace; blank lines and lines shorter than 4 characters
are dropped; matching runs over the normalized sequence and reported line
numbers map back to the original lines through per-line provenance.

Detection is fingerprint-based, never pairwise: every MIN_BLOCK_LINES-line
window gets a stable 64-bit fingerprint (FNV-1a line hashes combined
order-sensitively -- deliberately not Python's per-process randomized hash).
Any block of at least MIN_BLOCK_LINES lines contains one such window, so the
window index is complete. A fingerprint hit is verified line by line (collision
guard), then extended up and down to the maximal common block. Hits reaching
the same block merge into one candidate carrying every location; hits whose two
locations overlap are dropped -- a block is never a candidate against its own
location.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

MIN_BLOCK_LINES = 6

_FNV64_OFFSET = 0xCBF29CE484222325
_FNV64_PRIME = 0x100000001B3
_MASK64 = 0xFFFFFFFFFFFFFFFF


@dataclass(frozen=True, order=True)
class Location:
    """One occurrence: 1-based inclusive original line range of a document."""

    path: str
    start_line: int
    end_line: int


@dataclass(frozen=True)
class Candidate:
    """A shared normalized block with every location it occurs at."""

    lines: tuple[str, ...]
    locations: tuple[Location, ...]


@dataclass(frozen=True)
class _Doc:
    path: str
    texts: tuple[str, ...]
    provenance: tuple[int, ...]  # original 1-based line number per kept line


def normalize_lines(raw_lines: Iterable[str]) -> list[tuple[str, int]]:
    """Return (normalized text, original 1-based line number) for kept lines."""
    kept: list[tuple[str, int]] = []
    for number, raw in enumerate(raw_lines, 1):
        text = raw.strip()
        if not text or len(text) < 4:
            continue
        kept.append((text, number))
    return kept


def line_hash(text: str) -> int:
    """Stable 64-bit FNV-1a hash of one normalized line."""
    value = _FNV64_OFFSET
    for byte in text.encode("utf-8"):
        value = ((value ^ byte) * _FNV64_PRIME) & _MASK64
    return value


def window_fingerprint(line_hashes: Sequence[int], start: int) -> int:
    """Stable fingerprint of the MIN_BLOCK_LINES-line window at `start`."""
    value = 0
    for h in line_hashes[start:start + MIN_BLOCK_LINES]:
        value = ((value * _FNV64_PRIME) ^ h) & _MASK64
    return value


def _extend_match(
    docs: Sequence[_Doc], doc_a: int, start_a: int, doc_b: int, start_b: int
) -> tuple[tuple[str, ...], Location, Location] | None:
    """Verify a fingerprint hit and extend it to the maximal common block.

    Returns (block lines, location a, location b), or None when the hit is a
    fingerprint collision or the two locations overlap within one document.
    """
    a, b = docs[doc_a], docs[doc_b]
    for offset in range(MIN_BLOCK_LINES):
        if a.texts[start_a + offset] != b.texts[start_b + offset]:
            return None  # fingerprint collision
    end_a, end_b = start_a + MIN_BLOCK_LINES, start_b + MIN_BLOCK_LINES
    while end_a < len(a.texts) and end_b < len(b.texts) and a.texts[end_a] == b.texts[end_b]:
        end_a += 1
        end_b += 1
    while start_a > 0 and start_b > 0 and a.texts[start_a - 1] == b.texts[start_b - 1]:
        start_a -= 1
        start_b -= 1
    if doc_a == doc_b and not (end_a <= start_b or end_b <= start_a):
        return None  # self-overlap
    block = tuple(a.texts[start_a:end_a])
    loc_a = Location(a.path, a.provenance[start_a], a.provenance[end_a - 1])
    loc_b = Location(b.path, b.provenance[start_b], b.provenance[end_b - 1])
    return block, loc_a, loc_b


def find_candidates(documents: Iterable[tuple[str, str]]) -> list[Candidate]:
    """Find duplicated blocks over (path, text) documents.

    Every block of MIN_BLOCK_LINES consecutive normalized lines occurring at
    two distinct, non-overlapping locations is a candidate; each candidate
    carries the block at its maximal extent with every location it occurs at,
    ordered by (path, start_line, end_line).
    """
    docs = []
    for path, text in documents:
        norm = normalize_lines(text.splitlines())
        docs.append(_Doc(path, tuple(t for t, _ in norm), tuple(n for _, n in norm)))
    index: dict[int, list[tuple[int, int]]] = {}
    for doc_idx, doc in enumerate(docs):
        hashes = [line_hash(t) for t in doc.texts]
        for start in range(len(doc.texts) - MIN_BLOCK_LINES + 1):
            index.setdefault(window_fingerprint(hashes, start), []).append((doc_idx, start))

    grouped: dict[tuple[str, ...], set[Location]] = {}
    for entries in index.values():
        for i, (doc_a, start_a) in enumerate(entries):
            for doc_b, start_b in entries[i + 1:]:
                match = _extend_match(docs, doc_a, start_a, doc_b, start_b)
                if match is None:
                    continue
                block, loc_a, loc_b = match
                grouped.setdefault(block, set()).update((loc_a, loc_b))

    candidates = [
        Candidate(lines=block, locations=tuple(sorted(locations)))
        for block, locations in grouped.items()
    ]
    candidates.sort(key=lambda c: (c.locations, c.lines))
    return candidates