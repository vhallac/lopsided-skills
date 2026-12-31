"""Tests for duplicate_check.py — detection core (issue #125).

Run (pytest is not installed ambiently; uv fetches it):
    uv run --with pytest test_duplicate_check.py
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
# scenario: Scenario: Threshold boundary below 6 normalized lines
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
def test_file_set_names_both_locations_for_a_shared_block(tmp_path):
    a = write_file(tmp_path, "a.txt", BLOCK)
    # R1.F8: byte-identical files are now an identical-files warning, so the
    # shared-block pair fixture carries a trailing marker line to stay distinct.
    b = write_file(tmp_path, "b.txt", BLOCK + ["# b marker line"])
    report = dc.scan_files([a, b])
    assert len(report.candidates) == 1
    (candidate,) = report.candidates
    assert candidate.lines == tuple(BLOCK)
    assert locs(candidate) == [(a, 1, 8), (b, 1, 8)]


# claim: issue-125-SC-3/2/test_file_set_disjoint_copies_within_one_file_are_a_pair
# claim text: file-set mode counts two disjoint copies of a block within one
#   named file as a pair naming both locations (assumption A-1), while a copy
#   overlapping its own location stays excluded by the core
# scenario: Scenario: Disjoint copies within one named file are a pair
#   Given one named file containing two disjoint copies of a 6-normalized-line block
#   When the maintainer runs the checker with --files on that file
#   Then one candidate is reported naming both locations with line ranges
def test_file_set_disjoint_copies_within_one_file_are_a_pair(tmp_path):
    a = write_file(tmp_path, "a.txt", BLOCK + ["# separator line"] + BLOCK)
    report = dc.scan_files([a])
    assert len(report.candidates) == 1
    (candidate,) = report.candidates
    assert candidate.lines == tuple(BLOCK)
    assert locs(candidate) == [(a, 1, 8), (a, 10, 17)]


# claim: issue-125-PR3:R3.F1/PR3:R3.F1/test_adjacent_copies_within_one_file_are_paired
# claim text: adjacent disjoint copies of a 6+-line block within one file are
#   reported as one duplicated block naming both line ranges, with exit code 0
#   and a non-clean summary
# scenario: Scenario: Adjacent copies within one file are paired (R3.F1)
#   Given a file whose normalized lines contain a 6+-line block twice, directly adjacent
#   When the maintainer runs the checker with --files
#   Then one duplicated block is reported naming both locations with line ranges
#   And the exit code is 0 with a non-clean summary
def test_adjacent_copies_within_one_file_are_paired(tmp_path):
    path = write_file(tmp_path, "adjacent.txt", BLOCK + BLOCK)
    proc = run_cli(["--files", path], tmp_path)
    assert proc.returncode == 0
    assert "adjacent.txt:1-8" in proc.stdout
    assert "adjacent.txt:9-16" in proc.stdout
    assert proc.stdout.strip().endswith("1 duplicated block found")


# claim: issue-125-PR3:R3.F1/PR3:R3.F1/test_blank_line_separated_copies_within_one_file_are_paired
# claim text: copies of a 6+-line block separated only by blank lines within
#   one file are reported with both original line ranges
# scenario: Scenario: Blank-line-separated copies within one file are paired (R3.F1)
#   Given a file whose normalized lines contain a 6+-line block twice, separated only by blank lines
#   When the maintainer runs the checker with --files
#   Then one duplicated block is reported naming both locations with line ranges
def test_blank_line_separated_copies_within_one_file_are_paired(tmp_path):
    path = write_file(tmp_path, "blank-separated.txt", BLOCK + ["", "   "] + BLOCK)
    proc = run_cli(["--files", path], tmp_path)
    assert proc.returncode == 0
    assert "blank-separated.txt:1-8" in proc.stdout
    assert "blank-separated.txt:11-18" in proc.stdout
    assert proc.stdout.strip().endswith("1 duplicated block found")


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
    b = write_file(tmp_path, "b.txt", BLOCK + ["# b marker line"])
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
# claim text: a missing or non-UTF-8 file is skipped and the skip is noted while
#   the scan still completes over the remaining files — in file-set mode for
#   named files, and in diff mode for base-tree blobs failing strict UTF-8
#   decoding, which are treated as binary (assumption A-2)
# scenario: Scenario: Missing or undecodable file is skipped and noted
#   Given a named file that is missing or not decodable as text
#   When the maintainer runs the checker with --files
#   Then the file is skipped
#   And the summary notes the skip
def test_skip_missing_or_undecodable_file_is_noted(tmp_path):
    a = write_file(tmp_path, "a.txt", BLOCK)
    b = write_file(tmp_path, "b.txt", BLOCK + ["# b marker line"])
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
    proc = run_cli(["--files", a, b], tmp_path)
    assert proc.returncode == 0
    assert proc.stdout.strip() == "no duplicated blocks found"


# Regression pins for review R1.F8: identical file-set inputs deduplicate on
# content hash and identical files get a separate warning instead of a
# one-location pseudo-candidate.
# claim: issue-125-EXT-5/E1/test_identical_paths_passed_twice_warn_instead_of_candidate
# claim text: the same path passed twice in the file set is noted as identical
#   rather than paired -- duplicate input dedupes to an identical-files warning
#   (review R1.F8)
# scenario: Scenario: the same path passed twice is warned instead of paired
#   Given one file whose path is passed twice in the file set
#   When the maintainer runs the checker with --files file file
#   Then the duplicate input is noted as identical
#   And no candidate pair is reported
def test_identical_paths_passed_twice_warn_instead_of_candidate(tmp_path):
    a = write_file(tmp_path, "a.txt", BLOCK)
    report = dc.scan_files([a, a])
    assert report.candidates == ()
    assert report.identical == ((a, a),)
    assert dc.render_report(report) == (
        f"identical files: {a}, {a}\n\nno duplicated blocks found; "
        "identical files noted"
    )


# claim: issue-125-EXT-5/E1/test_byte_identical_files_warn_instead_of_candidates
# claim text: byte-identical inputs within a scanned file set are warned as
#   identical and never paired; the clean-scan summary carries the corrected
#   line "no duplicated blocks found; identical files noted" (review R2.F3)
# scenario: Scenario: byte-identical files are warned instead of paired
#   Given two byte-identical files in the scanned file set
#   When the maintainer runs the checker with --files file1 file2
#   Then the files are noted as identical
#   And no candidate pair is reported
#   And the summary reads "no duplicated blocks found; identical files noted"
def test_byte_identical_files_warn_instead_of_candidates(tmp_path):
    a = write_file(tmp_path, "a.txt", BLOCK)
    b = write_file(tmp_path, "b.txt", BLOCK)
    report = dc.scan_files([a, b])
    assert report.candidates == ()
    assert report.identical == ((a, b),)
    assert dc.render_report(report).endswith(
        "no duplicated blocks found; identical files noted"
    )


# claim: issue-125-EXT-1/E3/test_duplicate_skip_notes_fold_into_one
# claim text: a skip input repeated in the file set notes its skip once --
#   duplicate skip notes fold into one note in the closing summary (review R2.F3)
# scenario: Scenario: repeated skip notes fold into one
#   Given a missing path passed twice in the file set
#   When the maintainer runs the checker with --files missing missing
#   Then the summary notes the skip once
def test_duplicate_skip_notes_fold_into_one(tmp_path):
    missing = str(tmp_path / "missing.txt")
    proc = run_cli(["--files", missing, missing], tmp_path)
    assert proc.returncode == 0
    assert proc.stdout.strip() == (
        f"no duplicated blocks found; skipped: {missing} (not found)"
    )


# claim: issue-125-EXT-6/E1/test_identical_dedupe_keeps_unique_file_candidates
# claim text: content-hash dedup collapses identical inputs while pairs shared
#   by unique files are still reported (review R1.F8)
# scenario: Scenario: identical inputs collapse while unique pairs survive
#   Given a file set where two inputs are byte-identical and a third file contains two disjoint copies of a block
#   When the maintainer runs the checker with --files
#   Then the identical inputs are noted once
#   And the candidate for the third file's shared block is still reported
def test_identical_dedupe_keeps_unique_file_candidates(tmp_path):
    a = write_file(tmp_path, "a.txt", BLOCK)
    other = ["xray unique one", "yankee unique two", "zulu unique three",
             "alpha unique four", "bravo unique five", "charlie unique six",
             "delta unique seven", "echo unique eight"]
    unique = write_file(tmp_path, "u.txt", other + ["# separator line"] + other)
    report = dc.scan_files([a, unique, a])
    assert len(report.candidates) == 1
    (candidate,) = report.candidates
    assert locs(candidate) == [(unique, 1, 8), (unique, 10, 17)]
    assert report.identical == ((a, a),)


def run_git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True, capture_output=True, text=True,
    ).stdout.strip()


def commit_all(repo, message):
    run_git(repo, "add", "-A")
    subprocess.run(
        ["git", "-C", str(repo),
         "-c", "user.name=test", "-c", "user.email=test@example.com",
         "commit", "-q", "-m", message],
        check=True, capture_output=True,
    )


def make_repo(tmp_path, base_files):
    repo = tmp_path / "repo"
    repo.mkdir()
    run_git(repo, "init", "-q")
    for rel, lines in base_files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(lines, bytes):
            target.write_bytes(lines)
        else:
            target.write_text(render(lines), encoding="utf-8")
    commit_all(repo, "base")
    return repo


def tagged(candidate):
    return [
        (loc.path, loc.start_line, loc.end_line, loc.label)
        for loc in candidate.locations
    ]


# claim: issue-125-SC-1/2/test_diff_names_head_side_and_base_side_for_a_copied_block
# claim text: a block copied from the base tree into the head of a change is one
#   candidate naming the head-side path and line range and the base-side path
#   and line range (labelled " (base)"), with a preview of the shared block and
#   a run that completes
# scenario: Scenario: Candidate reported for a block copied from the base tree
#   Given a base tree containing a 6-normalized-line block in one file
#   And a head whose diff adds a copy of that block in another file
#   When the maintainer runs the checker with --diff base head
#   Then a candidate is reported naming the head-side path and line range
#   And the base-side location path and line range
#   And a preview of the shared block
def test_diff_names_head_side_and_base_side_for_a_copied_block(tmp_path):
    repo = make_repo(tmp_path, {"base_lib.py": ["# base library"] + BLOCK + ["# end"]})
    base = run_git(repo, "rev-parse", "HEAD")
    (repo / "head_new.py").write_text(render(BLOCK), encoding="utf-8")
    commit_all(repo, "head")
    report = dc.scan_diff(base, "HEAD", repo=str(repo))
    assert len(report.candidates) == 1
    (candidate,) = report.candidates
    assert candidate.lines == tuple(BLOCK)
    assert tagged(candidate) == [
        ("base_lib.py", 2, 9, " (base)"),
        ("head_new.py", 1, 8, ""),
    ]
    rendered = dc.render_report(report)
    assert "head_new.py:1-8" in rendered
    assert "base_lib.py:2-9 (base)" in rendered
    assert "  alpha line one" in rendered
    assert rendered.endswith("1 duplicated block found")


# claim: issue-125-SC-1/2/test_diff_below_threshold_copy_is_no_candidate
# claim text: a head-side copy shrunk below 6 normalized lines is below the
#   candidate threshold even though the base tree still holds the block: no
#   candidate is reported
# scenario: Scenario: Below-threshold copy from the base tree is no candidate
#   Given a base tree containing a 6-normalized-line block in one file
#   And a head whose diff adds a shrunk 5-line copy of that block
#   When the maintainer runs the checker with --diff base head
#   Then no candidate is reported
def test_diff_below_threshold_copy_is_no_candidate(tmp_path):
    repo = make_repo(tmp_path, {"base_lib.py": ["# base library"] + BLOCK + ["# end"]})
    base = run_git(repo, "rev-parse", "HEAD")
    shrunk = BLOCK[:5] + ["xray filler one", "yankee filler two", "zulu filler three"]
    (repo / "head_new.py").write_text(render(shrunk), encoding="utf-8")
    commit_all(repo, "head")
    report = dc.scan_diff(base, "HEAD", repo=str(repo))
    assert report.candidates == ()


# claim: issue-125-SC-1/2/test_diff_matches_at_several_base_sites_group_into_one_candidate
# claim text: when the added block exists at several base-side sites the report
#   is one candidate for the block listing the head-side range and every
#   base-side match location (grouped reporting), not one block per pair
# scenario: Scenario: Block copied from the base tree at several sites
#   Given a base tree containing a 6-normalized-line block in two different files
#   And a head whose diff adds a copy of that block in another file
#   When the maintainer runs the checker with --diff base head
#   Then one candidate is reported listing the head-side location and every base-side location
#   And a preview of the shared block
def test_diff_matches_at_several_base_sites_group_into_one_candidate(tmp_path):
    repo = make_repo(tmp_path, {
        "lib_a.py": ["# a header"] + BLOCK,
        "lib_b.py": ["# b header"] + BLOCK,
    })
    base = run_git(repo, "rev-parse", "HEAD")
    (repo / "new.py").write_text(render(BLOCK), encoding="utf-8")
    commit_all(repo, "head")
    report = dc.scan_diff(base, "HEAD", repo=str(repo))
    assert len(report.candidates) == 1
    (candidate,) = report.candidates
    assert candidate.lines == tuple(BLOCK)
    assert tagged(candidate) == [
        ("lib_a.py", 2, 9, " (base)"),
        ("lib_b.py", 2, 9, " (base)"),
        ("new.py", 1, 8, ""),
    ]


# claim: issue-125-SC-1/2/test_diff_head_defaults_to_the_working_tree
# claim text: with no explicit head, --diff base compares the base tree against
#   the working tree (assumption A-3) and reports the same candidate naming
#   both sides
# scenario: Scenario: Candidate reported for an uncommitted working-tree copy
#   Given a base tree containing a 6-normalized-line block in one file
#   And a working-tree change adding a copy of that block (staged, uncommitted)
#   When the maintainer runs the checker with --diff base and no head
#   Then a candidate is reported naming the base-side location labelled " (base)"
#   And the working-tree side location and line range
def test_diff_head_defaults_to_the_working_tree(tmp_path):
    repo = make_repo(tmp_path, {"base_lib.py": ["# base library"] + BLOCK + ["# end"]})
    base = run_git(repo, "rev-parse", "HEAD")
    (repo / "copied.py").write_text(render(BLOCK), encoding="utf-8")
    run_git(repo, "add", "-A")  # the uncommitted change under review
    report = dc.scan_diff(base, repo=str(repo))
    assert len(report.candidates) == 1
    (candidate,) = report.candidates
    assert tagged(candidate) == [
        ("base_lib.py", 2, 9, " (base)"),
        ("copied.py", 1, 8, ""),
    ]


# claim: issue-125-SC-2/2/test_diff_copy_paste_within_one_diff_reports_both_added_locations
# claim text: two hunks of one diff adding the same 6-normalized-line block are
#   one candidate naming both added locations with their head-side line ranges
# scenario: Scenario: Candidate reported for copy-paste inside one diff
#   Given a diff whose two hunks add the same 6-normalized-line block
#   When the maintainer runs the checker with --diff base head
#   Then one candidate is reported naming both added locations
def test_diff_copy_paste_within_one_diff_reports_both_added_locations(tmp_path):
    filler_a = ["alpha fill %02d" % i for i in range(8)]
    filler_b = ["bravo fill %02d" % i for i in range(8)]
    base_file = filler_a + ["# divider line"] + filler_b
    head_file = (
        filler_a[:4] + BLOCK + filler_a[4:]
        + ["# divider line"]
        + filler_b[:4] + BLOCK + filler_b[4:]
    )
    repo = make_repo(tmp_path, {"work.py": base_file})
    base = run_git(repo, "rev-parse", "HEAD")
    (repo / "work.py").write_text(render(head_file), encoding="utf-8")
    commit_all(repo, "head")
    report = dc.scan_diff(base, "HEAD", repo=str(repo))
    assert len(report.candidates) == 1
    (candidate,) = report.candidates
    assert candidate.lines == tuple(BLOCK)
    assert tagged(candidate) == [
        ("work.py", 5, 12, ""),
        ("work.py", 22, 29, ""),
    ]


# claim: issue-125-PR3:R3.F1/PR3:R3.F1/test_diff_copy_paste_added_twice_in_one_hunk_is_candidate
# claim text: a 6+-line block added twice adjacently in one diff hunk is
#   reported as a candidate naming both added locations
# scenario: Scenario: Copy-paste added twice in one diff hunk is a candidate (R3.F1)
#   Given a diff where one hunk adds a 6+-line block twice, adjacent
#   When the maintainer runs the checker with --diff
#   Then the added copy is reported as a candidate
def test_diff_copy_paste_added_twice_in_one_hunk_is_candidate(tmp_path):
    filler = [f"base filler {i:02d}" for i in range(12)]
    repo = make_repo(tmp_path, {"work.py": filler})
    base = run_git(repo, "rev-parse", "HEAD")
    head = filler[:4] + BLOCK + BLOCK + filler[4:]
    (repo / "work.py").write_text(render(head), encoding="utf-8")
    commit_all(repo, "head")
    report = dc.scan_diff(base, "HEAD", repo=str(repo))
    assert len(report.candidates) == 1
    (candidate,) = report.candidates
    assert candidate.lines == tuple(BLOCK)
    assert tagged(candidate) == [
        ("work.py", 5, 12, ""),
        ("work.py", 13, 20, ""),
    ]


# claim: issue-125-PR3:R3.F1/PR3:R3.F1/test_diff_base_locations_survive_adjacent_copies
# claim text: when a base file contains adjacent copies and a change adds
#   another copy, every base-side location is reported
# scenario: Scenario: Base-side locations survive adjacent copies (R3.F1)
#   Given a base file containing two adjacent copies of a 6+-line block and a change adding one more copy
#   When the maintainer runs the checker with --diff
#   Then every base-side location is reported
def test_diff_base_locations_survive_adjacent_copies(tmp_path):
    repo = make_repo(tmp_path, {"base.py": BLOCK + BLOCK})
    base = run_git(repo, "rev-parse", "HEAD")
    (repo / "added.py").write_text(render(BLOCK), encoding="utf-8")
    commit_all(repo, "head")
    report = dc.scan_diff(base, "HEAD", repo=str(repo))
    assert len(report.candidates) == 1
    (candidate,) = report.candidates
    assert candidate.lines == tuple(BLOCK)
    assert tagged(candidate) == [
        ("added.py", 1, 8, ""),
        ("base.py", 1, 8, " (base)"),
        ("base.py", 9, 16, " (base)"),
    ]


# claim: issue-125-EXT-1/E2/test_diff_binary_base_file_is_skipped_and_noted
# claim text: a base-tree blob that is not decodable as UTF-8 is treated as
#   binary: skipped and noted in the report, while the scan still completes and
#   reports candidates over the remaining files (assumption A-2)
# scenario: Scenario: Binary base blob is skipped and noted
#   Given a base tree holding a binary blob next to a text file with a 6-normalized-line block
#   And a head whose diff adds a copy of the block
#   When the maintainer runs the checker with --diff base head
#   Then the blob is skipped and noted
#   And the candidate for the copied block is still reported
def test_diff_binary_base_file_is_skipped_and_noted(tmp_path):
    repo = make_repo(tmp_path, {
        "lib.py": ["# lib header"] + BLOCK,
        "pic.dat": b"\xff\xfe\x00 not utf-8 \xfa",
    })
    base = run_git(repo, "rev-parse", "HEAD")
    (repo / "new.py").write_text(render(BLOCK), encoding="utf-8")
    commit_all(repo, "head")
    report = dc.scan_diff(base, "HEAD", repo=str(repo))
    assert len(report.candidates) == 1
    assert [(s.path, s.reason) for s in report.skipped] == [
        ("pic.dat", "not decodable as text"),
    ]


# --- CLI surface and exit-code contract (issue #125) -----------------------


def run_cli(args, cwd):
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "duplicate_check.py")
    return subprocess.run(
        [sys.executable, script, *args],
        capture_output=True, text=True, cwd=str(cwd),
    )


# claim: issue-125-SC-5/4/test_exit_zero_when_scan_finds_candidates
# claim text: a completed scan that finds at least one candidate exits 0 --
#   findings never change the exit code of a completed scan
# scenario: Scenario: Completed scan exits 0 regardless of findings
#   Given a scan that finds at least one candidate
#   When the maintainer runs the checker
#   Then the run exits 0
def test_exit_zero_when_scan_finds_candidates(tmp_path):
    a = write_file(tmp_path, "a.txt", BLOCK)
    b = write_file(tmp_path, "b.txt", BLOCK + ["# b marker line"])
    proc = run_cli(["--files", a, b], tmp_path)
    assert proc.returncode == 0
    assert "1 duplicated block found" in proc.stdout


def test_exit_zero_for_diff_mode_scan(tmp_path):
    repo = make_repo(tmp_path, {"base_lib.py": ["# base library"] + BLOCK + ["# end"]})
    base = run_git(repo, "rev-parse", "HEAD")
    (repo / "head_new.py").write_text(render(BLOCK), encoding="utf-8")
    commit_all(repo, "head")
    proc = run_cli(["--diff", base, "HEAD"], repo)
    assert proc.returncode == 0
    assert "1 duplicated block found" in proc.stdout


# Regression pins for review R1.F4: a run of identical lines collapses to one
# region — bounded candidates and locations, no O(n^2) window pairing.
# claim: issue-125-EXT-7/E1/test_repeated_identical_run_collapses_to_one_region
# claim text: a run of identical lines reports as one bounded region rather
#   than one candidate per alignment (review R1.F4)
# scenario: Scenario: a run of identical lines collapses to one representative region
#   Given a scanned file made of many identical lines
#   When the maintainer runs the checker
#   Then the repeated run is reported as one region, not one candidate per alignment
def test_repeated_identical_run_collapses_to_one_region(tmp_path):
    run = ["same repeated line"] * 500
    a = write_file(tmp_path, "a.txt", run)
    b = write_file(tmp_path, "b.txt", run + ["# b marker line"])
    report = dc.scan_files([a, b])
    assert len(report.candidates) == 1
    (candidate,) = report.candidates
    assert candidate.lines == tuple(run)
    assert locs(candidate) == [(a, 1, 500), (b, 1, 500)]


# claim: issue-125-EXT-7/E1/test_repeated_identical_run_within_one_file_stays_clean
# claim text: a repeated identical run within one file yields no candidate --
#   intra-file repetitions are never paired (review R1.F4)
# scenario: Scenario: a repeated identical run within one file is not a candidate
#   Given one scanned file whose lines contain a run of identical lines
#   When the maintainer runs the checker with --files file
#   Then no candidate is reported
def test_repeated_identical_run_within_one_file_stays_clean(tmp_path):
    run = ["same repeated line"] * 500
    a = write_file(tmp_path, "a.txt", run)
    assert dc.find_candidates([("a.txt", render(run))]) == []


# claim: issue-125-SC-5/4/test_clean_diff_scan_exits_zero
# claim text: a completed diff scan with no candidates on either side exits 0 --
#   the clean side of "findings never change the exit code of a completed scan"
# scenario: Scenario: Completed clean scan exits 0
#   Given a diff whose added lines repeat no 6-normalized-line block
#   And the base tree holds no copy of them
#   When the maintainer runs the checker with --diff base head
#   Then the report says "no duplicated blocks found"
#   And the run exits 0
def test_clean_diff_scan_exits_zero(tmp_path):
    repo = make_repo(tmp_path, {"base_lib.py": BLOCK})
    base = run_git(repo, "rev-parse", "HEAD")
    unique = ["xray unique one", "yankee unique two", "zulu unique three",
              "alpha unique four", "bravo unique five", "charlie unique six",
              "delta unique seven", "echo unique eight"]
    (repo / "new.py").write_text(render(unique), encoding="utf-8")
    commit_all(repo, "head")
    proc = run_cli(["--diff", base, "HEAD"], repo)
    assert proc.returncode == 0
    assert proc.stdout.strip() == "no duplicated blocks found"


# claim: issue-125-EXT-3/E3/test_error_bad_revision_is_reported_and_exits_nonzero
# claim text: --diff against a base revision that does not exist reports the
#   internal error and the run exits nonzero
# scenario: Scenario: Internal error is reported and the run exits nonzero
#   Given a base revision that does not exist
#   When the maintainer runs the checker with --diff that revision
#   Then the internal error is reported
#   And the run exits nonzero
def test_error_bad_revision_is_reported_and_exits_nonzero(tmp_path):
    repo = make_repo(tmp_path, {"a.txt": ["# library"]})
    proc = run_cli(["--diff", "no-such-revision"], repo)
    assert proc.returncode != 0
    assert proc.stderr.strip()


# claim: issue-125-PR6:R6.F2/PR6:R6.F2/test_option_like_revision_is_rejected_without_side_effects
# claim text: an option-like --diff revision is rejected through the internal-error
#   path and cannot create the injected output file
# scenario: Scenario: Option-like revision is rejected without side effects
#   Given a repository with a working-tree diff and a writable path outside the repository
#   When the maintainer runs the checker with --diff=--output=<writable path>
#   Then the run exits nonzero reporting the invalid revision
#   And the path does not exist afterward
def test_option_like_revision_is_rejected_without_side_effects(tmp_path):
    repo = make_repo(tmp_path, {"a.txt": ["# base"]})
    (repo / "a.txt").write_text("# base\n# working tree change\n", encoding="utf-8")
    injected = tmp_path / "injected.txt"
    proc = run_cli([f"--diff=--output={injected}"], repo)
    assert proc.returncode == 1
    assert not injected.exists()
    assert "invalid revision" in proc.stderr


# claim: issue-125-EXT-4/E1/test_error_usage_error_exits_nonzero
# claim text: a usage error (no scan mode given) exits nonzero via argparse --
#   the complement of the completed-scan exit-0 contract
# scenario: Scenario: Usage error exits nonzero
#   Given the checker is invoked without a scan mode
#   When the maintainer runs the checker
#   Then argparse reports the usage error
#   And the run exits nonzero
def test_error_usage_error_exits_nonzero(tmp_path):
    proc = run_cli([], tmp_path)
    assert proc.returncode != 0
    assert proc.stderr.strip()


# claim: issue-125-EXT-8/E1/test_non_utf8_path_in_file_set_mode_renders_and_exits_zero
# claim text: a non-UTF-8 path in the file set renders with surrogate escapes
#   and the completed scan exits 0 (review R1.F2)
# scenario: Scenario: a non-UTF-8 path renders with surrogate escapes and the run exits 0
#   Given a scanned path whose name is not valid UTF-8
#   When the maintainer runs the checker
#   Then the path is rendered with surrogate escapes instead of failing
#   And the run exits 0
def test_non_utf8_path_in_file_set_mode_renders_and_exits_zero(tmp_path):
    weird = tmp_path / os.fsdecode(b"caf\xe9_dup.txt")
    weird.write_text(render(BLOCK), encoding="utf-8")
    b = write_file(tmp_path, "b.txt", BLOCK + ["# b marker line"])
    proc = run_cli(["--files", str(weird), b], tmp_path)
    assert proc.returncode == 0
    assert "\\udce9" in proc.stdout
    assert "1 duplicated block found" in proc.stdout


# claim: issue-125-EXT-8/E1/test_non_utf8_base_path_in_diff_mode_renders_and_exits_zero
# claim text: a non-UTF-8 base path named in diff mode renders with surrogate
#   escapes and the completed scan exits 0 (review R1.F2)
# scenario: Scenario: a non-UTF-8 path renders with surrogate escapes and the run exits 0
#   Given a scanned path whose name is not valid UTF-8
#   When the maintainer runs the checker
#   Then the path is rendered with surrogate escapes instead of failing
#   And the run exits 0
def test_non_utf8_base_path_in_diff_mode_renders_and_exits_zero(tmp_path):
    repo = make_repo(tmp_path, {
        "lib.py": ["# lib header"] + BLOCK,
        os.fsdecode(b"pic_\xe9.dat"): b"\xff\xfe\x00 not utf-8 \xfa",
    })
    base = run_git(repo, "rev-parse", "HEAD")
    (repo / "new.py").write_text(render(BLOCK), encoding="utf-8")
    commit_all(repo, "head")
    proc = run_cli(["--diff", base, "HEAD"], repo)
    assert proc.returncode == 0
    assert "\\udce9" in proc.stdout
    assert "1 duplicated block found" in proc.stdout


# claim: issue-125-PR3:R3.F2/PR3:R3.F2/test_non_repetitive_scan_scales_linearly
# claim text: scanning a non-repetitive document of thousands of normalized
#   lines keeps deterministic scan-phase work linear: normalized-line
#   comparisons in _period_failure_tables and _canonical_window_starts are
#   counted against a linear bound, and reported candidates are unchanged
# scenario: Scenario: Scan-phase work stays linear on non-repetitive input (R3.F2)
#   Given a non-repetitive document of realistic size (thousands of normalized lines)
#   When the maintainer runs the checker with --files
#   Then normalized-line comparisons in _period_failure_tables and _canonical_window_starts stay within a linear bound
#   And the reported candidates are unchanged
def test_non_repetitive_scan_scales_linearly(tmp_path):
    def counted_scan(size):
        path = write_file(
            tmp_path, f"unique-{size}.txt", [f"unique line {i:05d}" for i in range(size)]
        )
        previous_work = dc.SCAN_WORK_UNITS
        dc.SCAN_WORK_UNITS = 0
        try:
            report = dc.scan_files([path])
            work = dc.SCAN_WORK_UNITS
        finally:
            dc.SCAN_WORK_UNITS = previous_work
        return work, report.candidates

    small_work, small_candidates = counted_scan(2000)
    large_work, large_candidates = counted_scan(8000)
    assert small_candidates == large_candidates == ()
    assert 0 < small_work < large_work
    # deterministic scan-phase bound: quadratic canonicalization needs ~n^2
    # normalized-line comparisons, far above the linear bound
    assert small_work <= 20 * 2000
    assert large_work <= 20 * 8000
    assert large_work <= 5 * small_work


# claim: issue-125-PR7:R7.F2/PR7:R7.F2/test_run_inventory_linear_and_fully_counted
# claim text: run inventory keeps normalized-line comparisons linearly bounded
#   on unique and periodic documents across 512 lines and avoids base inventory
#   work when no fingerprint hit needs it
# scenario: Scenario: Run detection is linear and fully counted (PR7:R7.F2)
#   Given a unique non-repetitive document of n normalized lines, n below and above 512
#   When the checker scans it
#   Then counted normalized-line comparisons, including inventory work, stay within a linear bound
#   And a no-hit base file in diff mode performs no quadratic inventory prepass
def test_run_inventory_linear_and_fully_counted(tmp_path):
    def inventory_scan(lines):
        doc = dc._doc_from_lines("inventory", lines)
        previous_work = dc.SCAN_WORK_UNITS
        dc.SCAN_WORK_UNITS = 0
        try:
            runs = dc._certified_run_inventory(doc)
            work = dc.SCAN_WORK_UNITS
        finally:
            dc.SCAN_WORK_UNITS = previous_work
        return work, runs

    unique_work = {}
    for size in (511, 512, 513, 1024):
        work, runs = inventory_scan(
            [f"unique line {i:05d}" for i in range(size)]
        )
        assert runs == []
        unique_work[size] = work
    assert all(work > 0 for work in unique_work.values())
    assert unique_work[511] < unique_work[1024]
    assert unique_work[511] <= 20 * 511
    assert unique_work[1024] <= 20 * 1024
    assert unique_work[1024] <= 4 * unique_work[511]

    row = [f"row {i} padded line" for i in range(6)]
    small_periodic_work, small_periodic_runs = inventory_scan(row * 64)
    large_periodic_work, large_periodic_runs = inventory_scan(row * 128)
    assert small_periodic_runs and large_periodic_runs
    assert 0 < small_periodic_work < large_periodic_work
    assert large_periodic_work <= 20 * (6 * 128)
    assert large_periodic_work <= 4 * small_periodic_work

    def files_scan(size):
        path = write_file(
            tmp_path, f"unique-files-{size}.txt",
            [f"unique line {i:05d}" for i in range(size)],
        )
        previous_work = dc.SCAN_WORK_UNITS
        dc.SCAN_WORK_UNITS = 0
        try:
            report = dc.scan_files([path])
            work = dc.SCAN_WORK_UNITS
        finally:
            dc.SCAN_WORK_UNITS = previous_work
        return work, report.candidates

    small_files = files_scan(511)
    large_files = files_scan(1024)
    assert small_files[1] == large_files[1] == ()
    assert 0 < small_files[0] < large_files[0]
    assert small_files[0] <= 20 * 511
    assert large_files[0] <= 20 * 1024
    assert large_files[0] <= 4 * small_files[0]

    def no_hit_scan(size):
        root = tmp_path / f"no-hit-{size}"
        root.mkdir()
        repo = make_repo(root, {
            "base.py": [f"base line {i:05d}" for i in range(size)],
        })
        base = run_git(repo, "rev-parse", "HEAD")
        (repo / "head.py").write_text(
            render([f"head line {i:05d}" for i in range(size)]),
            encoding="utf-8",
        )
        commit_all(repo, "head")
        original = dc._certified_run_inventory
        inventory_paths = []

        def counting_inventory(doc):
            inventory_paths.append(doc.path)
            return original(doc)

        previous_work = dc.SCAN_WORK_UNITS
        dc.SCAN_WORK_UNITS = 0
        dc._certified_run_inventory = counting_inventory
        try:
            report = dc.scan_diff(base, "HEAD", repo=str(repo))
            work = dc.SCAN_WORK_UNITS
        finally:
            dc._certified_run_inventory = original
            dc.SCAN_WORK_UNITS = previous_work
        assert report.candidates == ()
        assert "base.py" not in inventory_paths
        return work

    small_no_hit = no_hit_scan(512)
    large_no_hit = no_hit_scan(1024)
    assert 0 < small_no_hit < large_no_hit
    assert small_no_hit <= 40 * 512
    assert large_no_hit <= 40 * 1024
    assert large_no_hit <= 4 * small_no_hit


ROW = ["alpha row line", "bravo row line", "charlie row line"]
ALPHA_BETA = ["alpha", "beta"]


# Regression pins for review R4.F1: a same-phase window start inside a
# periodic repetition is kept exactly when it is separated from the
# previously kept same-phase start by >= MIN_BLOCK_LINES normalized lines,
# so disjoint copies stay pairable in every path; closer alignments collapse
# to the phase representative.
# claim: issue-125-PR4:R4.F1/PR4:R4.F1/test_periodic_row_keeps_phase_windows_min_block_lines_apart
# claim text: inside a periodic repetition whose minimal period is below the
#   block threshold, a same-phase window start is retained exactly when it is
#   at least MIN_BLOCK_LINES normalized lines after the previously kept
#   same-phase start; closer same-phase starts collapse to the phase
#   representative (review R4.F1)
# scenario: Scenario: Same-phase windows separated by the block threshold stay pairable (R4.F1)
#   Given a document whose minimal period is below the block threshold and whose same-phase window starts are at least the threshold apart
#   When the maintainer enumerates the canonical window starts
#   Then every same-phase start separated by at least the threshold from the previously kept one is retained
#   And same-phase starts closer than the threshold collapse to the phase representative
def test_periodic_row_keeps_phase_windows_min_block_lines_apart():
    assert dc._canonical_window_starts(ROW * 4) == [0, 1, 2, 6]
    assert dc._canonical_window_starts(ALPHA_BETA * 6) == [0, 1, 6]


# claim: issue-125-PR4:R4.F1/PR4:R4.F1/test_period2_disjoint_copies_reported_in_file_set
# claim text: a file whose lines form a period-2 repetition reports its two
#   disjoint 6-line copies as one candidate naming both locations (review
#   R4.F1)
# scenario: Scenario: Period-2 disjoint copies are reported in the file set (R4.F1)
#   Given a scanned file made of ["alpha", "beta"] * 6, whose lines 1-6 and 7-12 are disjoint copies of one 6-normalized-line block
#   When the maintainer runs the checker with --files
#   Then one duplicated block is reported naming both locations with line ranges
def test_period2_disjoint_copies_reported_in_file_set(tmp_path):
    a = write_file(tmp_path, "a.txt", ALPHA_BETA * 6)
    report = dc.scan_files([a])
    assert len(report.candidates) == 1
    (candidate,) = report.candidates
    assert candidate.lines == tuple(ALPHA_BETA * 3)
    assert locs(candidate) == [(a, 1, 6), (a, 7, 12)]


# claim: issue-125-PR4:R4.F1/PR4:R4.F1/test_period2_disjoint_copies_reported_in_one_diff_hunk
# claim text: one diff hunk adding a period-2 repetition reports its two
#   disjoint 6-line copies as one candidate naming both added ranges (review
#   R4.F1)
# scenario: Scenario: Period-2 disjoint copies are reported within one diff hunk (R4.F1)
#   Given a diff where one hunk adds ["alpha", "beta"] * 6
#   When the maintainer runs the checker with --diff
#   Then the two disjoint added copies are reported as one candidate naming both added ranges
def test_period2_disjoint_copies_reported_in_one_diff_hunk(tmp_path):
    repo = make_repo(tmp_path, {"base_lib.py": ["# base library"]})
    base = run_git(repo, "rev-parse", "HEAD")
    (repo / "added.py").write_text(render(ALPHA_BETA * 6), encoding="utf-8")
    commit_all(repo, "head")
    report = dc.scan_diff(base, "HEAD", repo=str(repo))
    assert len(report.candidates) == 1
    (candidate,) = report.candidates
    assert candidate.lines == tuple(ALPHA_BETA * 3)
    assert locs(candidate) == [("added.py", 1, 6), ("added.py", 7, 12)]


# claim: issue-125-PR4:R4.F1/PR4:R4.F1/test_period2_base_locations_survive_periodic_copies
# claim text: a base file made of a period-2 repetition keeps both of its
#   disjoint 6-line copy locations in the report when a change adds the same
#   shape (review R4.F1)
# scenario: Scenario: Period-2 base-side locations survive periodic copies (R4.F1)
#   Given a base file made of ["alpha", "beta"] * 6 and a change adding the same shape
#   When the maintainer runs the checker with --diff
#   Then every base-side location of the periodic copies is reported
def test_period2_base_locations_survive_periodic_copies(tmp_path):
    repo = make_repo(tmp_path, {"base.py": ALPHA_BETA * 6})
    base = run_git(repo, "rev-parse", "HEAD")
    (repo / "added.py").write_text(render(ALPHA_BETA * 6), encoding="utf-8")
    commit_all(repo, "head")
    report = dc.scan_diff(base, "HEAD", repo=str(repo))
    assert len(report.candidates) == 2
    base_locs = {
        (path, start, end)
        for path, start, end, label in
        (t for c in report.candidates for t in tagged(c))
        if label == " (base)"
    }
    assert ("base.py", 1, 6) in base_locs
    assert ("base.py", 7, 12) in base_locs


# claim: issue-125-PR4:R4.F1/PR4:R4.F1/test_period3_disjoint_copies_reported_in_file_set
# claim text: a file made of one three-line row repeated four times reports
#   its two disjoint 6-line copies as one candidate naming both locations
#   (review R4.F1)
# scenario: Scenario: Period-3 disjoint copies are reported in the file set (R4.F1)
#   Given a scanned file made of one three-line row repeated four times, whose lines 1-6 and 7-12 are disjoint copies of one 6-normalized-line block
#   When the maintainer runs the checker with --files
#   Then one duplicated block is reported naming both locations with line ranges
def test_period3_disjoint_copies_reported_in_file_set(tmp_path):
    a = write_file(tmp_path, "a.txt", ROW * 4)
    report = dc.scan_files([a])
    assert len(report.candidates) == 1
    (candidate,) = report.candidates
    assert candidate.lines == tuple(ROW * 2)
    assert locs(candidate) == [(a, 1, 6), (a, 7, 12)]


# claim: issue-125-PR4:R4.F1/PR4:R4.F1/test_period3_disjoint_copies_reported_in_one_diff_hunk
# claim text: one diff hunk adding one three-line row repeated four times
#   reports its two disjoint 6-line copies as one candidate naming both added
#   ranges (review R4.F1)
# scenario: Scenario: Period-3 disjoint copies are reported within one diff hunk (R4.F1)
#   Given a diff where one hunk adds one three-line row repeated four times
#   When the maintainer runs the checker with --diff
#   Then the two disjoint added copies are reported as one candidate naming both added ranges
def test_period3_disjoint_copies_reported_in_one_diff_hunk(tmp_path):
    repo = make_repo(tmp_path, {"base_lib.py": ["# base library"]})
    base = run_git(repo, "rev-parse", "HEAD")
    (repo / "added.py").write_text(render(ROW * 4), encoding="utf-8")
    commit_all(repo, "head")
    report = dc.scan_diff(base, "HEAD", repo=str(repo))
    assert len(report.candidates) == 1
    (candidate,) = report.candidates
    assert candidate.lines == tuple(ROW * 2)
    assert locs(candidate) == [("added.py", 1, 6), ("added.py", 7, 12)]


# claim: issue-125-PR4:R4.F1/PR4:R4.F1/test_period3_base_locations_survive_periodic_copies
# claim text: a base file made of one three-line row repeated four times
#   keeps both of its disjoint 6-line copy locations in the report when a
#   change adds the same shape (review R4.F1)
# scenario: Scenario: Period-3 base-side locations survive periodic copies (R4.F1)
#   Given a base file made of one three-line row repeated four times and a change adding the same shape
#   When the maintainer runs the checker with --diff
#   Then every base-side location of the periodic copies is reported
def test_period3_base_locations_survive_periodic_copies(tmp_path):
    repo = make_repo(tmp_path, {"base.py": ROW * 4})
    base = run_git(repo, "rev-parse", "HEAD")
    (repo / "added.py").write_text(render(ROW * 4), encoding="utf-8")
    commit_all(repo, "head")
    report = dc.scan_diff(base, "HEAD", repo=str(repo))
    assert len(report.candidates) == 2
    base_locs = {
        (path, start, end)
        for path, start, end, label in
        (t for c in report.candidates for t in tagged(c))
        if label == " (base)"
    }
    assert ("base.py", 1, 6) in base_locs
    assert ("base.py", 7, 12) in base_locs


# claim: issue-125-PR4:R4.F1/PR4:R4.F1/test_repeated_row_run_external_duplicate_stays_reported
# claim text: an external duplicate of a periodic repetition still yields a
#   candidate naming both file locations under the unified same-phase
#   retention rule (review R4.F1)
# scenario: Scenario: An external duplicate of a periodic repetition is still reported (R4.F1)
#   Given a file made of one repeated multi-line row and a second file sharing two rows (6 lines) of it
#   When the maintainer runs the checker with --files
#   Then a candidate naming both file locations is reported
def test_repeated_row_run_external_duplicate_stays_reported(tmp_path):
    a = write_file(tmp_path, "a.txt", ROW * 4)  # 12 lines, period 3
    b = write_file(tmp_path, "b.txt", ROW * 2 + ["# b marker line"])
    report = dc.scan_files([a, b])
    assert len(report.candidates) == 1
    (candidate,) = report.candidates
    assert candidate.lines == tuple(ROW * 2)
    assert locs(candidate) == [(a, 1, 6), (a, 7, 12), (b, 1, 6)]


ROW6 = [f"row {i} padded line" for i in range(1, 7)]


# Regression pin for review R4.F2: redundant maximal bonds are deduplicated,
# so an adjacent large-period repetition cannot drive all-pairs enumeration
# over every repeated window.
# claim: issue-125-PR4:R4.F2/PR4:R4.F2/test_adjacent_period6_row_scan_bounded
# claim text: scanning two files where one is a six-line row repeated many
#   times and the other is the same plus one marker line reports at most one
#   candidate per repetition and performs bounded pairing work, not an
#   all-pairs enumeration over every repeated window (review R4.F2)
# scenario: Scenario: Adjacent period-6 repeated rows stay bounded (R4.F2)
#   Given two scanned files where one is a six-line row repeated many times and the other is the same plus one marker line
#   When the maintainer runs the checker with --files
#   Then the report holds at most one candidate per repetition (no report flood)
#   And the pairing performs bounded work, not an all-pairs enumeration over every repeated window
def test_adjacent_period6_row_scan_bounded(tmp_path):
    calls = [0]
    original = dc._extend_match

    def counting(*args, **kwargs):
        calls[0] += 1
        return original(*args, **kwargs)

    dc._extend_match = counting
    try:
        a = write_file(tmp_path, "a.txt", ROW6 * 24)
        b = write_file(tmp_path, "b.txt", ROW6 * 24 + ["# b marker line"])
        report = dc.scan_files([a, b])
    finally:
        dc._extend_match = original

    assert len(report.candidates) <= 24  # at most one candidate per repetition
    # bounded bond-deduplication work; full all-pairs enumeration needs
    # ~11x more pair extensions on this shape
    assert calls[0] <= 5 * 24 * 24


def pinned_candidates(row, fixture, path_map=None):
    """Materialize literal candidate/location data captured from 401c5d7."""
    path_map = path_map or {}
    period = len(row)
    return [
        dc.Candidate(
            lines=tuple(row * (length // period)),
            locations=tuple(
                dc.Location(path_map.get(location[0], location[0]), *location[1:])
                for location in locations
            ),
        )
        for length, locations in fixture[0]
    ]


def pinned_index(fixture):
    """Expand literal historical index hit ranges without production helpers."""
    return [
        (
            fingerprint,
            tuple(
                (doc, first + offset * step)
                for doc, first, step, count in groups
                for offset in range(count)
            ),
        )
        for fingerprint, groups in fixture[1]
    ]


def pinned_reference(index, row, fixture, path_map=None):
    actual_index = [
        (fingerprint, tuple(hits))
        for fingerprint, hits in sorted(index.items())
    ]
    assert actual_index == pinned_index(fixture)
    return pinned_candidates(row, fixture, path_map)


# Literal candidate/location and index snapshots captured from 401c5d7.
# Each fixture is (candidate specifications, index specifications).  The
# known-buggy historical F1 collapse output is deliberately not included.
INTRA_FIXTURES = {
    10: (
        (
            (6, (('a', 1, 6, ''), ('a', 55, 60, ''), ('b', 1, 6, ''), ('b', 55, 60, ''))),
            (12, (('a', 1, 12, ''), ('a', 49, 60, ''), ('b', 1, 12, ''), ('b', 49, 60, ''))),
            (18, (('a', 1, 18, ''), ('a', 43, 60, ''), ('b', 1, 18, ''), ('b', 43, 60, ''))),
            (24, (('a', 1, 24, ''), ('a', 37, 60, ''), ('b', 1, 24, ''), ('b', 37, 60, ''))),
            (30, (('a', 1, 30, ''), ('a', 31, 60, ''), ('b', 1, 30, ''), ('b', 31, 60, ''))),
            (36, (('a', 1, 36, ''), ('a', 25, 60, ''), ('b', 1, 36, ''), ('b', 25, 60, ''))),
            (42, (('a', 1, 42, ''), ('a', 19, 60, ''), ('b', 1, 42, ''), ('b', 19, 60, ''))),
            (48, (('a', 1, 48, ''), ('a', 13, 60, ''), ('b', 1, 48, ''), ('b', 13, 60, ''))),
            (54, (('a', 1, 54, ''), ('a', 7, 60, ''), ('b', 1, 54, ''), ('b', 7, 60, ''))),
            (60, (('a', 1, 60, ''), ('b', 1, 60, ''))),
        ),
        (
            (5531523441712866477, ((0, 0, 6, 10), (1, 0, 6, 10))),
            (9442746884917799065, ((0, 2, 6, 9), (1, 2, 6, 9))),
            (10130070976019277731, ((1, 55, 1, 1),)),
            (10758125032985364943, ((0, 3, 6, 9), (1, 3, 6, 9))),
            (11594103334465303159, ((0, 1, 6, 9), (1, 1, 6, 9))),
            (12641409264984641897, ((0, 4, 6, 9), (1, 4, 6, 9))),
            (17221703711082538891, ((0, 5, 6, 9), (1, 5, 6, 9))),
        ),
    ),
    40: (
        (
            (6, (('a', 1, 6, ''), ('a', 235, 240, ''), ('b', 1, 6, ''), ('b', 235, 240, ''))),
            (12, (('a', 1, 12, ''), ('a', 229, 240, ''), ('b', 1, 12, ''), ('b', 229, 240, ''))),
            (18, (('a', 1, 18, ''), ('a', 223, 240, ''), ('b', 1, 18, ''), ('b', 223, 240, ''))),
            (24, (('a', 1, 24, ''), ('a', 217, 240, ''), ('b', 1, 24, ''), ('b', 217, 240, ''))),
            (30, (('a', 1, 30, ''), ('a', 211, 240, ''), ('b', 1, 30, ''), ('b', 211, 240, ''))),
            (36, (('a', 1, 36, ''), ('a', 205, 240, ''), ('b', 1, 36, ''), ('b', 205, 240, ''))),
            (42, (('a', 1, 42, ''), ('a', 199, 240, ''), ('b', 1, 42, ''), ('b', 199, 240, ''))),
            (48, (('a', 1, 48, ''), ('a', 193, 240, ''), ('b', 1, 48, ''), ('b', 193, 240, ''))),
            (54, (('a', 1, 54, ''), ('a', 187, 240, ''), ('b', 1, 54, ''), ('b', 187, 240, ''))),
            (60, (('a', 1, 60, ''), ('a', 181, 240, ''), ('b', 1, 60, ''), ('b', 181, 240, ''))),
            (66, (('a', 1, 66, ''), ('a', 175, 240, ''), ('b', 1, 66, ''), ('b', 175, 240, ''))),
            (72, (('a', 1, 72, ''), ('a', 169, 240, ''), ('b', 1, 72, ''), ('b', 169, 240, ''))),
            (78, (('a', 1, 78, ''), ('a', 163, 240, ''), ('b', 1, 78, ''), ('b', 163, 240, ''))),
            (84, (('a', 1, 84, ''), ('a', 157, 240, ''), ('b', 1, 84, ''), ('b', 157, 240, ''))),
            (90, (('a', 1, 90, ''), ('a', 151, 240, ''), ('b', 1, 90, ''), ('b', 151, 240, ''))),
            (96, (('a', 1, 96, ''), ('a', 145, 240, ''), ('b', 1, 96, ''), ('b', 145, 240, ''))),
            (102, (('a', 1, 102, ''), ('a', 139, 240, ''), ('b', 1, 102, ''), ('b', 139, 240, ''))),
            (108, (('a', 1, 108, ''), ('a', 133, 240, ''), ('b', 1, 108, ''), ('b', 133, 240, ''))),
            (114, (('a', 1, 114, ''), ('a', 127, 240, ''), ('b', 1, 114, ''), ('b', 127, 240, ''))),
            (120, (('a', 1, 120, ''), ('a', 121, 240, ''), ('b', 1, 120, ''), ('b', 121, 240, ''))),
            (126, (('a', 1, 126, ''), ('a', 115, 240, ''), ('b', 1, 126, ''), ('b', 115, 240, ''))),
            (132, (('a', 1, 132, ''), ('a', 109, 240, ''), ('b', 1, 132, ''), ('b', 109, 240, ''))),
            (138, (('a', 1, 138, ''), ('a', 103, 240, ''), ('b', 1, 138, ''), ('b', 103, 240, ''))),
            (144, (('a', 1, 144, ''), ('a', 97, 240, ''), ('b', 1, 144, ''), ('b', 97, 240, ''))),
            (150, (('a', 1, 150, ''), ('a', 91, 240, ''), ('b', 1, 150, ''), ('b', 91, 240, ''))),
            (156, (('a', 1, 156, ''), ('a', 85, 240, ''), ('b', 1, 156, ''), ('b', 85, 240, ''))),
            (162, (('a', 1, 162, ''), ('a', 79, 240, ''), ('b', 1, 162, ''), ('b', 79, 240, ''))),
            (168, (('a', 1, 168, ''), ('a', 73, 240, ''), ('b', 1, 168, ''), ('b', 73, 240, ''))),
            (174, (('a', 1, 174, ''), ('a', 67, 240, ''), ('b', 1, 174, ''), ('b', 67, 240, ''))),
            (180, (('a', 1, 180, ''), ('a', 61, 240, ''), ('b', 1, 180, ''), ('b', 61, 240, ''))),
            (186, (('a', 1, 186, ''), ('a', 55, 240, ''), ('b', 1, 186, ''), ('b', 55, 240, ''))),
            (192, (('a', 1, 192, ''), ('a', 49, 240, ''), ('b', 1, 192, ''), ('b', 49, 240, ''))),
            (198, (('a', 1, 198, ''), ('a', 43, 240, ''), ('b', 1, 198, ''), ('b', 43, 240, ''))),
            (204, (('a', 1, 204, ''), ('a', 37, 240, ''), ('b', 1, 204, ''), ('b', 37, 240, ''))),
            (210, (('a', 1, 210, ''), ('a', 31, 240, ''), ('b', 1, 210, ''), ('b', 31, 240, ''))),
            (216, (('a', 1, 216, ''), ('a', 25, 240, ''), ('b', 1, 216, ''), ('b', 25, 240, ''))),
            (222, (('a', 1, 222, ''), ('a', 19, 240, ''), ('b', 1, 222, ''), ('b', 19, 240, ''))),
            (228, (('a', 1, 228, ''), ('a', 13, 240, ''), ('b', 1, 228, ''), ('b', 13, 240, ''))),
            (234, (('a', 1, 234, ''), ('a', 7, 240, ''), ('b', 1, 234, ''), ('b', 7, 240, ''))),
            (240, (('a', 1, 240, ''), ('b', 1, 240, ''))),
        ),
        (
            (5531523441712866477, ((0, 0, 6, 40), (1, 0, 6, 40))),
            (9442746884917799065, ((0, 2, 6, 39), (1, 2, 6, 39))),
            (10130070976019277731, ((1, 235, 1, 1),)),
            (10758125032985364943, ((0, 3, 6, 39), (1, 3, 6, 39))),
            (11594103334465303159, ((0, 1, 6, 39), (1, 1, 6, 39))),
            (12641409264984641897, ((0, 4, 6, 39), (1, 4, 6, 39))),
            (17221703711082538891, ((0, 5, 6, 39), (1, 5, 6, 39))),
        ),
    ),
}

ROW7_FIXTURES = {
    20: (
        (
            (7, (('a', 1, 7, ''), ('a', 134, 140, ''), ('b', 1, 7, ''), ('b', 134, 140, ''))),
            (14, (('a', 1, 14, ''), ('a', 127, 140, ''), ('b', 1, 14, ''), ('b', 127, 140, ''))),
            (21, (('a', 1, 21, ''), ('a', 120, 140, ''), ('b', 1, 21, ''), ('b', 120, 140, ''))),
            (28, (('a', 1, 28, ''), ('a', 113, 140, ''), ('b', 1, 28, ''), ('b', 113, 140, ''))),
            (35, (('a', 1, 35, ''), ('a', 106, 140, ''), ('b', 1, 35, ''), ('b', 106, 140, ''))),
            (42, (('a', 1, 42, ''), ('a', 99, 140, ''), ('b', 1, 42, ''), ('b', 99, 140, ''))),
            (49, (('a', 1, 49, ''), ('a', 92, 140, ''), ('b', 1, 49, ''), ('b', 92, 140, ''))),
            (56, (('a', 1, 56, ''), ('a', 85, 140, ''), ('b', 1, 56, ''), ('b', 85, 140, ''))),
            (63, (('a', 1, 63, ''), ('a', 78, 140, ''), ('b', 1, 63, ''), ('b', 78, 140, ''))),
            (70, (('a', 1, 70, ''), ('a', 71, 140, ''), ('b', 1, 70, ''), ('b', 71, 140, ''))),
            (77, (('a', 1, 77, ''), ('a', 64, 140, ''), ('b', 1, 77, ''), ('b', 64, 140, ''))),
            (84, (('a', 1, 84, ''), ('a', 57, 140, ''), ('b', 1, 84, ''), ('b', 57, 140, ''))),
            (91, (('a', 1, 91, ''), ('a', 50, 140, ''), ('b', 1, 91, ''), ('b', 50, 140, ''))),
            (98, (('a', 1, 98, ''), ('a', 43, 140, ''), ('b', 1, 98, ''), ('b', 43, 140, ''))),
            (105, (('a', 1, 105, ''), ('a', 36, 140, ''), ('b', 1, 105, ''), ('b', 36, 140, ''))),
            (112, (('a', 1, 112, ''), ('a', 29, 140, ''), ('b', 1, 112, ''), ('b', 29, 140, ''))),
            (119, (('a', 1, 119, ''), ('a', 22, 140, ''), ('b', 1, 119, ''), ('b', 22, 140, ''))),
            (126, (('a', 1, 126, ''), ('a', 15, 140, ''), ('b', 1, 126, ''), ('b', 15, 140, ''))),
            (133, (('a', 1, 133, ''), ('a', 8, 140, ''), ('b', 1, 133, ''), ('b', 8, 140, ''))),
            (140, (('a', 1, 140, ''), ('b', 1, 140, ''))),
        ),
        (
            (3570648719445522482, ((0, 6, 7, 19), (1, 6, 7, 19))),
            (5411503375943124833, ((0, 5, 7, 19), (1, 5, 7, 19))),
            (5586684549945021205, ((0, 3, 7, 19), (1, 3, 7, 19))),
            (7801481687450501860, ((1, 135, 1, 1),)),
            (9056622339475612705, ((0, 1, 7, 20), (1, 1, 7, 20))),
            (12192903150573146565, ((0, 0, 7, 20), (1, 0, 7, 20))),
            (13198438256887338206, ((0, 4, 7, 19), (1, 4, 7, 19))),
            (13545190106622944802, ((0, 2, 7, 19), (1, 2, 7, 19))),
        ),
    ),
    40: (
        (
            (7, (('a', 1, 7, ''), ('a', 274, 280, ''), ('b', 1, 7, ''), ('b', 274, 280, ''))),
            (14, (('a', 1, 14, ''), ('a', 267, 280, ''), ('b', 1, 14, ''), ('b', 267, 280, ''))),
            (21, (('a', 1, 21, ''), ('a', 260, 280, ''), ('b', 1, 21, ''), ('b', 260, 280, ''))),
            (28, (('a', 1, 28, ''), ('a', 253, 280, ''), ('b', 1, 28, ''), ('b', 253, 280, ''))),
            (35, (('a', 1, 35, ''), ('a', 246, 280, ''), ('b', 1, 35, ''), ('b', 246, 280, ''))),
            (42, (('a', 1, 42, ''), ('a', 239, 280, ''), ('b', 1, 42, ''), ('b', 239, 280, ''))),
            (49, (('a', 1, 49, ''), ('a', 232, 280, ''), ('b', 1, 49, ''), ('b', 232, 280, ''))),
            (56, (('a', 1, 56, ''), ('a', 225, 280, ''), ('b', 1, 56, ''), ('b', 225, 280, ''))),
            (63, (('a', 1, 63, ''), ('a', 218, 280, ''), ('b', 1, 63, ''), ('b', 218, 280, ''))),
            (70, (('a', 1, 70, ''), ('a', 211, 280, ''), ('b', 1, 70, ''), ('b', 211, 280, ''))),
            (77, (('a', 1, 77, ''), ('a', 204, 280, ''), ('b', 1, 77, ''), ('b', 204, 280, ''))),
            (84, (('a', 1, 84, ''), ('a', 197, 280, ''), ('b', 1, 84, ''), ('b', 197, 280, ''))),
            (91, (('a', 1, 91, ''), ('a', 190, 280, ''), ('b', 1, 91, ''), ('b', 190, 280, ''))),
            (98, (('a', 1, 98, ''), ('a', 183, 280, ''), ('b', 1, 98, ''), ('b', 183, 280, ''))),
            (105, (('a', 1, 105, ''), ('a', 176, 280, ''), ('b', 1, 105, ''), ('b', 176, 280, ''))),
            (112, (('a', 1, 112, ''), ('a', 169, 280, ''), ('b', 1, 112, ''), ('b', 169, 280, ''))),
            (119, (('a', 1, 119, ''), ('a', 162, 280, ''), ('b', 1, 119, ''), ('b', 162, 280, ''))),
            (126, (('a', 1, 126, ''), ('a', 155, 280, ''), ('b', 1, 126, ''), ('b', 155, 280, ''))),
            (133, (('a', 1, 133, ''), ('a', 148, 280, ''), ('b', 1, 133, ''), ('b', 148, 280, ''))),
            (140, (('a', 1, 140, ''), ('a', 141, 280, ''), ('b', 1, 140, ''), ('b', 141, 280, ''))),
            (147, (('a', 1, 147, ''), ('a', 134, 280, ''), ('b', 1, 147, ''), ('b', 134, 280, ''))),
            (154, (('a', 1, 154, ''), ('a', 127, 280, ''), ('b', 1, 154, ''), ('b', 127, 280, ''))),
            (161, (('a', 1, 161, ''), ('a', 120, 280, ''), ('b', 1, 161, ''), ('b', 120, 280, ''))),
            (168, (('a', 1, 168, ''), ('a', 113, 280, ''), ('b', 1, 168, ''), ('b', 113, 280, ''))),
            (175, (('a', 1, 175, ''), ('a', 106, 280, ''), ('b', 1, 175, ''), ('b', 106, 280, ''))),
            (182, (('a', 1, 182, ''), ('a', 99, 280, ''), ('b', 1, 182, ''), ('b', 99, 280, ''))),
            (189, (('a', 1, 189, ''), ('a', 92, 280, ''), ('b', 1, 189, ''), ('b', 92, 280, ''))),
            (196, (('a', 1, 196, ''), ('a', 85, 280, ''), ('b', 1, 196, ''), ('b', 85, 280, ''))),
            (203, (('a', 1, 203, ''), ('a', 78, 280, ''), ('b', 1, 203, ''), ('b', 78, 280, ''))),
            (210, (('a', 1, 210, ''), ('a', 71, 280, ''), ('b', 1, 210, ''), ('b', 71, 280, ''))),
            (217, (('a', 1, 217, ''), ('a', 64, 280, ''), ('b', 1, 217, ''), ('b', 64, 280, ''))),
            (224, (('a', 1, 224, ''), ('a', 57, 280, ''), ('b', 1, 224, ''), ('b', 57, 280, ''))),
            (231, (('a', 1, 231, ''), ('a', 50, 280, ''), ('b', 1, 231, ''), ('b', 50, 280, ''))),
            (238, (('a', 1, 238, ''), ('a', 43, 280, ''), ('b', 1, 238, ''), ('b', 43, 280, ''))),
            (245, (('a', 1, 245, ''), ('a', 36, 280, ''), ('b', 1, 245, ''), ('b', 36, 280, ''))),
            (252, (('a', 1, 252, ''), ('a', 29, 280, ''), ('b', 1, 252, ''), ('b', 29, 280, ''))),
            (259, (('a', 1, 259, ''), ('a', 22, 280, ''), ('b', 1, 259, ''), ('b', 22, 280, ''))),
            (266, (('a', 1, 266, ''), ('a', 15, 280, ''), ('b', 1, 266, ''), ('b', 15, 280, ''))),
            (273, (('a', 1, 273, ''), ('a', 8, 280, ''), ('b', 1, 273, ''), ('b', 8, 280, ''))),
            (280, (('a', 1, 280, ''), ('b', 1, 280, ''))),
        ),
        (
            (3570648719445522482, ((0, 6, 7, 39), (1, 6, 7, 39))),
            (5411503375943124833, ((0, 5, 7, 39), (1, 5, 7, 39))),
            (5586684549945021205, ((0, 3, 7, 39), (1, 3, 7, 39))),
            (7801481687450501860, ((1, 275, 1, 1),)),
            (9056622339475612705, ((0, 1, 7, 40), (1, 1, 7, 40))),
            (12192903150573146565, ((0, 0, 7, 40), (1, 0, 7, 40))),
            (13198438256887338206, ((0, 4, 7, 39), (1, 4, 7, 39))),
            (13545190106622944802, ((0, 2, 7, 39), (1, 2, 7, 39))),
        ),
    ),
}

BASE_FIXTURES = {
    10: (
        (
            (6, (('added.py', 1, 6, ''), ('added.py', 55, 60, ''), ('base.py', 1, 6, ' (base)'), ('base.py', 55, 60, ' (base)'))),
            (60, (('added.py', 1, 60, ''), ('base.py', 1, 60, ' (base)'))),
        ),
        (
            (5531523441712866477, ((0, 0, 6, 10),)),
            (8364242034643722719, ((0, 55, 1, 1),)),
            (9442746884917799065, ((0, 2, 6, 9),)),
            (10758125032985364943, ((0, 3, 6, 9),)),
            (11594103334465303159, ((0, 1, 6, 9),)),
            (12641409264984641897, ((0, 4, 6, 9),)),
            (17221703711082538891, ((0, 5, 6, 9),)),
        ),
    ),
    20: (
        (
            (6, (('added.py', 1, 6, ''), ('added.py', 115, 120, ''), ('base.py', 1, 6, ' (base)'), ('base.py', 115, 120, ' (base)'))),
            (120, (('added.py', 1, 120, ''), ('base.py', 1, 120, ' (base)'))),
        ),
        (
            (5531523441712866477, ((0, 0, 6, 20),)),
            (8364242034643722719, ((0, 115, 1, 1),)),
            (9442746884917799065, ((0, 2, 6, 19),)),
            (10758125032985364943, ((0, 3, 6, 19),)),
            (11594103334465303159, ((0, 1, 6, 19),)),
            (12641409264984641897, ((0, 4, 6, 19),)),
            (17221703711082538891, ((0, 5, 6, 19),)),
        ),
    ),
    40: (
        (
            (6, (('added.py', 1, 6, ''), ('added.py', 235, 240, ''), ('base.py', 1, 6, ' (base)'), ('base.py', 235, 240, ' (base)'))),
            (240, (('added.py', 1, 240, ''), ('base.py', 1, 240, ' (base)'))),
        ),
        (
            (5531523441712866477, ((0, 0, 6, 40),)),
            (8364242034643722719, ((0, 235, 1, 1),)),
            (9442746884917799065, ((0, 2, 6, 39),)),
            (10758125032985364943, ((0, 3, 6, 39),)),
            (11594103334465303159, ((0, 1, 6, 39),)),
            (12641409264984641897, ((0, 4, 6, 39),)),
            (17221703711082538891, ((0, 5, 6, 39),)),
        ),
    ),
}

DISJOINT_FIXTURE = (
    (
        (6, (('single', 1, 6, ''), ('single', 19, 24, ''))),
        (12, (('single', 1, 12, ''), ('single', 13, 24, ''))),
    ),
    (
        (41243555946772703, ((0, 0, 6, 4),)),
        (2741810058747153693, ((0, 1, 6, 3),)),
        (3608878140776868585, ((0, 3, 6, 3),)),
        (6938063377504254473, ((0, 5, 6, 3),)),
        (11561008057818107891, ((0, 4, 6, 3),)),
        (16031272528810485963, ((0, 2, 6, 3),)),
    ),
)

BASE_NEGATIVE_FIXTURE = (
    (
        (6, (('single', 1, 6, ''), ('single', 19, 24, ''))),
        (12, (('single', 1, 12, ''), ('single', 13, 24, ''))),
    ),
    (
        (5531523441712866477, ((0, 0, 6, 4),)),
        (9442746884917799065, ((0, 2, 6, 3),)),
        (10758125032985364943, ((0, 3, 6, 3),)),
        (11594103334465303159, ((0, 1, 6, 3),)),
        (12641409264984641897, ((0, 4, 6, 3),)),
        (17221703711082538891, ((0, 5, 6, 3),)),
    ),
)


def counted_intra_scan(repetitions, row=ROW6):
    docs = [
        dc._doc_from_lines("a", row * repetitions),
        dc._doc_from_lines("b", row * repetitions + ["# b marker line"]),
    ]
    previous = (dc.PAIR_VISITS, dc.PAIR_ITERATIONS, dc.SCAN_WORK_UNITS)
    dc.PAIR_VISITS = 0
    dc.PAIR_ITERATIONS = 0
    dc.SCAN_WORK_UNITS = 0
    try:
        index = dc._build_index(docs)
        actual = {}
        dc._group_intra_pairs(docs, index, actual)
        visits, iterations, work = (
            dc.PAIR_VISITS, dc.PAIR_ITERATIONS, dc.SCAN_WORK_UNITS
        )
    finally:
        dc.PAIR_VISITS, dc.PAIR_ITERATIONS, dc.SCAN_WORK_UNITS = previous
    reference = pinned_reference(index, row, INTRA_FIXTURES[repetitions])
    return (
        visits, iterations, work,
        dc._sorted_candidates(actual), reference,
    )


# claim: issue-125-PR6:R6.F1/PR6:R6.F1/test_intra_pairing_work_is_linear
# claim text: intra-diff pairing over a six-line row repeated N times keeps
#   probe visits and normalized-line extension comparisons linearly bounded while
#   preserving the head 401c5d7 candidate set
# scenario: Scenario: Intra pairing work stays linear under repetition (PR6:R6.F1)
#   Given two files where A repeats a six-line row N times and B repeats the same content plus one marker
#   When the checker scans the file set for N and for 4N
#   Then inner-pair visits and normalized-line extension comparisons grow at most linearly with N
#   And the grouped candidate set is identical to head 401c5d7
def test_intra_pairing_work_is_linear():
    small_visits, _, small_work, small_actual, small_reference = counted_intra_scan(10)
    large_visits, _, large_work, large_actual, large_reference = counted_intra_scan(40)

    assert small_actual == small_reference
    assert large_actual == large_reference
    assert 0 < small_visits < large_visits
    assert 0 < small_work < large_work
    assert small_visits <= 10 * 10
    assert large_visits <= 10 * 40
    assert large_visits <= 6 * small_visits
    assert small_work <= 200 * 10
    assert large_work <= 200 * 40
    assert large_work <= 6 * small_work
    assert len(small_actual) == 10
    assert len(large_actual) == 40
    assert sorted(len(c.lines) for c in small_actual) == list(range(6, 61, 6))
    assert sorted(len(c.lines) for c in large_actual) == list(range(6, 241, 6))


# claim: issue-125-PR6:R6.F1/PR6:R6.F1/test_disjoint_alignment_pairing_work_preserves_locations
# claim text: disjoint repeated-block pairs at one relative alignment retain
#   every maximal block and occurrence location, while overlapping same-document
#   targets retain the historical None outcome at 401c5d7 without a candidate
# scenario: Scenario: Disjoint alignment pairs retain every location (PR6:R6.F1)
#   Given two documents with repeated six-line rows and disjoint pairs at alignment -9
#   And one document with overlapping same-document targets
#   When the checker scans the documents
#   Then both disjoint pairs and every occurrence location remain present
#   And overlapping same-document targets emit the historical None outcome at 401c5d7 without a candidate
def test_disjoint_alignment_pairing_work_preserves_locations():
    row = [f"row line {i} padded" for i in range(6)]
    other = [f"other line {i} padded" for i in range(6)]
    a = row + ["tail c padded"] + row + ["tail d padded"] + row
    b = (
        other + ["tail d padded", "tail d padded", "sep a padded"]
        + row + ["sep a padded"] + row + ["tail c padded"] + other
    )
    candidates = dc.find_candidates([("0", render(a)), ("1", render(b))])
    (row_candidate,) = [candidate for candidate in candidates if candidate.lines == tuple(row)]
    assert locs(row_candidate) == [
        ("0", 1, 6), ("0", 8, 13), ("0", 15, 20),
        ("1", 10, 15), ("1", 17, 22),
    ]

    single_docs = [dc._doc_from_lines("single", row * 4)]
    single_index = dc._build_index(single_docs)
    single_actual = {}
    dc._group_intra_pairs(single_docs, single_index, single_actual)
    assert dc._sorted_candidates(single_actual) == pinned_reference(
        single_index, row, DISJOINT_FIXTURE
    )


# claim: issue-125-PR5:R5.F1/PR5:R5.F1/test_maximal_block_outcomes_survive_pairing
# claim text: three files share a six-line core, while only A and B share a longer suffix; pairing must retain both distinct maximal blocks and every location
# scenario: Scenario: Core candidate keeps all three locations (R5.F1)
#   Given three files sharing a six-line core where only A and B share a longer suffix
#   When the maintainer runs the checker with --files
#   Then the six-line core candidate names all three files
#   And the longer A/B candidate is still reported
def test_maximal_block_outcomes_survive_pairing(tmp_path):
    core = [f"core line {i} padded" for i in range(6)]
    shared_suffix = ["shared suffix one padded", "shared suffix two padded"]
    a = write_file(tmp_path, "a.txt", core + shared_suffix + ["a tail padded"])
    b = write_file(tmp_path, "b.txt", core + shared_suffix + ["b tail padded"])
    c = write_file(
        tmp_path, "c.txt", core + ["c tail one padded", "c tail two padded"]
    )

    report = dc.scan_files([a, b, c])

    assert len(report.candidates) == 2
    by_lines = {candidate.lines: candidate for candidate in report.candidates}
    core_candidate = by_lines[tuple(core)]
    assert locs(core_candidate) == [(a, 1, 6), (b, 1, 6), (c, 1, 6)]
    longer_candidate = by_lines[tuple(core + shared_suffix)]
    assert locs(longer_candidate) == [(a, 1, 8), (b, 1, 8)]


def counted_diff_base_side_scan(tmp_path, repetitions):
    root = tmp_path / f"n{repetitions}"
    root.mkdir()
    repo = make_repo(root, {"base.py": ROW6 * repetitions})
    base = run_git(repo, "rev-parse", "HEAD")
    (repo / "added.py").write_text(
        render(ROW6 * repetitions + ["# head marker line"]), encoding="utf-8"
    )
    commit_all(repo, "head")
    calls = [0]
    original = dc._extend_match

    def counting(*args, **kwargs):
        if kwargs.get("same_doc") is False:
            calls[0] += 1
        return original(*args, **kwargs)

    dc._extend_match = counting
    try:
        report = dc.scan_diff(base, "HEAD", repo=str(repo))
    finally:
        dc._extend_match = original
    return calls[0], report.candidates


# claim: issue-125-PR5:R5.F2/PR5:R5.F2/test_diff_base_side_pairing_work_is_linear
# claim text: diff-mode base-side pairing over a six-line row repeated N times performs bounded, linearly growing _extend_match work rather than quadratic all-pairs probing
# scenario: Scenario: Base-side periodic pairing work stays linear (R5.F2)
#   Given a base file with a six-line row repeated N times and a head file repeating it plus one marker
#   When the maintainer runs the checker with --diff for increasing N
#   Then base-side _extend_match calls grow within a linear bound
def test_diff_base_side_pairing_work_is_linear(tmp_path):
    small_calls, _ = counted_diff_base_side_scan(tmp_path, 10)
    large_calls, _ = counted_diff_base_side_scan(tmp_path, 40)

    assert small_calls <= 4 * 10
    assert large_calls <= 4 * 40
    assert large_calls <= 6 * small_calls


# claim: issue-125-PR5:R5.F2/PR5:R5.F2/test_diff_base_side_report_stays_bounded
# claim text: diff-mode base-side scanning of periodic repetitions keeps a bounded representative report instead of one candidate per repetition
# scenario: Scenario: Base-side periodic report stays bounded (R5.F2)
#   Given a base file with a six-line row repeated N times and a head file repeating it plus one marker
#   When the maintainer runs the checker with --diff for increasing N
#   Then the report does not grow one candidate per repetition
def test_diff_base_side_report_stays_bounded(tmp_path):
    _, small_candidates = counted_diff_base_side_scan(tmp_path, 10)
    _, large_candidates = counted_diff_base_side_scan(tmp_path, 40)

    assert len(small_candidates) <= 2
    assert len(large_candidates) <= 2





def counted_base_side_run_scan(tmp_path, repetitions):
    root = tmp_path / f"run{repetitions}"
    root.mkdir()
    repo = make_repo(root, {"base.py": ROW6 * repetitions})
    base = run_git(repo, "rev-parse", "HEAD")
    (repo / "added.py").write_text(
        render(ROW6 * repetitions + ["# head marker line"]), encoding="utf-8"
    )
    commit_all(repo, "head")
    previous = (dc.PAIR_VISITS, dc.PAIR_ITERATIONS, dc.SCAN_WORK_UNITS)
    dc.PAIR_VISITS = 0
    dc.PAIR_ITERATIONS = 0
    dc.SCAN_WORK_UNITS = 0
    try:
        report = dc.scan_diff(base, "HEAD", repo=str(repo))
        visits, iterations, work = (
            dc.PAIR_VISITS, dc.PAIR_ITERATIONS, dc.SCAN_WORK_UNITS
        )
    finally:
        dc.PAIR_VISITS, dc.PAIR_ITERATIONS, dc.SCAN_WORK_UNITS = previous
    change_docs = [dc._doc_from_lines("added.py", ROW6 * repetitions + ["# head marker line"])]
    change_index = dc._build_index(change_docs)
    reference = tuple(
        pinned_reference(change_index, ROW6, BASE_FIXTURES[repetitions])
    )
    return visits, iterations, work, report.candidates, reference


# claim: issue-125-PR6:R6.F1/PR6:R6.F1/test_diff_base_side_run_licensed_work_is_linear
# claim text: base-side pairing over a six-line row repeated N times keeps
#   probe visits and normalized-line extension comparisons linearly bounded while
#   preserving the head 401c5d7 candidate set
# scenario: Scenario: Base-side pairing work stays linear under repetition (PR6:R6.F1)
#   Given a base file with a six-line row repeated N times and a head file repeating it plus one marker
#   When the checker runs --diff for N and for 4N
#   Then inner-pair visits and normalized-line extension comparisons grow at most linearly with N
#   And the grouped candidate set is identical to head 401c5d7
def test_diff_base_side_run_licensed_work_is_linear(tmp_path):
    small_visits, _, small_work, small_actual, small_reference = counted_base_side_run_scan(tmp_path, 10)
    large_visits, _, large_work, large_actual, large_reference = counted_base_side_run_scan(tmp_path, 40)

    assert small_actual == small_reference
    assert large_actual == large_reference
    assert 0 < small_visits < large_visits
    assert 0 < small_work < large_work
    assert small_visits <= 10 * 10
    assert large_visits <= 10 * 40
    assert large_visits <= 6 * small_visits
    assert small_work <= 200 * 10
    assert large_work <= 200 * 40
    assert large_work <= 6 * small_work
    assert len(small_actual) <= 2
    assert len(large_actual) <= 2


# claim: issue-125-PR7:R7.F3/PR7:R7.F3/test_pair_derivation_avoids_all_entry_pairs
# claim text: periodic pairing suppresses covered alignments before entry-pair probing
#   in both intra and base-side scans while preserving candidate locations
# scenario: Scenario: Pair derivation avoids all entry pairs (PR7:R7.F3)
#   Given a 7-line row repeated N times in file-set mode and a 6-line row repeated N times in both base and head in diff mode
#   When the checker scans at N and at 2N
#   Then counted outer pair iterations grow sub-quadratically between N and 2N
#   And probe and extension counters remain separate evidence
#   And candidate locations are preserved
def test_pair_derivation_avoids_all_entry_pairs(tmp_path):
    row7 = [f"row7 {i} padded" for i in range(7)]

    def files_scan(repetitions):
        a = write_file(tmp_path, f"pair-a-{repetitions}.txt", row7 * repetitions)
        b = write_file(
            tmp_path, f"pair-b-{repetitions}.txt",
            row7 * repetitions + ["# b marker line"],
        )
        previous = (dc.PAIR_VISITS, dc.PAIR_ITERATIONS, dc.SCAN_WORK_UNITS)
        dc.PAIR_VISITS = 0
        dc.PAIR_ITERATIONS = 0
        dc.SCAN_WORK_UNITS = 0
        try:
            report = dc.scan_files([a, b])
            visits, iterations, work = (
                dc.PAIR_VISITS, dc.PAIR_ITERATIONS, dc.SCAN_WORK_UNITS
            )
        finally:
            dc.PAIR_VISITS, dc.PAIR_ITERATIONS, dc.SCAN_WORK_UNITS = previous
        docs = [
            dc._doc_from_lines(a, row7 * repetitions),
            dc._doc_from_lines(b, row7 * repetitions + ["# b marker line"]),
        ]
        reference = pinned_reference(
            dc._build_index(docs), row7, ROW7_FIXTURES[repetitions],
            path_map={"a": a, "b": b},
        )
        return visits, iterations, work, report.candidates, tuple(reference)

    small_visits, small_iterations, small_work, small_actual, small_reference = (
        files_scan(20)
    )
    large_visits, large_iterations, large_work, large_actual, large_reference = (
        files_scan(40)
    )
    assert small_actual == small_reference
    assert large_actual == large_reference
    assert 0 < small_visits <= small_iterations < large_iterations
    assert 0 < large_visits <= large_iterations
    assert large_iterations < 4 * small_iterations
    assert 0 < small_work < large_work

    small_visits, small_iterations, small_work, small_actual, small_reference = (
        counted_base_side_run_scan(tmp_path, 20)
    )
    large_visits, large_iterations, large_work, large_actual, large_reference = (
        counted_base_side_run_scan(tmp_path, 40)
    )
    assert small_actual == small_reference
    assert large_actual == large_reference
    assert 0 < small_visits <= small_iterations < large_iterations
    assert 0 < large_visits <= large_iterations
    assert large_iterations < 4 * small_iterations
    assert 0 < small_work < large_work


# claim: issue-125-PR6:R6.F1/PR6:R6.F1/test_base_side_overlapping_same_document_stays_negative
# claim text: overlapping same-document targets in the base-side helper retain
#   the historical None outcome at 401c5d7 and never emit a positive candidate
# scenario: Scenario: Base-side overlapping same-document targets remain negative (PR6:R6.F1)
#   Given one document used as both the change-side and base-side document with overlapping periodic targets
#   When the base-side pairing helper scans it
#   Then overlapping targets emit the historical None outcome at 401c5d7 and no positive candidate
def test_base_side_overlapping_same_document_stays_negative():
    doc = dc._doc_from_lines("single", ROW6 * 4)
    index = dc._build_index([doc])
    actual = {}
    inventories = {id(doc): dc._certified_run_inventory(doc)}
    dc._group_base_side_pairs([doc], index, doc, actual, inventories, inventories[id(doc)])
    assert dc._sorted_candidates(actual) == pinned_reference(
        index, ROW6, BASE_NEGATIVE_FIXTURE
    )


def uncollapsed_fileset_candidates(documents):
    docs = [dc._doc_from_lines(path, text.splitlines()) for path, text in documents]
    repetitions = len(docs[0].texts) // len(ROW6)
    return pinned_reference(dc._build_index(docs), ROW6, INTRA_FIXTURES[repetitions])


def report_locations(candidates):
    return {
        (location.path, location.start_line, location.end_line, location.label)
        for candidate in candidates
        for location in candidate.locations
    }


# claim: issue-125-PR7:R7.F1/PR7:R7.F1/test_fileset_collapse_nested_block_locations
# claim text: file-set exact-repeat collapsing keeps each candidate's locations
#   associated with its own block and preserves cross-file occurrence families
# scenario: Scenario: File-set collapse preserves block-to-location association (PR7:R7.F1)
#   Given file A contains a 6-line row repeated 3 times and file B the same 18 lines plus one marker
#   When the checker scans A and B through the supported --files CLI
#   Then each reported candidate carries only ranges that contain its own block
#   And candidates of lengths 6, 12 and 18 each keep their own occurrence locations
#   And the cross-file A/B occurrence stays in one report family
def test_fileset_collapse_nested_block_locations(tmp_path):
    a = write_file(tmp_path, "a.txt", ROW6 * 3)
    b = write_file(tmp_path, "b.txt", ROW6 * 3 + ["# b marker line"])

    report = dc.scan_files([a, b])
    actual = sorted(
        (len(candidate.lines), tuple(locs(candidate)))
        for candidate in report.candidates
    )
    expected = sorted([
        (6, ((a, 1, 6), (a, 13, 18), (b, 1, 6), (b, 13, 18))),
        (12, ((a, 1, 12), (a, 7, 18), (b, 1, 12), (b, 7, 18))),
        (18, ((a, 1, 18), (b, 1, 18))),
    ])
    assert actual == expected

    proc = run_cli(["--files", a, b], tmp_path)
    assert proc.returncode == 0
    assert "3 duplicated blocks found" in proc.stdout


# claim: issue-125-PR6:R6.F1/PR6:R6.F1/test_fileset_report_collapses_exact_repeats_with_all_locations
# claim text: file-set exact-repeat report collapsing preserves each block's
#   own locations as repetitions double without relabelling occurrences
# scenario: Scenario: File-set report preserves block mappings (PR6:R6.F1)
#   Given two files where A repeats a six-line row N times and B repeats the same content plus one marker
#   When the checker scans the file set for N and for 4N
#   Then every candidate keeps the same block and locations as the head 401c5d7 uncollapsed fixture
#   And every occurrence location remains reported
def test_fileset_report_collapses_exact_repeats_with_all_locations():
    small_documents = [
        ("a", render(ROW6 * 10)),
        ("b", render(ROW6 * 10 + ["# b marker line"])),
    ]
    large_documents = [
        ("a", render(ROW6 * 40)),
        ("b", render(ROW6 * 40 + ["# b marker line"])),
    ]
    small_actual = dc.find_candidates(small_documents)
    large_actual = dc.find_candidates(large_documents)
    small_reference = uncollapsed_fileset_candidates(small_documents)
    large_reference = uncollapsed_fileset_candidates(large_documents)

    assert len(small_reference) == 10
    assert len(large_reference) == 40
    assert small_actual == small_reference
    assert large_actual == large_reference
    assert report_locations(small_actual) == report_locations(small_reference)
    assert report_locations(large_actual) == report_locations(large_reference)


# claim: issue-125-PR6:R6.F1/PR6:R6.F1/test_fileset_report_disjoint_covered_blocks_keep_representatives
# claim text: exact-repeat collapsing merges only identical block content and
#   retains every location for each distinct block across disjoint regions
# scenario: Scenario: File-set disjoint covered blocks retain block mappings (PR6:R6.F1)
#   Given two disjoint regions containing nested exact-repeat blocks
#   When the checker collapses the file-set report
#   Then each distinct block retains its own locations and every location remains present
def test_fileset_report_disjoint_covered_blocks_keep_representatives():
    unit = ("alpha padded", "beta padded")

    def candidate(length):
        return dc.Candidate(
            unit * (length // 2),
            tuple(
                dc.Location(path, start, start + length - 1)
                for path, start in (("a", 1), ("b", 1), ("a", 101), ("b", 101))
            ),
        )

    candidates = [candidate(6), candidate(12), candidate(18)]
    collapsed = dc._collapse_file_set_candidates(candidates)
    assert {c.lines: tuple(sorted(c.locations)) for c in collapsed} == {
        c.lines: tuple(sorted(c.locations)) for c in candidates
    }
    assert report_locations(collapsed) == report_locations(candidates)


if __name__ == "__main__":
    import pytest

    raise SystemExit(pytest.main([__file__, "-q"]))
