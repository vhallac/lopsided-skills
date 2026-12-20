#!/usr/bin/env python3
"""Behavioral tests for the advisory shared-material candidate lint.

Refs: issue #124 (2026-12-19 maintainer scope decisions — the permanent
record), tests/lint_shared_material.py (the lint under test).

The lint surfaces unregistered shared-material candidates: file pairs under
skills/ sharing a block of >= MIN_COMMON_BLOCK (6, pinned tuning constant)
consecutive normalized lines, minus registry-carried and excluded pairs.
These tests pin the observable behavior with temp-dir fixtures; the acceptance
test additionally runs the lint on the real tree, prints its full report, and
asserts only the exit status (the advisory contract: findings never fail).

Run: python3 tests/test_lint_shared_material.py
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import lint_shared_material as lint

REPO = Path(__file__).resolve().parent.parent
LINT_SCRIPT = REPO / "tests" / "lint_shared_material.py"

CLEAN_MESSAGE = "no unregistered shared-material candidates"

# Six normalized lines (>=4 chars each after trimming) forming the shared
# block candidates are made of; the threshold 6 is the pinned tuning constant.
SHARED_BLOCK = [
    "shared block line one of the candidate pair",
    "shared block line two of the candidate pair",
    "shared block line three of the candidate pair",
    "shared block line four of the candidate pair",
    "shared block line five of the candidate pair",
    "shared block line six of the candidate pair",
]


def doc_with(block, filler="unique filler text for this document only"):
    """A markdown-ish document carrying the shared block plus unique filler."""
    return "\n".join([filler] + block + [filler + " tail"]) + "\n"


def run_lint_on(repo):
    """Run lint.run(repo); return (report_text, exit_status)."""
    return lint.run(repo)


class LintFixture(unittest.TestCase):
    """Base: builds throwaway repos with a copied lint and skills/ fixtures."""

    def make_repo(self, skills=None, registry=None):
        """Create a temp repo root; returns its Path.

        skills maps repo-relative paths (e.g. skills/alpha/SKILL.md) to text
        content (or raw bytes). registry is written verbatim as
        tests/shared-material.json when given.
        """
        root = Path(tempfile.mkdtemp(prefix="issue-124-lint-"))
        self.addCleanup(shutil.rmtree, root, True)
        (root / "tests").mkdir()
        shutil.copy(LINT_SCRIPT, root / "tests" / "lint_shared_material.py")
        for relpath, content in (skills or {}).items():
            path = root / relpath
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, bytes):
                path.write_bytes(content)
            else:
                path.write_text(content)
        if registry is not None:
            (root / "tests" / "shared-material.json").write_text(
                json.dumps(registry))
        return root

    def run_subprocess_lint(self, repo):
        """Run the copied lint as a subprocess; return CompletedProcess."""
        return subprocess.run(
            [sys.executable, str(repo / "tests" / "lint_shared_material.py")],
            capture_output=True, text=True, timeout=60)


class TestScenarioScenarios(LintFixture):

    # claim: issue-124-candidate-lint-SC-1/1/test_acceptance_runs_lint_on_real_tree
    # claim text: running the repo's acceptance verification executes the shared-material candidate lint as part of the run; the run prints the lint's full report on the real tree and the run still passes
    # scenario: Scenario: Acceptance verification runs the candidate lint
    #   Given the standalone test scripts under tests/
    #   When the maintainer runs the repo's acceptance verification
    #   Then the shared-material candidate lint executes on the real tree
    #   And its full report is printed and the run still passes
    def test_acceptance_runs_lint_on_real_tree(self):
        """SC-1: the acceptance verification runs the lint on the real tree,
        prints its full report, and the run still passes."""
        proc = subprocess.run(
            [sys.executable, str(LINT_SCRIPT)],
            capture_output=True, text=True, timeout=60)
        # Print the full report so the verification run shows it.
        sys.stdout.write(proc.stdout)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    # claim: issue-124-candidate-lint-SC-2/2/test_near_identical_pair_warns
    # claim text: a candidate is a file pair under skills/ sharing a block of at least 6 consecutive normalized lines and named by no registry entry; it is reported as a warning naming both files with line ranges and the shared block preview
    # scenario: Scenario: Near-identical unregistered pair is a candidate
    #   Given two text files under skills/ sharing a block of 6 consecutive normalized lines
    #   And no tests/shared-material.json entry names the pair
    #   When the lint runs
    #   Then a warning names both files with line ranges and the shared block preview
    def test_near_identical_pair_warns(self):
        """SC-2: two unregistered cross-skill files sharing 6 normalized lines
        produce a warning naming both files with line ranges and a preview."""
        repo = self.make_repo(skills={
            "skills/alpha/SKILL.md": doc_with(SHARED_BLOCK, "alpha filler text"),
            "skills/beta/NOTES.md": doc_with(SHARED_BLOCK, "beta filler text"),
        }, registry=[])
        report, status = run_lint_on(repo)
        self.assertEqual(status, 0)
        self.assertIn("skills/alpha/SKILL.md", report)
        self.assertIn("skills/beta/NOTES.md", report)
        self.assertIn("lines 2-7", report)
        self.assertIn("shared block (first 3 of 6 normalized lines):", report)
        for line in SHARED_BLOCK[:3]:
            self.assertIn("| {}".format(line), report)
        self.assertNotIn(CLEAN_MESSAGE, report)

    # claim: issue-124-candidate-lint-SC-8/2/test_five_line_shared_block_stays_clean
    # claim text: a pair sharing exactly 5 consecutive normalized lines is below the pinned candidate threshold and yields no warning; the clean message prints and the exit status is 0
    # scenario: Scenario: N-1 boundary — a 5-line shared block stays clean
    #   Given two cross-skill files sharing exactly 5 consecutive normalized lines
    #   When the lint runs
    #   Then no candidate pair is reported and the clean message prints
    def test_five_line_shared_block_stays_clean(self):
        """SC-8 (N-1 boundary of SC-2's threshold): 5 shared lines stay below
        the pinned threshold of 6 — clean message, exit 0."""
        repo = self.make_repo(skills={
            "skills/alpha/SKILL.md": doc_with(SHARED_BLOCK[:5], "alpha filler text"),
            "skills/beta/NOTES.md": doc_with(SHARED_BLOCK[:5], "beta filler text"),
        }, registry=[])
        report, status = run_lint_on(repo)
        self.assertEqual(status, 0)
        self.assertIn(CLEAN_MESSAGE, report)
        self.assertNotIn("WARNING", report)
        self.assertNotIn("skills/alpha/SKILL.md", report)
        self.assertNotIn("skills/beta/NOTES.md", report)

    # claim: issue-124-candidate-lint-SC-9/2/test_seven_line_shared_block_warns
    # claim text: a pair sharing exactly 7 consecutive normalized lines exceeds the pinned threshold of 6 and is reported as one warning naming both files with line ranges and a preview of the 7-line shared block
    # scenario: Scenario: N+1 boundary — a 7-line shared block warns
    #   Given two cross-skill files sharing exactly 7 consecutive normalized lines
    #   When the lint runs
    #   Then one candidate pair is reported with both paths, line ranges, and a preview of the 7-line block
    def test_seven_line_shared_block_warns(self):
        """SC-9 (N+1 boundary of SC-2's threshold): 7 shared lines cross the
        pinned threshold — one warning with both files, line ranges, preview."""
        block = SHARED_BLOCK + [
            "shared block line seven of the candidate pair",
        ]
        repo = self.make_repo(skills={
            "skills/alpha/SKILL.md": doc_with(block, "alpha filler text"),
            "skills/beta/NOTES.md": doc_with(block, "beta filler text"),
        }, registry=[])
        report, status = run_lint_on(repo)
        self.assertEqual(status, 0)
        self.assertIn("skills/alpha/SKILL.md", report)
        self.assertIn("skills/beta/NOTES.md", report)
        self.assertEqual(
            report.count("WARNING: possible unregistered shared material"), 1)
        self.assertIn("lines 2-8", report)
        self.assertIn("shared block (first 3 of 7 normalized lines):", report)
        for line in block[:3]:
            self.assertIn("| {}".format(line), report)

    # claim: issue-124-candidate-lint-SC-3/2/test_registered_pair_suppressed
    # claim text: a candidate pair is suppressed when both files are carriers of the same tests/shared-material.json entry at the entry path
    # scenario: Scenario: Registered pair is suppressed
    #   Given two carrier files of one tests/shared-material.json entry at the entry path
    #   When the lint runs
    #   Then no warning names the pair
    def test_registered_pair_suppressed(self):
        """SC-3: a pair named by one registry entry at the entry path is
        suppressed — the drift test owns it."""
        registry = [{
            "id": "fixture-shared-table",
            "kind": "fragment",
            "carriers": ["alpha", "beta"],
            "note": "test fixture entry",
        }]
        repo = self.make_repo(skills={
            "skills/alpha/SKILL.md": doc_with(SHARED_BLOCK, "alpha filler text"),
            "skills/beta/SKILL.md": doc_with(SHARED_BLOCK, "beta filler text"),
        }, registry=registry)
        report, status = run_lint_on(repo)
        self.assertEqual(status, 0)
        self.assertNotIn("skills/alpha/SKILL.md", report.split("Summary:")[0])
        self.assertIn(CLEAN_MESSAGE, report)

    # claim: issue-124-candidate-lint-SC-4/2/test_excluded_pair_not_warned
    # claim text: a candidate pair on the lint's exclusion list is suppressed — no warning names it
    # scenario: Scenario: Excluded pair is not warned
    #   Given a file pair on the lint's exclusion list
    #   When the lint runs
    #   Then no warning names the pair
    def test_excluded_pair_not_warned(self):
        """SC-4: a pair on the exclusion list is not warned — the mechanism
        is exercised on a fixture pair."""
        pair = ("skills/alpha/SKILL.md", "skills/beta/NOTES.md")
        repo = self.make_repo(skills={
            "skills/alpha/SKILL.md": doc_with(SHARED_BLOCK, "alpha filler text"),
            "skills/beta/NOTES.md": doc_with(SHARED_BLOCK, "beta filler text"),
        }, registry=[])
        # Baseline: without exclusion the pair warns.
        report, _ = run_lint_on(repo)
        self.assertNotIn(CLEAN_MESSAGE, report)
        # With the pair excluded: no warning.
        original = lint.EXCLUDED_PAIRS
        self.addCleanup(setattr, lint, "EXCLUDED_PAIRS", original)
        lint.EXCLUDED_PAIRS = {**original, frozenset(pair): "fixture reason"}
        report, status = run_lint_on(repo)
        self.assertEqual(status, 0)
        self.assertIn(CLEAN_MESSAGE, report)

    # claim: issue-124-candidate-lint-SC-5/3/test_report_content_and_summary
    # claim text: every warning lists both file paths, line ranges, the first lines of the shared block, and the disposition reminder to register, deduplicate, or leave; a closing summary line is printed
    # scenario: Scenario: Report carries ranges, preview, and disposition reminder
    #   Given at least one candidate pair
    #   When the lint completes
    #   Then each warning lists both paths, line ranges, the first lines of the shared block, and the reminder to register, deduplicate, or leave
    #   And a closing summary line is printed
    def test_report_content_and_summary(self):
        """SC-5: every warning lists both paths, line ranges, the shared-block
        preview, and the disposition reminder; a closing summary is printed."""
        repo = self.make_repo(skills={
            "skills/alpha/SKILL.md": doc_with(SHARED_BLOCK, "alpha filler text"),
            "skills/beta/NOTES.md": doc_with(SHARED_BLOCK, "beta filler text"),
        }, registry=[])
        report, status = run_lint_on(repo)
        self.assertEqual(status, 0)
        self.assertIn("WARNING: possible unregistered shared material", report)
        # Both paths and their line ranges of the shared block are listed.
        self.assertIn("skills/alpha/SKILL.md  lines 2-7", report)
        self.assertIn("skills/beta/NOTES.md  lines 2-7", report)
        # The shared-block preview carries the first lines of the block.
        self.assertIn("shared block (first 3 of 6 normalized lines):", report)
        self.assertIn("    | shared block line one of the candidate pair",
                      report)
        self.assertIn("disposition: register via tests/shared-material.json,"
                      " deduplicate by hand, or leave", report)
        self.assertIn("Summary: 1 candidate pair(s);", report)

    # claim: issue-124-candidate-lint-SC-6/4/test_findings_never_fail_the_run
    # claim text: the lint exits 0 regardless of findings — a warning can never fail a verification run
    # scenario: Scenario: Findings never fail the run
    #   Given at least one candidate pair
    #   When the lint completes
    #   Then the exit status is 0
    def test_findings_never_fail_the_run(self):
        """SC-6: candidates present, the exit status is still 0 — a warning
        can never fail a verification run."""
        repo = self.make_repo(skills={
            "skills/alpha/SKILL.md": doc_with(SHARED_BLOCK, "alpha filler text"),
            "skills/beta/NOTES.md": doc_with(SHARED_BLOCK, "beta filler text"),
        }, registry=[])
        report, status = run_lint_on(repo)
        self.assertEqual(status, 0)
        self.assertNotIn(CLEAN_MESSAGE, report)
        proc = self.run_subprocess_lint(repo)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    # claim: issue-124-candidate-lint-EXT-1/E2.a/test_clean_tree_message
    # claim text: when no candidate pairs remain after suppression, the lint reports "no unregistered shared-material candidates" and the run continues
    # scenario: Scenario: Clean tree reports no candidates
    #   Given no candidate pairs remain after suppression
    #   When the lint completes
    #   Then it prints "no unregistered shared-material candidates"
    def test_clean_tree_message(self):
        """EXT-1: with no candidate pairs remaining, the clean message prints."""
        repo = self.make_repo(skills={
            "skills/alpha/SKILL.md": doc_with(SHARED_BLOCK, "alpha filler text"),
            "skills/beta/NOTES.md": doc_with(["distinct line for beta only one",
                                              "distinct line for beta only two"],
                                             "beta filler text"),
        }, registry=[])
        report, status = run_lint_on(repo)
        self.assertEqual(status, 0)
        self.assertIn(CLEAN_MESSAGE, report)

    # claim: issue-124-candidate-lint-EXT-2/E2.b/test_non_decodable_skipped
    # claim text: a scanned file that is not decodable text is skipped and the skip is noted in the summary
    # scenario: Scenario: Non-decodable file is skipped
    #   Given a file under skills/ that is not decodable text
    #   When the lint runs
    #   Then the file is skipped and the skip is noted in the summary
    def test_non_decodable_skipped(self):
        """EXT-2: a file under skills/ that is not decodable text is skipped
        and the skip is noted in the summary."""
        repo = self.make_repo(skills={
            "skills/alpha/SKILL.md": doc_with(SHARED_BLOCK, "alpha filler text"),
            "skills/beta/binary.md": b"\xff\xfe\x00\x01not utf-8\x80\x81",
        }, registry=[])
        report, status = run_lint_on(repo)
        self.assertEqual(status, 0)
        self.assertIn("1 non-decodable file(s) skipped", report)
        self.assertIn("skills/beta/binary.md", report)

    # claim: issue-124-candidate-lint-EXT-3/E3.a/test_malformed_registry_fails
    # claim text: a malformed shared-material registry is an internal error — the error is reported and the exit status is nonzero
    # scenario: Scenario: Internal error fails the lint
    #   Given a malformed shared-material registry or an unreadable file
    #   When the lint runs
    #   Then the internal error is reported and the exit status is nonzero
    def test_malformed_registry_fails(self):
        """EXT-3: a malformed registry is an internal error — reported and
        nonzero exit status."""
        repo = self.make_repo(skills={
            "skills/alpha/SKILL.md": doc_with(SHARED_BLOCK, "alpha filler text"),
        })
        (repo / "tests" / "shared-material.json").write_text("[{oops")
        proc = self.run_subprocess_lint(repo)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("internal error", proc.stderr)


class TestScopeRules(LintFixture):
    """Maintainer decisions (issue #124, 2026-12-19): 1. cross-skill pairs
    only; 2. test files excluded from detection; 3. script-to-script pairs
    out of scope. Each test carries its scope-rule claim block (BR-1..BR-3,
    recorded as business rules BVR-1..BVR-3 in the issue #124 use case; BR-4
    extends rule 3's structural definition per the R1.F5 operator amendment)."""

    # claim: issue-124-candidate-lint-BR-1/BVR-1/test_same_skill_pair_never_warns
    # claim text: same-skill pairs are never candidates — a shared block inside one skill is out of detection scope (maintainer scope rule 1)
    # scenario: Scenario: same-skill pairs are never candidates
    #   Given two files in one skill sharing a block of 6 consecutive normalized lines
    #   When the lint runs
    #   Then no candidate pair is reported and the clean message prints
    def test_same_skill_pair_never_warns(self):
        repo = self.make_repo(skills={
            "skills/alpha/SKILL.md": doc_with(SHARED_BLOCK, "alpha filler text"),
            "skills/alpha/NOTES.md": doc_with(SHARED_BLOCK, "alpha filler text"),
        }, registry=[])
        report, status = run_lint_on(repo)
        self.assertEqual(status, 0)
        self.assertIn(CLEAN_MESSAGE, report)

    # claim: issue-124-candidate-lint-BR-2/BVR-2/test_test_files_excluded
    # claim text: test files never participate in detection — pairs of test files are out of detection scope (maintainer scope rule 2)
    # scenario: Scenario: test files never participate in detection
    #   Given two test files in different skills sharing a block of 6 consecutive normalized lines
    #   When the lint runs
    #   Then no candidate pair is reported and the clean message prints
    def test_test_files_excluded(self):
        repo = self.make_repo(skills={
            "skills/alpha/test_helper.py": doc_with(SHARED_BLOCK, "alpha filler"),
            "skills/beta/test_helper.py": doc_with(SHARED_BLOCK, "beta filler"),
        }, registry=[])
        report, status = run_lint_on(repo)
        self.assertEqual(status, 0)
        self.assertIn(CLEAN_MESSAGE, report)

    # claim: issue-124-candidate-lint-BR-3/BVR-3/test_script_script_pairs_excluded
    # claim text: script-to-script pairs are never candidates — a script file is any file under a scripts/ directory or carrying a script suffix (maintainer scope rule 3; structural definition per R1.F5 operator amendment)
    # scenario: Scenario: script-to-script pairs are out of scope
    #   Given two script files in different skills sharing a block of 6 consecutive normalized lines
    #   When the lint runs
    #   Then no candidate pair is reported and the clean message prints
    def test_script_script_pairs_excluded(self):
        repo = self.make_repo(skills={
            "skills/alpha/scripts/tool.sh": doc_with(SHARED_BLOCK, "alpha script"),
            "skills/beta/scripts/tool.sh": doc_with(SHARED_BLOCK, "beta script"),
        }, registry=[])
        report, status = run_lint_on(repo)
        self.assertEqual(status, 0)
        self.assertIn(CLEAN_MESSAGE, report)

    # claim: issue-124-candidate-lint-BR-4/BVR-4/test_extensionless_scripts_under_scripts_dir_excluded
    # claim text: scriptness is structural — a file with no script suffix but a scripts/ directory component is still a script, so such pairs never become candidates (maintainer scope rule 3; structural definition per R1.F5 operator amendment)
    # scenario: Scenario: scriptness is structural for files under scripts/
    #   Given two files in different skills sharing a block of 6 consecutive normalized lines
    #   And each file has no suffix and a scripts/ directory component
    #   When the lint runs
    #   Then no candidate pair is reported and the clean message prints
    def test_extensionless_scripts_under_scripts_dir_excluded(self):
        repo = self.make_repo(skills={
            "skills/alpha/scripts/Makefile": doc_with(SHARED_BLOCK, "alpha make"),
            "skills/beta/scripts/Makefile": doc_with(SHARED_BLOCK, "beta make"),
        }, registry=[])
        report, status = run_lint_on(repo)
        self.assertEqual(status, 0)
        self.assertIn(CLEAN_MESSAGE, report)


class TestRegistryHandling(LintFixture):
    """Registry validation and per-kind pair resolution (issue #124,
    tests/shared-material.json contract). Sibling of the EXT-4 claim over the
    validation branches invalid JSON does not reach, plus the SC-7 kind
    resolution. The resolution test is direct because end-to-end script-entry
    suppression is unreachable under scope rule 3 on any tree."""

    # claim: issue-124-candidate-lint-EXT-4/E4.a/test_malformed_registry_variants_fail
    # claim text: any malformed registry content beyond invalid JSON — a top level that is not a list, an entry that is not an object, a missing or empty id, an unknown kind, empty carriers, a script entry without a path, or a present path that is empty or not a string — is an internal error: reported and nonzero exit
    # scenario: Scenario: malformed registry entries are internal errors
    #   Given a shared-material registry beyond invalid JSON whose content
    #   violates at least one structural constraint — a top level that is not
    #   a list, an entry that is not an object, a missing or empty id, an
    #   unknown kind, empty carriers, a script entry without a path, or a
    #   present path that is empty or not a string
    #   When the lint runs
    #   Then the internal error is reported and the exit status is nonzero
    def test_malformed_registry_variants_fail(self):
        """EXT-4 sibling: every load_registry validation branch beyond invalid
        JSON is an internal error — reported on stderr, nonzero exit."""
        registry_path = "tests/shared-material.json"
        variants = [
            # top level is not a list
            {"id": "x", "kind": "reference", "carriers": ["alpha"]},
            # entry is not an object
            ["just a string"],
            # entry with a missing id
            [{"kind": "reference", "carriers": ["alpha"]}],
            # entry with a blank id
            [{"id": "   ", "kind": "reference", "carriers": ["alpha"]}],
            # entry with an unknown kind
            [{"id": "x", "kind": "docs", "carriers": ["alpha"]}],
            # entry with empty carriers
            [{"id": "x", "kind": "reference", "carriers": []}],
            # script entry without a path
            [{"id": "x", "kind": "script", "carriers": ["alpha"]}],
            # entry with an empty path
            [{"id": "x", "kind": "reference", "carriers": ["alpha"],
              "path": ""}],
            # entry with a non-string path
            [{"id": "x", "kind": "reference", "carriers": ["alpha"],
              "path": 42}],
        ]
        for variant in variants:
            with self.subTest(variant=variant):
                repo = self.make_repo(skills={
                    "skills/alpha/SKILL.md": doc_with(
                        SHARED_BLOCK, "alpha filler text"),
                })
                (repo / registry_path).write_text(json.dumps(variant))
                proc = self.run_subprocess_lint(repo)
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn("internal error", proc.stderr)

    # claim: issue-124-candidate-lint-SC-7/2/test_registered_pairs_resolve_per_kind
    # claim text: registry entries resolve to the file pairs they suppress per kind — a script entry at the entry path, a fragment entry at the carrier SKILL.md default; a pathless non-fragment entry resolves to no pair and is skipped
    # scenario: Scenario: registry entries resolve per kind
    #   Given a registry entry of each kind
    #   When the lint resolves the entry file pair
    #   Then a script entry resolves at the entry path
    #   And a fragment entry resolves at the carrier SKILL.md default
    #   And a pathless non-fragment entry resolves to no pair and is skipped
    def test_registered_pairs_resolve_per_kind(self):
        """SC-7: per-kind resolution of registered_pairs — script entries at
        the entry path, fragments at the carrier SKILL.md default, pathless
        non-fragment entries contribute no pair."""
        entries = [
            {"id": "shared-tool", "kind": "script",
             "carriers": ["alpha", "beta"], "path": "scripts/tool.sh"},
            {"id": "shared-table", "kind": "fragment",
             "carriers": ["alpha", "beta"]},
            {"id": "shared-ref", "kind": "reference",
             "carriers": ["alpha", "beta"]},
        ]
        pairs = lint.registered_pairs(entries)
        self.assertIn(frozenset(("skills/alpha/scripts/tool.sh",
                                 "skills/beta/scripts/tool.sh")), pairs)
        self.assertIn(frozenset(("skills/alpha/SKILL.md",
                                 "skills/beta/SKILL.md")), pairs)
        # The pathless reference entry resolves to no pair and is skipped:
        # exactly the two resolvable pairs exist.
        self.assertEqual(len(pairs), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)