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

During pairing, repetitions are collapsed only when their minimal period is
shorter than MIN_BLOCK_LINES; per-document failure tables make that period
detection linear. Inside a periodic repetition, a same-phase window start is
kept exactly when it is separated from the previously kept same-phase start by
at least MIN_BLOCK_LINES normalized lines -- overlapping alignments collapse
to their phase representative while disjoint copies stay pairable. Pairing
caches maximal bonds by document pair and relative alignment. A probe contained
in an already collected bond is redundant; distinct maximal extensions remain
pairable without resuming all-pairs enumeration. Separately, final diff-mode
reports retain bounded shortest/longest representatives of exact-repeat
content families, including exact-repeat periods at or above MIN_BLOCK_LINES.
"""

from __future__ import annotations

import argparse
import ast
from bisect import bisect_left, bisect_right
from heapq import heapify, heappop, heappush
import hashlib
import re
import subprocess
import sys
from dataclasses import dataclass
from typing import Iterable, Iterator, Sequence

MIN_BLOCK_LINES = 6

# Run inventories are an optimization only.  Inventory periods through the
# block threshold; larger periods safely use the real probe fallback.
_INVENTORY_PERIOD_LIMIT = MIN_BLOCK_LINES

# Deterministic work counters; reset and inspected by the scaling gates.
# PAIR_ITERATIONS counts outer pair iterations, including bond-suppressed probes.
SCAN_WORK_UNITS = 0
PAIR_VISITS = 0
PAIR_ITERATIONS = 0

_FNV64_OFFSET = 0xCBF29CE484222325
_FNV64_PRIME = 0x100000001B3
_MASK64 = 0xFFFFFFFFFFFFFFFF


@dataclass(frozen=True, order=True)
class Location:
    """One occurrence: 1-based inclusive original line range of a document."""

    path: str
    start_line: int
    end_line: int
    label: str = ""  # corpus side marker in diff mode (e.g. " (base)")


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
    label: str = ""  # propagated onto every Location of this document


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
    a: _Doc, start_a: int, b: _Doc, start_b: int, *, same_doc: bool
) -> tuple[tuple[str, ...], Location, Location] | None:
    """Verify a fingerprint hit and extend it to the maximal common block.

    Returns (block lines, location a, location b), or None when the hit is a
    fingerprint collision or the two locations overlap within one document
    (`same_doc` true).
    """
    for offset in range(MIN_BLOCK_LINES):
        if not _scan_lines_equal(a.texts[start_a + offset], b.texts[start_b + offset]):
            return None  # fingerprint collision
    end_a, end_b = start_a + MIN_BLOCK_LINES, start_b + MIN_BLOCK_LINES
    while end_a < len(a.texts) and end_b < len(b.texts) and _scan_lines_equal(a.texts[end_a], b.texts[end_b]):
        end_a += 1
        end_b += 1
    while start_a > 0 and start_b > 0 and _scan_lines_equal(a.texts[start_a - 1], b.texts[start_b - 1]):
        start_a -= 1
        start_b -= 1
    if same_doc and not (end_a <= start_b or end_b <= start_a):
        return None  # self-overlap
    block = tuple(a.texts[start_a:end_a])
    loc_a = Location(a.path, a.provenance[start_a], a.provenance[end_a - 1], a.label)
    loc_b = Location(b.path, b.provenance[start_b], b.provenance[end_b - 1], b.label)
    return block, loc_a, loc_b


def _doc_from_lines(path: str, raw_lines: Iterable[str], label: str = "") -> _Doc:
    norm = normalize_lines(raw_lines)
    return _Doc(path, tuple(t for t, _ in norm), tuple(n for _, n in norm), label)


def _scan_lines_equal(a: str, b: str) -> bool:
    """Compare normalized lines and record one scan-phase work unit."""
    global SCAN_WORK_UNITS
    SCAN_WORK_UNITS += 1
    return a == b


def _period_failure_tables(texts: Sequence[str]) -> dict[int, list[int]]:
    """Build per-document LCP failure tables for collapse-eligible periods.

    For each period p below MIN_BLOCK_LINES, table[start] is the longest
    common prefix length of texts[start:] and texts[start + p:]. Filling
    each table right-to-left takes linear time; there are only a constant
    number of such periods. Larger periods are deliberately not collapsed.
    """
    n = len(texts)
    tables: dict[int, list[int]] = {}
    for period in range(2, MIN_BLOCK_LINES):
        table = [0] * (n + 1)
        for start in range(n - period - 1, -1, -1):
            if _scan_lines_equal(texts[start], texts[start + period]):
                table[start] = table[start + 1] + 1
        tables[period] = table
    return tables


def _smallest_repeat_period(
    texts: Sequence[str],
    start: int,
    failure_tables: dict[int, list[int]] | None = None,
) -> tuple[int, int] | None:
    """Return the smallest collapse-eligible period around `start`.

    A period qualifies when its repeated region spans a full candidate block
    plus one more repetition. Larger periods are intentionally not returned:
    their copies can be disjoint and must remain available for pairing.
    """
    if start >= len(texts):
        return None
    if failure_tables is None:
        failure_tables = _period_failure_tables(texts)
    for period in range(2, MIN_BLOCK_LINES):
        extension = failure_tables[period][start]
        if extension >= max(period, MIN_BLOCK_LINES):
            return period, start + period + extension
    return None


def _keep_phase_representative(
    texts: Sequence[str],
    start: int,
    regions: dict[int, dict],
    failure_tables: dict[int, list[int]] | None = None,
) -> bool:
    """Whether window `start` earns its own pairing entry under review R4.F1.

    Only minimal periods below MIN_BLOCK_LINES are seeded as regions; larger
    periods keep every window start. Inside a seeded region, window starts
    are grouped by phase (offset mod the period) and a start is kept exactly
    when it is separated from the previously kept start of its phase by at
    least MIN_BLOCK_LINES normalized lines -- closer starts are overlapping
    alignments of the same repetition and collapse to that phase
    representative, while farther same-phase starts are disjoint copies and
    stay pairable (R4.F1). Regions are seeded once by the smallest
    qualifying period at the region's head; later windows consult the seed
    instead of re-qualifying.
    """
    covering = next(
        (state for state in regions.values() if state["start"] <= start < state["end"]),
        None,
    )
    if covering is not None:
        state = covering
    else:
        found = _smallest_repeat_period(texts, start, failure_tables)
        if found is None:
            return True
        period, end = found
        old = regions.get(period)
        if old is None or start >= old["end"]:
            regions[period] = {
                "start": start, "end": end, "period": period, "last": {},
            }
        state = regions[period]
    period = state["period"]
    residue = (start - state["start"]) % period
    last_kept = state["last"].get(residue)
    if last_kept is not None and start - last_kept < MIN_BLOCK_LINES:
        return False  # overlapping alignment: collapses to its phase representative
    state["last"][residue] = start
    return True


def _canonical_window_starts(texts: Sequence[str]) -> list[int]:
    """Window starts to pair: one per identical-line run, plus every other.

    Inside a run of identical lines every window shares one fingerprint and
    extends to the same maximal block, so pairing a run's later windows
    against anything only multiplies O(n^2) work and floods the report with
    near-identical candidates (review R1.F4). The run's first window still
    represents it; disjoint copies of a block live in different runs and keep
    all their windows.

    Periodic repetitions generalize this (review R4.F1): inside a region
    whose minimal period p is below MIN_BLOCK_LINES, a same-phase window
    start is kept exactly when it lies at least MIN_BLOCK_LINES normalized
    lines after the previously kept start of its phase. Closer starts are
    overlapping alignments of one repetition and collapse to the phase
    representative; separated same-phase starts are disjoint copies and stay
    pairable. Larger periods keep every window start; candidate grouping
    merges their locations.
    """
    starts: list[int] = []
    run_start = 0
    regions: dict[int, dict] = {}
    failure_tables = _period_failure_tables(texts)
    for start in range(len(texts) - MIN_BLOCK_LINES + 1):
        if start > 0 and not _scan_lines_equal(texts[start], texts[start - 1]):
            run_start = start
        uniform = all(
            _scan_lines_equal(texts[start + k], texts[start])
            for k in range(1, MIN_BLOCK_LINES)
        )
        if uniform and start > run_start:
            continue  # one representative per identical-line run (R1.F4)
        if not uniform and not _keep_phase_representative(
            texts, start, regions, failure_tables
        ):
            continue  # later window of a represented phase class (R2.F1)
        starts.append(start)
    return starts


def _build_index(docs: Sequence[_Doc]) -> dict[int, list[tuple[int, int]]]:
    """Window fingerprints of every doc -> [(doc index, window start), ...]."""
    index: dict[int, list[tuple[int, int]]] = {}
    for doc_idx, doc in enumerate(docs):
        hashes = [line_hash(t) for t in doc.texts]
        for start in _canonical_window_starts(doc.texts):
            index.setdefault(window_fingerprint(hashes, start), []).append((doc_idx, start))
    return index


def _ceil_div(value: int, divisor: int) -> int:
    return -((-value) // divisor)


def _merge_ranges(ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    result: list[tuple[int, int]] = []
    for start, end in sorted(ranges):
        if result and start <= result[-1][1] + 1:
            result[-1] = (result[-1][0], max(result[-1][1], end))
        else:
            result.append((start, end))
    return result


def _coverage_ranges(
    records: list[dict],
    starts_a: Sequence[int],
    starts_b: Sequence[int],
    step: int,
    diagonal: int,
    lower: int,
    upper: int,
) -> list[tuple[int, int]]:
    """Return diagonal positions whose windows are already bond-covered."""
    ranges = []
    for record in records:
        interval_a = record["interval_a"]
        interval_b = record["interval_b"]
        left = max(
            lower,
            _ceil_div(interval_a[0] - starts_a[0], step),
            _ceil_div(interval_b[0] - starts_b[0], step) - diagonal,
        )
        right = min(
            upper,
            (interval_a[1] - MIN_BLOCK_LINES - starts_a[0]) // step,
            (interval_b[1] - MIN_BLOCK_LINES - starts_b[0]) // step - diagonal,
        )
        if left <= right:
            ranges.append((left, right))
    return _merge_ranges(ranges)


def _alignment_diagonals(
    starts_a: Sequence[int],
    starts_b: Sequence[int],
    *,
    same_doc: bool = False,
    ordered: bool = False,
) -> list[tuple[int, int, int, int]] | None:
    """Return index diagonals for compatible constant-spacing start lists."""
    steps = []
    for starts in (starts_a, starts_b):
        if len(starts) < 2:
            steps.append(0)
            continue
        step = starts[1] - starts[0]
        if step <= 0 or any(
            starts[i + 1] - starts[i] != step for i in range(len(starts) - 1)
        ):
            return None
        steps.append(step)
    step_a, step_b = steps
    if step_a == 0:
        step_a = step_b or MIN_BLOCK_LINES
    if step_b == 0:
        step_b = step_a
    if step_a != step_b:
        return None
    if same_doc and not ordered:
        diagonals = range(1, len(starts_a))
    elif same_doc and ordered:
        diagonals = range(-len(starts_a) + 1, len(starts_a))
    else:
        diagonals = range(-len(starts_a) + 1, len(starts_b))
    result = []
    for diagonal in diagonals:
        lower = max(0, -diagonal)
        upper = min(len(starts_a) - 1, len(starts_b) - 1 - diagonal)
        if lower <= upper:
            result.append((diagonal, lower, upper, step_a))
    if not same_doc:
        result.sort(
            key=lambda item: abs(
                (starts_b[0] - starts_a[0]) + item[0] * item[3]
            )
        )
    return result


def _delta_ordered_pairs(
    starts_a: Sequence[int],
    starts_b: Sequence[int],
    *,
    same_doc: bool = False,
    ordered: bool = False,
) -> Iterator[tuple[int, int, int]]:
    """Yield bounded-memory alignment-ordered pairs for irregular buckets.

    The heap holds one pair per row, not the all-pairs Cartesian product.
    Pairs are yielded in alignment order for bounded-memory fallback probing.
    """
    unordered_same = same_doc and not ordered
    if unordered_same:
        heap = [
            (starts_a[i] - starts_b[-1], i, len(starts_b) - 1)
            for i in range(len(starts_a) - 1)
        ]
    else:
        heap = [
            (starts_a[i] - starts_b[-1], i, len(starts_b) - 1)
            for i in range(len(starts_a))
        ]
    heapify(heap)
    while heap:
        delta, i, j = heappop(heap)
        yield delta, i, j
        if unordered_same:
            next_j = j - 1
            if next_j > i:
                heappush(
                    heap, (starts_a[i] - starts_b[next_j], i, next_j)
                )
        elif j > 0:
            next_j = j - 1
            heappush(heap, (starts_a[i] - starts_b[next_j], i, next_j))


def _group_intra_pairs(
    docs: Sequence[_Doc],
    index: dict[int, list[tuple[int, int]]],
    grouped: dict[tuple[str, ...], set[Location]],
) -> None:
    """Pair documents with certified periodic-run derivation.

    Positive and negative bonds suppress only contained probes.  A same-document
    virtual zero-alignment correspondence and real cross-document bonds license
    O(1) cores inside certified periodic runs; boundary probes always guard
    maximality and fall back to the real extension when necessary.
    """
    global PAIR_VISITS
    s = MIN_BLOCK_LINES

    def location(doc: _Doc, start: int, end: int) -> Location:
        return Location(doc.path, doc.provenance[start], doc.provenance[end - 1], doc.label)

    def inside(interval: tuple[int, int], start: int, length: int = s) -> bool:
        return interval[0] <= start and start + length <= interval[1]

    def contains(outer: tuple[int, int], inner: tuple[int, int]) -> bool:
        return outer[0] <= inner[0] and inner[1] <= outer[1]

    inventories = {id(doc): _certified_run_inventory(doc) for doc in docs}

    positive_by_key: dict[tuple[int, int, int], list[dict]] = {}
    positive_by_pair: dict[tuple[int, int], list[dict]] = {}
    negative_by_key: dict[tuple[int, int, int], list[dict]] = {}

    def contained(record: dict, doc_a: _Doc, start_a: int,
                  doc_b: _Doc, start_b: int) -> bool:
        line_a = doc_a.provenance[start_a]
        end_line_a = doc_a.provenance[start_a + s - 1]
        line_b = doc_b.provenance[start_b]
        end_line_b = doc_b.provenance[start_b + s - 1]
        old_a = record["loc_a"]
        old_b = record["loc_b"]
        return (
            old_a.start_line <= line_a and end_line_a <= old_a.end_line
            and old_b.start_line <= line_b and end_line_b <= old_b.end_line
        )

    def choose_run(record: dict) -> tuple[int, int, int] | None:
        d0 = record["d0"]
        doc = docs[record["doc_b"]]
        for run in inventories[id(doc)]:
            start, period, length = run
            if d0 % period:
                continue
            if contains((start, start + length), record["interval_b"]):
                return run
        return None

    def emit_match(key, pair, block, loc_a, loc_b, interval_a, interval_b,
                   start_a, start_b, real):
        grouped.setdefault(block, set()).update((loc_a, loc_b))
        record = {
            "block": block, "loc_a": loc_a, "loc_b": loc_b,
            "interval_a": interval_a, "interval_b": interval_b,
            "d0": start_b - start_a, "run": None, "real": real,
            "doc_a": pair[0], "doc_b": pair[1],
        }
        if real and pair[0] != pair[1]:
            record["run"] = choose_run(record)
        positive_by_key.setdefault(key, []).append(record)
        positive_by_pair.setdefault(pair, []).append(record)

    def emit_negative(key, doc_a, doc_b, interval_a, interval_b):
        negative_by_key.setdefault(key, []).append({
            "interval_a": interval_a, "interval_b": interval_b,
            "loc_a": location(doc_a, *interval_a),
            "loc_b": location(doc_b, *interval_b),
        })

    def failed_intervals(doc_a, start_a, doc_b, start_b, same_doc):
        """Recover the final intervals for a real None probe."""
        for offset in range(s):
            if not _scan_lines_equal(
                doc_a.texts[start_a + offset], doc_b.texts[start_b + offset]
            ):
                return (start_a, start_a + s), (start_b, start_b + s)
        end_a, end_b = start_a + s, start_b + s
        while (
            end_a < len(doc_a.texts) and end_b < len(doc_b.texts)
            and _scan_lines_equal(doc_a.texts[end_a], doc_b.texts[end_b])
        ):
            end_a += 1
            end_b += 1
        while (
            start_a > 0 and start_b > 0
            and _scan_lines_equal(doc_a.texts[start_a - 1], doc_b.texts[start_b - 1])
        ):
            start_a -= 1
            start_b -= 1
        return (start_a, end_a), (start_b, end_b)

    def real_probe(doc_a, start_a, doc_b, start_b):
        key = (doc_a, doc_b, start_a - start_b)
        pair = (doc_a, doc_b)
        match = _extend_match(
            docs[doc_a], start_a, docs[doc_b], start_b, same_doc=(doc_a == doc_b)
        )
        if match is not None:
            block, loc_a, loc_b = match
            interval_a = (
                bisect_left(docs[doc_a].provenance, loc_a.start_line),
                bisect_right(docs[doc_a].provenance, loc_a.end_line),
            )
            interval_b = (
                bisect_left(docs[doc_b].provenance, loc_b.start_line),
                bisect_right(docs[doc_b].provenance, loc_b.end_line),
            )
            emit_match(key, pair, block, loc_a, loc_b, interval_a, interval_b,
                       start_a, start_b, True)
        else:
            interval_a, interval_b = failed_intervals(
                docs[doc_a], start_a, docs[doc_b], start_b, doc_a == doc_b
            )
            emit_negative(key, docs[doc_a], docs[doc_b], interval_a, interval_b)

    def finish_core(key, pair, doc_a, doc_b, start_a, start_b,
                    core_start, core_end, same_doc):
        d = start_b - start_a
        left_match = (
            core_start > 0 and core_start + d > 0
            and _scan_lines_equal(
                doc_a.texts[core_start - 1], doc_b.texts[core_start + d - 1]
            )
        )
        right_match = (
            core_end < len(doc_a.texts) and core_end + d < len(doc_b.texts)
            and _scan_lines_equal(doc_a.texts[core_end], doc_b.texts[core_end + d])
        )
        if left_match or right_match:
            return "fallback"
        core = (core_start, core_end)
        shifted = (core_start + d, core_end + d)
        if core_end - core_start < s:
            emit_negative(key, doc_a, doc_b, core, shifted)
            return "recorded"
        if same_doc and not (core_end <= shifted[0] or shifted[1] <= core_start):
            emit_negative(key, doc_a, doc_b, core, shifted)
            return "recorded"
        block = tuple(doc_a.texts[core_start:core_end])
        loc_a = location(doc_a, core_start, core_end)
        loc_b = location(doc_b, shifted[0], shifted[1])
        emit_match(key, pair, block, loc_a, loc_b, core, shifted,
                   start_a, start_b, False)
        return "recorded"

    def derive_same(doc_idx, run, start_a, start_b):
        doc = docs[doc_idx]
        run_start, period, run_length = run
        d = start_b - start_a
        if d == 0 or d % period:
            return None
        interval = (run_start, run_start + run_length)
        if not inside(interval, start_a) or not inside(interval, start_b):
            return None
        core_start = max(interval[0], interval[0] - d)
        core_end = min(interval[1], interval[1] - d)
        if core_start >= core_end or not (core_start <= start_a < core_end):
            return None
        pair = (doc_idx, doc_idx)
        return finish_core(
            (doc_idx, doc_idx, start_a - start_b), pair, doc, doc,
            start_a, start_b, core_start, core_end, True,
        )

    def derive_cross(bond, start_a, start_b):
        if not bond["real"] or bond["run"] is None:
            return None
        run_start, period, run_length = bond["run"]
        run_interval = (run_start, run_start + run_length)
        d0 = bond["d0"]
        d = start_b - start_a
        if d == d0 or (d - d0) % period:
            return None
        doc_a = docs[bond["doc_a"]]
        doc_b = docs[bond["doc_b"]]
        if not inside(bond["interval_a"], start_a) or not inside(run_interval, start_b):
            return None
        core_start = max(
            bond["interval_a"][0], run_interval[0] - d, run_interval[0] - d0
        )
        core_end = min(
            bond["interval_a"][1], run_interval[1] - d, run_interval[1] - d0
        )
        if core_start >= core_end or not (core_start <= start_a < core_end):
            return None
        pair = (bond["doc_a"], bond["doc_b"])
        key = (pair[0], pair[1], start_a - start_b)
        return finish_core(
            key, pair, doc_a, doc_b, start_a, start_b,
            core_start, core_end, False,
        )

    def is_covered(doc_a, start_a, doc_b, start_b):
        key = (doc_a, doc_b, start_a - start_b)
        return any(
            contained(record, docs[doc_a], start_a, docs[doc_b], start_b)
            for record in positive_by_key.get(key, ())
        ) or any(
            contained(record, docs[doc_a], start_a, docs[doc_b], start_b)
            for record in negative_by_key.get(key, ())
        )

    def probe(doc_a, start_a, doc_b, start_b):
        global PAIR_VISITS, PAIR_ITERATIONS
        PAIR_ITERATIONS += 1
        key = (doc_a, doc_b, start_a - start_b)
        pair = (doc_a, doc_b)
        if is_covered(doc_a, start_a, doc_b, start_b):
            return
        PAIR_VISITS += 1
        if pair[0] == pair[1]:
            for run in inventories[id(docs[pair[0]])]:
                result = derive_same(pair[0], run, start_a, start_b)
                if result == "fallback":
                    break
                if result is not None:
                    return
        else:
            for bond in positive_by_pair.get(pair, ()):
                result = derive_cross(bond, start_a, start_b)
                if result == "fallback":
                    break
                if result is not None:
                    return
        real_probe(doc_a, start_a, doc_b, start_b)

    for entries in index.values():
        by_doc = {}
        for doc, start in entries:
            by_doc.setdefault(doc, []).append(start)
        for doc_a in by_doc:
            for doc_b in by_doc:
                if doc_a > doc_b:
                    continue
                starts_a = by_doc[doc_a]
                starts_b = by_doc[doc_b]
                same_doc = doc_a == doc_b
                diagonals = _alignment_diagonals(
                    starts_a, starts_b, same_doc=same_doc
                )
                if diagonals is None:
                    for _, i, j in _delta_ordered_pairs(
                        starts_a, starts_b, same_doc=same_doc
                    ):
                        start_a, start_b = starts_a[i], starts_b[j]
                        probe(doc_a, start_a, doc_b, start_b)
                    continue
                for diagonal, lower, upper, step in diagonals:
                    key = (doc_a, doc_b, starts_a[lower] - starts_b[lower + diagonal])
                    position = lower
                    while position <= upper:
                        records = list(positive_by_key.get(key, ())) + list(
                            negative_by_key.get(key, ())
                        )
                        covered = _coverage_ranges(
                            records, starts_a, starts_b, step, diagonal, lower, upper
                        )
                        skipped = False
                        for left, right in covered:
                            if left <= position <= right:
                                position = right + 1
                                skipped = True
                                break
                        if skipped:
                            continue
                        probe(doc_a, starts_a[position], doc_b, starts_b[position + diagonal])
                        position += 1


def _sorted_candidates(grouped: dict[tuple[str, ...], set[Location]]) -> list[Candidate]:
    candidates = [
        Candidate(lines=block, locations=tuple(sorted(locations)))
        for block, locations in grouped.items()
    ]
    candidates.sort(key=lambda c: (c.locations, c.lines))
    return candidates


def _collapse_file_set_candidates(candidates: list[Candidate]) -> list[Candidate]:
    """Merge locations only for identical block content.

    Candidates with different blocks remain distinct: a location range for a
    shorter or longer block must never be relabelled as another block.  The
    input to find_candidates is already grouped by block, but direct callers
    may provide multiple candidates for the same block; their locations are
    unioned without changing the block or splitting path families.
    """
    by_block: dict[tuple[str, ...], set[Location]] = {}
    for candidate in candidates:
        by_block.setdefault(candidate.lines, set()).update(candidate.locations)
    collapsed = [
        Candidate(block, tuple(sorted(locations)))
        for block, locations in by_block.items()
    ]
    collapsed.sort(key=lambda c: (c.locations, c.lines))
    return collapsed


def find_candidates(documents: Iterable[tuple[str, str]]) -> list[Candidate]:
    """Find duplicated blocks over (path, text) documents.

    Every block of MIN_BLOCK_LINES consecutive normalized lines occurring at
    two distinct, non-overlapping locations is a candidate; each candidate
    carries the block at its maximal extent with every location it occurs at,
    ordered by (path, start_line, end_line).
    """
    docs = [_doc_from_lines(path, text.splitlines()) for path, text in documents]
    index = _build_index(docs)
    grouped: dict[tuple[str, ...], set[Location]] = {}
    _group_intra_pairs(docs, index, grouped)
    return _collapse_file_set_candidates(_sorted_candidates(grouped))


PREVIEW_LINES = 3


def _exact_repeat_unit(block: tuple[str, ...]) -> tuple[str, ...] | None:
    """Return the smallest exact repeating unit of `block`, if it has one."""
    prefix = [0] * len(block)
    for i in range(1, len(block)):
        j = prefix[i - 1]
        while j and block[i] != block[j]:
            j = prefix[j - 1]
        if block[i] == block[j]:
            j += 1
        prefix[i] = j
    period = len(block) - prefix[-1]
    if period < len(block) and len(block) % period == 0:
        return block[:period]
    return None


def _diff_report_representatives(
    blocks: Iterable[tuple[str, ...]],
) -> set[tuple[str, ...]]:
    """Keep bounded shortest/longest representatives of exact-repeat families.

    Periodic diff alignments can produce a chain of nested repeated blocks.
    Keeping the shortest and longest content in each exact-repeat family bounds
    the final diff report without merging distinct non-repetitive blocks.
    """
    families: dict[tuple[str, ...], set[tuple[str, ...]]] = {}
    for block in blocks:
        unit = _exact_repeat_unit(block)
        families.setdefault(unit if unit is not None else block, set()).add(block)

    representatives: set[tuple[str, ...]] = set()
    for family in families.values():
        lengths = {len(block) for block in family}
        shortest = min(lengths)
        longest = max(lengths)
        representatives.update(
            block for block in family if len(block) in (shortest, longest)
        )
    return representatives


@dataclass(frozen=True)
class SkippedFile:
    """A named file that could not become a scan document, with its reason."""

    path: str
    reason: str


@dataclass(frozen=True)
class ScanReport:
    """Result of one completed scan: candidates, skips, identical-file groups."""

    candidates: tuple[Candidate, ...]
    skipped: tuple[SkippedFile, ...]
    identical: tuple[tuple[str, ...], ...] = ()  # content-hash groups of size >= 2


def _read_text(path: str) -> tuple[str | None, str | None]:
    """Read a file strictly as UTF-8; return (text, None) or (None, reason)."""
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read(), None
    except FileNotFoundError:
        return None, "not found"
    except UnicodeDecodeError:
        return None, "not decodable as text"
    except OSError as exc:
        return None, f"not readable ({exc.strerror or exc})"


def scan_files(paths: Iterable[str]) -> ScanReport:
    """Collect candidates over the named files (the --files mode corpus).

    Missing or non-decodable files are skipped and recorded with their reason;
    every other file becomes one document for find_candidates, which excludes
    self-overlapping locations while keeping disjoint pairs within one file.
    Content-identical files are deduplicated on their hash before pairing and
    reported as an identical-files warning group instead (a path passed twice
    is not a duplication -- review R1.F8). A completed scan is just this
    function returning -- it never raises for a bad file.
    """
    documents: list[tuple[str, str]] = []
    skipped: list[SkippedFile] = []
    groups: dict[str, list[str]] = {}
    for path in paths:
        text, reason = _read_text(path)
        if reason is not None:
            skipped.append(SkippedFile(path, reason))
            continue
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        if digest in groups:
            groups[digest].append(path)
        else:
            groups[digest] = [path]
            documents.append((path, text))
    return ScanReport(
        candidates=tuple(find_candidates(documents)),
        skipped=tuple(skipped),
        identical=tuple(tuple(g) for g in groups.values() if len(g) > 1),
    )


def _safe_render(text: str) -> str:
    """Make text printable on strict-UTF-8 stdout by replacing surrogates.

    Non-UTF-8 paths arrive as surrogateescape surrogates; printing one
    directly raises UnicodeEncodeError and loses the whole report (R1.F2).
    """
    if not _has_surrogates(text):
        return text
    return "".join(
        ch if not (0xD800 <= ord(ch) <= 0xDFFF) else f"\\u{ord(ch):04x}"
        for ch in text
    )


def render_report(report: ScanReport) -> str:
    """Render the shared report shape: one block per candidate, summary last.

    Each candidate block lists every location as path plus line range, then a
    preview of the shared block's first PREVIEW_LINES lines. Content-identical
    files follow as separate warning lines, then the closing summary names the
    candidate count (or the message "no duplicated blocks found" when clean,
    suffixed with "; identical files noted" when identical groups exist --
    review R2.F3) and notes each distinct skipped file once (duplicate skip
    inputs fold into one note). Paths are sanitized so a non-UTF-8 name
    renders as backslash-replaced text instead of crashing.
    """
    parts: list[str] = []
    for candidate in report.candidates:
        for loc in candidate.locations:
            parts.append(f"{_safe_render(loc.path)}:{loc.start_line}-{loc.end_line}{loc.label}")
        parts.extend(f"  {line}" for line in candidate.lines[:PREVIEW_LINES])
        parts.append("")
    for group in report.identical:
        parts.append("identical files: " + ", ".join(_safe_render(p) for p in group))
        parts.append("")
    parts.append(_summary_line(report))
    return "\n".join(parts)


def _summary_line(report: ScanReport) -> str:
    count = len(report.candidates)
    if count == 0:
        head = "no duplicated blocks found"
        if report.identical:
            head += "; identical files noted"
    else:
        head = f"{count} duplicated block{'' if count == 1 else 's'} found"
    if report.skipped:
        notes = ", ".join(
            f"{_safe_render(s.path)} ({s.reason})"
            for s in dict.fromkeys(report.skipped)
        )
        return f"{head}; skipped: {notes}"
    return head


# --- diff mode (issue #125) -------------------------------------------------
#
# --diff <base> [head] scans the added lines of one change against (a) the
# rest of the same change -- the intra-diff corpus, one document per hunk --
# and (b) the code that existed at base -- the base-tree corpus, streamed
# once via git ls-tree + git cat-file --batch. The scan is inverted: the
# window index is built from the change (small) and the base tree is never
# indexed, so memory stays proportional to the change plus hits, not to tree
# size. Base-side match locations carry the label " (base)".

_BASE_LABEL = " (base)"
_HUNK_HEADER = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


class GitError(RuntimeError):
    """A git invocation needed by diff mode failed (e.g. unknown revision)."""


def _run_git_bytes(repo: str, args: list[str]) -> bytes:
    proc = subprocess.run(["git", "-C", repo, *args], capture_output=True)
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").strip()
        raise GitError(detail or f"git {' '.join(args)} failed")
    return proc.stdout


def _diff_path(field: str) -> str:
    if field.startswith('"'):
        try:
            field = ast.literal_eval(field)
        except (SyntaxError, ValueError):
            field = field.strip('"')
    return field


def _has_surrogates(text: str) -> bool:
    return any(0xD800 <= ord(ch) <= 0xDFFF for ch in text)


def _parse_added_hunks(diff_text: str) -> tuple[list[_Doc], list[SkippedFile]]:
    """One document per hunk: its added lines with head-side line numbers.

    A hunk whose added lines are not decodable as text is skipped and noted
    (assumption A-2).
    """
    docs: list[_Doc] = []
    skipped: list[SkippedFile] = []
    path: str | None = None
    added: list[tuple[str, int]] = []
    in_hunk = False
    next_head = 0
    rem_old = rem_new = 0

    def flush() -> None:
        nonlocal added
        if path is not None and added:
            if any(_has_surrogates(t) for t, _ in added):
                skipped.append(SkippedFile(path, "not decodable as text"))
            else:
                docs.append(
                    _Doc(path, tuple(t for t, _ in added), tuple(n for _, n in added))
                )
        added = []

    for line in diff_text.splitlines():
        if in_hunk:
            if line.startswith("\\"):
                continue
            if line.startswith("+"):
                added.append((line[1:], next_head))
                next_head += 1
                rem_new -= 1
            elif line.startswith("-"):
                rem_old -= 1
            else:
                next_head += 1
                rem_old -= 1
                rem_new -= 1
            if rem_old <= 0 and rem_new <= 0:
                in_hunk = False
            continue
        if line.startswith("+++ "):
            flush()
            field = line[4:].split("\t", 1)[0]
            path = None if field == "/dev/null" else _diff_path(field)
        elif line.startswith("@@"):
            flush()
            match = _HUNK_HEADER.match(line)
            if match and path is not None:
                in_hunk = True
                next_head = int(match.group(3))
                rem_old = int(match.group(2) or 1)
                rem_new = int(match.group(4) or 1)
    flush()
    return docs, skipped


def _read_exactly(stream, count: int) -> bytes:
    chunks: list[bytes] = []
    while count > 0:
        chunk = stream.read(count)
        if not chunk:
            break
        chunks.append(chunk)
        count -= len(chunk)
    return b"".join(chunks)


def _iter_base_blobs(base: str, repo: str) -> Iterator[tuple[str, bytes]]:
    """Yield (path, raw bytes) of every blob in the base tree, streamed once."""
    listing = _run_git_bytes(
        repo, ["ls-tree", "-r", "-z", "--end-of-options", base]
    )
    entries: list[tuple[str, str]] = []
    for record in listing.split(b"\0"):
        if not record:
            continue
        meta, path = record.split(b"\t", 1)
        _mode, obj_type, sha = meta.split()
        if obj_type == b"blob":
            entries.append((path.decode("utf-8", "surrogateescape"), sha.decode("ascii")))
    if not entries:
        return
    proc = subprocess.Popen(
        ["git", "-C", repo, "cat-file", "--batch"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    assert proc.stdin is not None and proc.stdout is not None
    try:
        for path, sha in entries:
            proc.stdin.write(sha.encode("ascii") + b"\n")
            proc.stdin.flush()
            header = proc.stdout.readline().split()
            if len(header) != 3:  # "<sha> missing" -- defensive
                continue
            yield path, _read_exactly(proc.stdout, int(header[2]))
            _read_exactly(proc.stdout, 1)  # trailing newline
    finally:
        proc.stdin.close()
        proc.stdout.close()
        proc.wait()


def _certified_run_inventory(doc: _Doc) -> list[tuple[int, int, int]]:
    """Return certified fixed-period runs with linearly bounded work.

    Only a fixed number of periods are inventoried.  The real probe remains
    the fallback for every other alignment, so omitting a run cannot hide a
    duplicate.  All normalized-line comparisons go through the scan counter.
    """
    texts = doc.texts
    n = len(texts)
    if n < 2:
        return []
    max_period = min(n // 2, _INVENTORY_PERIOD_LIMIT)
    result: list[tuple[int, int, int]] = []
    for period in range(1, max_period + 1):
        start = None
        for i in range(n - period):
            if _scan_lines_equal(texts[i], texts[i + period]):
                if start is None:
                    start = i
            elif start is not None:
                if i - start >= period:
                    result.append((start, period, i - start + period))
                start = None
        if start is not None and n - period - start >= period:
            result.append((start, period, n - start))
    return result


def _group_base_side_pairs(
    change_docs: Sequence[_Doc],
    index: dict[int, list[tuple[int, int]]],
    base_doc: _Doc,
    grouped: dict[tuple[str, ...], set[Location]],
    inventories: dict[int, list[tuple[int, int, int]]],
    base_inventory: list[tuple[int, int, int]] | None,
) -> None:
    """Pair one streamed base document with the change-side fingerprint index."""
    global PAIR_VISITS
    s = MIN_BLOCK_LINES

    def get_base_inventory() -> list[tuple[int, int, int]]:
        nonlocal base_inventory
        if base_inventory is None:
            base_inventory = inventories.get(id(base_doc))
        if base_inventory is None:
            base_inventory = _certified_run_inventory(base_doc)
        return base_inventory

    positive_by_key: dict[tuple[int, int], list[dict]] = {}
    positive_by_pair: dict[int, list[dict]] = {}
    negative_by_key: dict[tuple[int, int], list[dict]] = {}

    def location(doc: _Doc, start: int, end: int) -> Location:
        return Location(doc.path, doc.provenance[start], doc.provenance[end - 1], doc.label)

    def inside(interval: tuple[int, int], start: int, length: int = s) -> bool:
        return interval[0] <= start and start + length <= interval[1]

    def contains(outer: tuple[int, int], inner: tuple[int, int]) -> bool:
        return outer[0] <= inner[0] and inner[1] <= outer[1]

    def contained(record: dict, doc_a: _Doc, start_a: int,
                  doc_b: _Doc, start_b: int) -> bool:
        line_a = doc_a.provenance[start_a]
        end_line_a = doc_a.provenance[start_a + s - 1]
        line_b = doc_b.provenance[start_b]
        end_line_b = doc_b.provenance[start_b + s - 1]
        old_a = record["loc_a"]
        old_b = record["loc_b"]
        return (
            old_a.start_line <= line_a and end_line_a <= old_a.end_line
            and old_b.start_line <= line_b and end_line_b <= old_b.end_line
        )

    def choose_run(record: dict) -> tuple[int, int, int] | None:
        d0 = record["d0"]
        for run in get_base_inventory():
            start, period, length = run
            if d0 % period:
                continue
            if contains((start, start + length), record["interval_b"]):
                return run
        return None

    def emit_match(key, doc_idx, block, loc_a, loc_b, interval_a, interval_b,
                   start_a, start_b, real):
        grouped.setdefault(block, set()).update((loc_a, loc_b))
        record = {
            "block": block, "loc_a": loc_a, "loc_b": loc_b,
            "interval_a": interval_a, "interval_b": interval_b,
            "d0": start_b - start_a, "run": None, "real": real,
            "doc_idx": doc_idx,
        }
        if real and change_docs[doc_idx] is not base_doc:
            record["run"] = choose_run(record)
        positive_by_key.setdefault(key, []).append(record)
        positive_by_pair.setdefault(doc_idx, []).append(record)

    def emit_negative(key, doc_idx, interval_a, interval_b):
        negative_by_key.setdefault(key, []).append({
            "interval_a": interval_a, "interval_b": interval_b,
            "loc_a": location(change_docs[doc_idx], *interval_a),
            "loc_b": location(base_doc, *interval_b),
        })

    def failed_intervals(doc_a, start_a, doc_b, start_b):
        for offset in range(s):
            if not _scan_lines_equal(
                doc_a.texts[start_a + offset], doc_b.texts[start_b + offset]
            ):
                return (start_a, start_a + s), (start_b, start_b + s)
        end_a, end_b = start_a + s, start_b + s
        while (
            end_a < len(doc_a.texts) and end_b < len(doc_b.texts)
            and _scan_lines_equal(doc_a.texts[end_a], doc_b.texts[end_b])
        ):
            end_a += 1
            end_b += 1
        while (
            start_a > 0 and start_b > 0
            and _scan_lines_equal(doc_a.texts[start_a - 1], doc_b.texts[start_b - 1])
        ):
            start_a -= 1
            start_b -= 1
        return (start_a, end_a), (start_b, end_b)

    def real_probe(doc_idx, start_a, start_b):
        key = (doc_idx, start_a - start_b)
        doc_a = change_docs[doc_idx]
        same_doc = doc_a is base_doc
        match = _extend_match(doc_a, start_a, base_doc, start_b, same_doc=same_doc)
        if match is not None:
            block, loc_a, loc_b = match
            interval_a = (
                bisect_left(doc_a.provenance, loc_a.start_line),
                bisect_right(doc_a.provenance, loc_a.end_line),
            )
            interval_b = (
                bisect_left(base_doc.provenance, loc_b.start_line),
                bisect_right(base_doc.provenance, loc_b.end_line),
            )
            emit_match(key, doc_idx, block, loc_a, loc_b, interval_a, interval_b,
                       start_a, start_b, True)
        elif same_doc:
            interval_a, interval_b = failed_intervals(doc_a, start_a, base_doc, start_b)
            emit_negative(key, doc_idx, interval_a, interval_b)
        else:
            emit_negative(key, doc_idx, (start_a, start_a + s), (start_b, start_b + s))

    def finish_core(key, doc_idx, start_a, start_b, core_start, core_end, same_doc):
        doc_a = change_docs[doc_idx]
        d = start_b - start_a
        left_match = (
            core_start > 0 and core_start + d > 0
            and _scan_lines_equal(
                doc_a.texts[core_start - 1], base_doc.texts[core_start + d - 1]
            )
        )
        right_match = (
            core_end < len(doc_a.texts) and core_end + d < len(base_doc.texts)
            and _scan_lines_equal(doc_a.texts[core_end], base_doc.texts[core_end + d])
        )
        if left_match or right_match:
            return "fallback"
        core = (core_start, core_end)
        shifted = (core_start + d, core_end + d)
        if core_end - core_start < s:
            emit_negative(key, doc_idx, core, shifted)
            return "recorded"
        if same_doc and not (core_end <= shifted[0] or shifted[1] <= core_start):
            emit_negative(key, doc_idx, core, shifted)
            return "recorded"
        block = tuple(doc_a.texts[core_start:core_end])
        loc_a = location(doc_a, core_start, core_end)
        loc_b = location(base_doc, shifted[0], shifted[1])
        emit_match(key, doc_idx, block, loc_a, loc_b, core, shifted,
                   start_a, start_b, False)
        return "recorded"

    def derive_same(run, doc_idx, start_a, start_b):
        run_start, period, run_length = run
        d = start_b - start_a
        if d == 0 or d % period:
            return None
        interval = (run_start, run_start + run_length)
        if not inside(interval, start_a) or not inside(interval, start_b):
            return None
        core_start = max(interval[0], interval[0] - d)
        core_end = min(interval[1], interval[1] - d)
        if core_start >= core_end or not (core_start <= start_a < core_end):
            return None
        return finish_core(
            (doc_idx, start_a - start_b), doc_idx, start_a, start_b,
            core_start, core_end, True,
        )

    def derive_cross(bond, start_a, start_b):
        if not bond["real"] or bond["run"] is None:
            return None
        run_start, period, run_length = bond["run"]
        run_interval = (run_start, run_start + run_length)
        d0 = bond["d0"]
        d = start_b - start_a
        if d == d0 or (d - d0) % period:
            return None
        doc_a = change_docs[bond["doc_idx"]]
        if not inside(bond["interval_a"], start_a) or not inside(run_interval, start_b):
            return None
        core_start = max(
            bond["interval_a"][0], run_interval[0] - d, run_interval[0] - d0
        )
        core_end = min(
            bond["interval_a"][1], run_interval[1] - d, run_interval[1] - d0
        )
        if core_start >= core_end or not (core_start <= start_a < core_end):
            return None
        return finish_core(
            (bond["doc_idx"], start_a - start_b), bond["doc_idx"],
            start_a, start_b, core_start, core_end, False,
        )

    def is_covered(doc_idx, start_a, start_b):
        key = (doc_idx, start_a - start_b)
        doc_a = change_docs[doc_idx]
        return any(
            contained(record, doc_a, start_a, base_doc, start_b)
            for record in positive_by_key.get(key, ())
        ) or any(
            contained(record, doc_a, start_a, base_doc, start_b)
            for record in negative_by_key.get(key, ())
        )

    def probe(doc_idx, start_a, start_b):
        global PAIR_VISITS, PAIR_ITERATIONS
        PAIR_ITERATIONS += 1
        key = (doc_idx, start_a - start_b)
        doc_a = change_docs[doc_idx]
        if is_covered(doc_idx, start_a, start_b):
            return
        PAIR_VISITS += 1
        if doc_a is base_doc:
            for run in get_base_inventory():
                result = derive_same(run, doc_idx, start_a, start_b)
                if result == "fallback":
                    break
                if result is not None:
                    return
        else:
            for bond in positive_by_pair.get(doc_idx, ()):
                result = derive_cross(bond, start_a, start_b)
                if result == "fallback":
                    break
                if result is not None:
                    return
        real_probe(doc_idx, start_a, start_b)

    hashes = [line_hash(t) for t in base_doc.texts]
    base_starts = {}
    for start_b in _canonical_window_starts(base_doc.texts):
        fingerprint = window_fingerprint(hashes, start_b)
        base_starts.setdefault(fingerprint, []).append(start_b)

    for fingerprint, hits in index.items():
        starts_b = base_starts.get(fingerprint)
        if not starts_b:
            continue
        by_doc = {}
        for doc_idx, start_a in hits:
            by_doc.setdefault(doc_idx, []).append(start_a)
        for doc_idx, starts_a in by_doc.items():
            starts_a.sort()
            same_doc = change_docs[doc_idx] is base_doc
            diagonals = _alignment_diagonals(
                starts_a, starts_b, same_doc=same_doc, ordered=True
            )
            if diagonals is None:
                for _, i, j in _delta_ordered_pairs(
                    starts_a, starts_b, same_doc=same_doc, ordered=True
                ):
                    start_a, start_b = starts_a[i], starts_b[j]
                    probe(doc_idx, start_a, start_b)
                continue
            for diagonal, lower, upper, step in diagonals:
                key = (doc_idx, starts_a[lower] - starts_b[lower + diagonal])
                position = lower
                while position <= upper:
                    records = list(positive_by_key.get(key, ())) + list(
                        negative_by_key.get(key, ())
                    )
                    covered = _coverage_ranges(
                        records, starts_a, starts_b, step, diagonal, lower, upper
                    )
                    skipped = False
                    for left, right in covered:
                        if left <= position <= right:
                            position = right + 1
                            skipped = True
                            break
                    if skipped:
                        continue
                    probe(doc_idx, starts_a[position], starts_b[position + diagonal])
                    position += 1


def scan_diff(base: str, head: str | None = None, *, repo: str = ".") -> ScanReport:
    """Collect candidates for --diff base [head] (the change against base).

    The corpus is the added lines of `git diff --unified=0 base [head]`, one
    document per hunk with head-side line numbers, with the head defaulting
    to the working tree (assumption A-3). They match each other (intra-diff
    copy-paste, self-overlap excluded) and the base tree, which is streamed
    once and never indexed (inverted scan). Every base-side location carries
    the label " (base)"; base files failing strict UTF-8 decoding are treated
    as binary: skipped and noted (assumption A-2). A bad revision raises
    GitError -- the internal-error path. Base-side probes deduplicate maximal
    bonds, and exact-repeat report families retain bounded representatives.
    """
    for revision in (base, head):
        if revision is not None and revision.startswith("-"):
            raise GitError(f"invalid revision: {revision}")
    diff_args = [
        "diff", "--unified=0", "--no-color", "--no-prefix",
        "--end-of-options", base,
    ]
    if head is not None:
        diff_args.append(head)
    diff_args.append("--")
    diff_text = _run_git_bytes(repo, diff_args).decode("utf-8", "surrogateescape")
    change_docs, skipped = _parse_added_hunks(diff_text)

    grouped: dict[tuple[str, ...], set[Location]] = {}
    index = _build_index(change_docs)
    _group_intra_pairs(change_docs, index, grouped)
    inventories = {id(doc): _certified_run_inventory(doc) for doc in change_docs}

    for path, raw in _iter_base_blobs(base, repo):
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            skipped.append(SkippedFile(path, "not decodable as text"))
            continue
        base_doc = _doc_from_lines(path, text.splitlines(), label=_BASE_LABEL)
        _group_base_side_pairs(
            change_docs, index, base_doc, grouped, inventories, None
        )

    # Keep _group_intra_pairs semantics intact, but bound repetitive content
    # families in the final diff report.
    representatives = _diff_report_representatives(grouped)
    for block in list(grouped):
        if block not in representatives:
            del grouped[block]

    return ScanReport(
        candidates=tuple(_sorted_candidates(grouped)),
        skipped=tuple(dict.fromkeys(skipped)),
    )


# --- CLI (issue #125) -------------------------------------------------------
#
# Exit contract: a completed scan exits 0 regardless of findings -- the
# checker is advisory, never a gate. A usage error exits nonzero (argparse).
# An internal error -- a bad revision, an unreadable input -- is reported on
# stderr and exits nonzero.


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="duplicate_check.py",
        description="Advisory duplicate-block checker: reports, never gates.",
    )
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument(
        "--diff",
        nargs="+",
        metavar="REV",
        help="scan the added lines of the change from base REV (to HEAD, or "
        "the working tree) against the base tree and the rest of the change",
    )
    modes.add_argument(
        "--files",
        nargs="+",
        metavar="PATH",
        help="scan the named files against each other",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run one scan from the command line; return the process exit code."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.diff is not None and len(args.diff) > 2:
        parser.error("--diff takes a base revision and an optional head revision")
    try:
        if args.diff is not None:
            base, *rest = args.diff
            report = scan_diff(base, rest[0] if rest else None)
        else:
            report = scan_files(args.files)
    except (GitError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(render_report(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())