"""Tests for duplicate_check.py — detection core (issue #125).

Run: python3 -m pytest -q test_duplicate_check.py
"""

import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(__file__))
import duplicate_check as dc  # noqa: E402

BLOCK = [
    "alpha line one",
    "bravo line two",
    "charlie line three",
    "delta line four",
    "echo line five",
    "foxtrot line six",
    "golf line seven",
    "hotel line eight",
]


def render(lines):
    return "\n".join(lines) + "\n"


def locs(candidate):
    return [(loc.path, loc.start_line, loc.end_line) for loc in candidate.locations]


def test_normalizer_drops_blank_and_short_lines_with_provenance():
    raw = ["  alpha one  ", "", "   ", "ab", "x", "bravo two", "cd"]
    assert dc.normalize_lines(raw) == [("alpha one", 1), ("bravo two", 6)]


def test_normalization_fingerprints_are_stable_across_processes():
    code = ("import duplicate_check as dc;"
            " print(dc.window_fingerprint([dc.line_hash('alpha one'), dc.line_hash('bravo two')], 0))")
    runs = []
    for seed in ("1", "424242"):
        env = dict(os.environ, PYTHONHASHSEED=seed)
        out = subprocess.run(
            [sys.executable, "-c", code], cwd=os.path.dirname(__file__),
            env=env, capture_output=True, text=True, check=True,
        )
        runs.append(out.stdout.strip())
    assert runs[0] == runs[1]
    assert runs[0] != ""


# claim: issue-125-DATA-1/DATA-1/test_normalization_keeps_match_whole_across_formatting_noise
# claim text: two occurrences of a block that differ only in formatting noise
#   (trailing whitespace, blank lines, lines shorter than 4 characters) are one
#   candidate covering the whole matching region, reported at original line numbers
# scenario: Scenario: Normalization keeps a match whole across formatting noise
#   Given two occurrences of a block that differ only in trailing whitespace
#   And one occurrence interleaves blank lines and 2-character lines
#   When the maintainer runs the checker
#   Then one candidate covers the whole matching region
def test_normalization_keeps_match_whole_across_formatting_noise():
    clean = render(BLOCK)
    noisy = render([
        "  alpha line one   ",
        "",
        "xy",
        "bravo line two",
        "   ",
        "charlie line three ",
        "delta line four",
        "q",
        "echo line five",
        "",
        " foxtrot line six",
        "zz",
        "  golf line seven  ",
        "hotel line eight",
    ])
    candidates = dc.find_candidates([("clean.txt", clean), ("noisy.txt", noisy)])
    assert len(candidates) == 1
    (candidate,) = candidates
    assert candidate.lines == tuple(BLOCK)
    assert locs(candidate) == [("clean.txt", 1, 8), ("noisy.txt", 1, 14)]


# claim: issue-125-BR-1/BVR-1/test_threshold_six_normalized_lines_report_a_candidate
# claim text: a block of 6 consecutive normalized lines occurring at two distinct
#   locations is reported as a candidate naming both locations with line ranges
# scenario: Scenario Outline: Threshold boundary at 6 normalized lines
#   Given a block of 6 consecutive normalized lines occurs at two distinct locations
#   When the maintainer runs the checker
#   Then a candidate is reported
def test_threshold_six_normalized_lines_report_a_candidate():
    six = render(BLOCK[:6])
    candidates = dc.find_candidates([("a.txt", six), ("b.txt", six)])
    assert len(candidates) == 1
    (candidate,) = candidates
    assert candidate.lines == tuple(BLOCK[:6])
    assert locs(candidate) == [("a.txt", 1, 6), ("b.txt", 1, 6)]


# claim: issue-125-BR-1/BVR-1/test_threshold_five_normalized_lines_report_no_candidate
# claim text: a block of 5 consecutive normalized lines occurring at two distinct
#   locations is below the candidate threshold and produces no candidate
# scenario: Scenario Outline: Threshold boundary at 6 normalized lines
#   Given a block of 5 consecutive normalized lines occurs at two distinct locations
#   When the maintainer runs the checker
#   Then no candidate is reported
def test_threshold_five_normalized_lines_report_no_candidate():
    five = render(BLOCK[:5])
    assert dc.find_candidates([("a.txt", five), ("b.txt", five)]) == []


# claim: issue-125-BR-2/BVR-2/test_overlap_self_overlapping_copy_is_not_a_candidate
# claim text: a block overlapping a copy of itself within one location is never
#   a candidate against its own location
# scenario: Scenario: A block is never a candidate against its own location
#   Given one added region where a block overlaps a copy of itself
#   When the maintainer runs the checker
#   Then no candidate is reported for the overlapping part
def test_overlap_self_overlapping_copy_is_not_a_candidate():
    text = render(["same repeated line"] * 7)
    assert dc.find_candidates([("a.txt", text)]) == []