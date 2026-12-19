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


def write_file(tmp_path, name, lines):
    path = tmp_path / name
    path.write_text(render(lines), encoding="utf-8")
    return str(path)


# claim: issue-125-SC-3/2/test_file_set_names_both_locations_for_a_shared_block
# claim text: two named files sharing a 6-normalized-line block scanned in
#   file-set mode yield one candidate naming both file locations with line ranges
# scenario: Scenario: Candidate reported for a pair in file-set mode
#   Given two named files sharing a 6-normalized-line block
#   When the maintainer runs the checker with --files file1 file2
#   Then a candidate is reported naming both file locations and line ranges
#   And the run exits 0
def test_file_set_names_both_locations_for_a_shared_block(tmp_path):
    a = write_file(tmp_path, "a.txt", BLOCK)
    b = write_file(tmp_path, "b.txt", BLOCK)
    report = dc.scan_files([a, b])
    assert len(report.candidates) == 1
    (candidate,) = report.candidates
    assert candidate.lines == tuple(BLOCK)
    assert locs(candidate) == [(a, 1, 8), (b, 1, 8)]


# claim: issue-125-SC-3/2/test_file_set_disjoint_copies_within_one_file_are_a_pair
# claim text: file-set mode counts two disjoint copies of a block within one
#   named file as a pair naming both locations (assumption A-1), while a copy
#   overlapping its own location stays excluded by the core
# scenario: Scenario: Candidate reported for a pair in file-set mode
#   Given two named files sharing a 6-normalized-line block
#   When the maintainer runs the checker with --files file1 file2
#   Then a candidate is reported naming both file locations and line ranges
def test_file_set_disjoint_copies_within_one_file_are_a_pair(tmp_path):
    a = write_file(tmp_path, "a.txt", BLOCK + ["# separator line"] + BLOCK)
    report = dc.scan_files([a])
    assert len(report.candidates) == 1
    (candidate,) = report.candidates
    assert candidate.lines == tuple(BLOCK)
    assert locs(candidate) == [(a, 1, 8), (a, 10, 17)]


# claim: issue-125-SC-4/3/test_report_shows_locations_preview_and_closing_summary
# claim text: the report lists every location as path plus line range, a
#   preview of the shared block's first lines only, and ends with a closing
#   summary of the candidate count
# scenario: Scenario: Report shows locations, preview and closing summary
#   Given a scan that finds candidates
#   When the maintainer runs the checker
#   Then each candidate block carries every location as path with line range
#   And a preview of the shared block first lines
#   And the report ends with a closing summary of the candidate count
def test_report_shows_locations_preview_and_closing_summary(tmp_path):
    a = write_file(tmp_path, "a.txt", BLOCK)
    b = write_file(tmp_path, "b.txt", BLOCK)
    assert dc.render_report(dc.scan_files([a, b])) == "\n".join([
        f"{a}:1-8",
        f"{b}:1-8",
        "  alpha line one",
        "  bravo line two",
        "  charlie line three",
        "",
        "1 duplicated block found",
    ])


# claim: issue-125-EXT-1/E1/test_skip_missing_or_undecodable_file_is_noted
# claim text: in file-set mode a missing or non-UTF-8 file is skipped, the
#   closing summary notes both skips, and the scan still completes over the
#   remaining files
# scenario: Scenario: Missing or undecodable file is skipped and noted
#   Given a named file that is missing or not decodable as text
#   When the maintainer runs the checker with --files
#   Then the file is skipped
#   And the summary notes the skip
#   And the scan completes with exit 0
def test_skip_missing_or_undecodable_file_is_noted(tmp_path):
    a = write_file(tmp_path, "a.txt", BLOCK)
    b = write_file(tmp_path, "b.txt", BLOCK)
    missing = str(tmp_path / "missing.txt")
    binary = tmp_path / "binary.dat"
    binary.write_bytes(b"\xff\xfe\x00 not utf-8 \xfa")
    report = dc.scan_files([a, missing, str(binary), b])
    assert len(report.candidates) == 1
    assert [(s.path, s.reason) for s in report.skipped] == [
        (missing, "not found"),
        (str(binary), "not decodable as text"),
    ]
    assert dc.render_report(report).endswith(
        f"1 duplicated block found; skipped: "
        f"{missing} (not found), {binary} (not decodable as text)"
    )


# claim: issue-125-EXT-2/E2/test_clean_file_set_reports_no_duplicated_blocks_found
# claim text: a file set with no repeated 6-normalized-line block renders the
#   message "no duplicated blocks found" and the scan completes
# scenario: Scenario: Clean scan reports "no duplicated blocks found"
#   Given a diff or file set with no repeated block of 6 normalized lines
#   When the maintainer runs the checker
#   Then the report says "no duplicated blocks found"
#   And the run exits 0
def test_clean_file_set_reports_no_duplicated_blocks_found(tmp_path):
    a = write_file(tmp_path, "a.txt", BLOCK[:6])
    b = write_file(tmp_path, "b.txt", BLOCK[2:8])
    report = dc.scan_files([a, b])
    assert report.candidates == ()
    assert dc.render_report(report) == "no duplicated blocks found"
