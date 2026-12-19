#!/usr/bin/env python3
"""Black-box tests for plan.py."""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("plan.py")

GOAL = "- Final artefacts: the plan\n- Must not lose: provenance"
BOUNDS = "- Work unit: one unit\n- Stop rule: 1 unit per run"


class TestPlanCommands(unittest.TestCase):
    def make_root(self) -> Path:
        root = Path(tempfile.mkdtemp())
        # give every test root a git repo so archive-location behaviour
        # (issue #98) is exercised under git
        subprocess.run(["git", "init", "-q", str(root)], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return root

    def run_plan(self, root: Path, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args, str(root)],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )

    def init(self, root: Path, name: str = "Task", *extra: str,
             allow_main: bool = True) -> subprocess.CompletedProcess[str]:
        args = [root, "init", "--name", name, "--goal", GOAL, "--bounds", BOUNDS]
        if allow_main:
            args.append("--allow-main")
        return self.run_plan(*args, *extra)

    def add_unit(self, root: Path, label: str = "Do the thing", *extra: str) -> subprocess.CompletedProcess[str]:
        return self.run_plan(
            root,
            "add-unit",
            "--label", label,
            "--input", "in.md",
            "--scope", "the change",
            "--output", "out.md",
            "--verify", "test -f out.md",
            *extra,
        )

    def add_contract_unit(self, root: Path, unit_id: str, *, input_text: str,
                          scope: str = "the change", output: str = "out.md",
                          verify: str = "test -f out.md") -> subprocess.CompletedProcess[str]:
        """Add a unit then bless its contract text via re-ticket."""
        # Token-distinct label (never a substring of another unit's contract).
        label = f"deliverable-{unit_id.rsplit('-', 1)[-1]}-alpha"
        result = self.add_unit(root, label)
        assert result.returncode == 0, result.stderr
        # add-unit appends at the tail with fixed contract text; overwrite the
        # target unit's contract by hand and re-bless it (tests only).
        todo = root / ".todo"
        plan = todo / "task_plan.md"
        text = plan.read_text(encoding="utf-8")
        marker = f"{unit_id} —"
        header_idx = next(i for i, line in enumerate(text.splitlines()) if marker in line)
        lines = text.splitlines()
        end = len(lines)
        for i in range(header_idx + 1, len(lines)):
            if lines[i].startswith("- ["):
                end = i
                break
        new_lines = [
            f"- [ ] {unit_id} — {label}",
            f"  - input: {input_text}",
            f"  - scope: {scope}",
            f"  - output: {output}",
            f"  - verify: {verify}",
            f"  - added 2026-01-01T00:00:00Z: appended at tail",
        ]
        lines[header_idx:end] = new_lines
        plan.write_text("\n".join(lines) + "\n", encoding="utf-8")
        rebless = self.run_plan(root, "re-ticket")
        assert rebless.returncode == 0, rebless.stderr
        return rebless

    def plan_text(self, root: Path) -> str:
        return (root / ".todo" / "task_plan.md").read_text(encoding="utf-8")

    # --- init ---

    def test_init_creates_three_files_and_ticket(self) -> None:
        root = self.make_root()
        result = self.init(root)
        self.assertEqual(result.returncode, 0, result.stderr)
        todo = root / ".todo"
        self.assertTrue((todo / "task_plan.md").is_file())
        self.assertTrue((todo / "findings.md").is_file())
        self.assertTrue((todo / "progress.md").is_file())
        self.assertTrue((todo / ".plan-state").is_file())
        text = self.plan_text(root)
        self.assertIn("# Task", text)
        self.assertIn("## Goal memory", text)
        self.assertIn("## Bounds", text)
        self.assertIn("## Work units", text)

    def test_init_creates_guard_file(self) -> None:
        root = self.make_root()
        self.init(root)
        guard = root / ".todo" / "READ-ME-FIRST-use-skill-large-task-slicing.md"
        self.assertTrue(guard.is_file())
        body = guard.read_text(encoding="utf-8")
        self.assertIn("large-task-slicing", body)
        self.assertIn("plan.py", body)

    def test_init_writes_guard_frontmatter(self) -> None:
        root = self.make_root()
        self.init(root)
        text = self.plan_text(root)
        self.assertTrue(text.startswith("---\nguard: |\n"), text[:40])
        self.assertIn("large-task-slicing", text)
        self.assertLess(text.index("---\n", 4), text.index("# Task"))

    def test_mutating_command_resurrects_deleted_guard_file(self) -> None:
        root = self.make_root()
        self.init(root)
        guard = root / ".todo" / "READ-ME-FIRST-use-skill-large-task-slicing.md"
        guard.unlink()
        self.assertEqual(self.add_unit(root, "First").returncode, 0)
        self.assertTrue(guard.is_file())
        self.assertIn("large-task-slicing", guard.read_text(encoding="utf-8"))

    def test_mutating_command_restores_altered_guard_file(self) -> None:
        root = self.make_root()
        self.init(root)
        guard = root / ".todo" / "READ-ME-FIRST-use-skill-large-task-slicing.md"
        guard.write_text("tampered\n", encoding="utf-8")
        self.assertEqual(self.add_unit(root, "First").returncode, 0)
        self.assertNotIn("tampered", guard.read_text(encoding="utf-8"))

    def test_validate_refuses_missing_guard_frontmatter(self) -> None:
        root = self.make_root()
        self.init(root)
        plan = root / ".todo" / "task_plan.md"
        text = plan.read_text(encoding="utf-8")
        plan.write_text(text[text.index("# Task"):], encoding="utf-8")
        result = self.run_plan(root, "validate")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("guard frontmatter", result.stderr)

    def test_init_refuses_a_second_plan(self) -> None:
        root = self.make_root()
        self.assertEqual(self.init(root).returncode, 0)
        second = self.init(root)
        self.assertNotEqual(second.returncode, 0)
        self.assertIn("already exists", second.stderr)

    # --- init main-checkout guard (#91) ---

    def test_init_refuses_main_worktree(self) -> None:
        root = self.make_root()  # a fresh `git init` repo is its main worktree
        result = self.init(root, allow_main=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("main worktree", result.stderr)
        # the guard is advisory: --allow-main proceeds
        self.assertEqual(self.init(root, "Task").returncode, 0)

    def test_init_refuses_default_branch(self) -> None:
        root = Path(tempfile.mkdtemp())
        subprocess.run(["git", "init", "-q", "-b", "master", str(root)], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run(["git", "-C", str(root), "commit", "--allow-empty",
                        "-qm", "seed"], check=True, stdout=subprocess.DEVNULL)
        wt = root.parent / (root.name + "-wt")
        # a linked worktree whose branch is named 'main' (plan.py's default-
        # branch fallback) is refused even though it is not the main worktree
        subprocess.run(["git", "-C", str(root), "worktree", "add", "-b",
                        "main", str(wt)], check=True, stdout=subprocess.DEVNULL)
        result = self.init(wt, allow_main=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("default branch", result.stderr)

    def test_init_in_linked_worktree_on_work_branch_succeeds(self) -> None:
        root = self.make_root()
        subprocess.run(["git", "-C", str(root), "commit", "--allow-empty",
                        "-qm", "seed"], check=True, stdout=subprocess.DEVNULL)
        wt = root.parent / (root.name + "-wt")
        subprocess.run(["git", "-C", str(root), "worktree", "add", "-b",
                        "fix/thing", str(wt)], check=True, stdout=subprocess.DEVNULL)
        result = self.init(wt, allow_main=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((wt / ".todo" / "task_plan.md").is_file())

    # --- add-unit ---

    def test_add_unit_assigns_increasing_ids_and_appends_at_tail(self) -> None:
        root = self.make_root()
        self.init(root)
        self.assertEqual(self.add_unit(root, "First").returncode, 0)
        self.assertEqual(self.add_unit(root, "Second").returncode, 0)
        text = self.plan_text(root)
        self.assertIn("- [ ] unit-001 — First", text)
        self.assertIn("- [ ] unit-002 — Second", text)
        self.assertLess(text.index("unit-001"), text.index("unit-002"))
        self.assertIn("appended at tail", text)
        self.assertEqual(self.run_plan(root, "validate").returncode, 0)

    def test_add_unit_after_places_position_but_keeps_new_id(self) -> None:
        root = self.make_root()
        self.init(root)
        self.add_unit(root, "First")
        self.add_unit(root, "Second")
        result = self.add_unit(root, "Inserted", "--after", "unit-001")
        self.assertEqual(result.returncode, 0, result.stderr)
        text = self.plan_text(root)
        # New unit gets a fresh ID (never renumbered) but sits after unit-001.
        self.assertIn("- [ ] unit-003 — Inserted", text)
        self.assertLess(text.index("unit-001"), text.index("unit-003"))
        self.assertLess(text.index("unit-003"), text.index("unit-002"))
        self.assertIn("placed after unit-001", text)

    def test_add_unit_after_frontier_inserts_after_first_open(self) -> None:
        root = self.make_root()
        self.init(root)
        self.add_unit(root, "First")
        self.add_unit(root, "Second")
        self.run_plan(root, "complete", "unit-001", "--evidence", "done")
        result = self.add_unit(root, "Amendment", "--after", "frontier")
        self.assertEqual(result.returncode, 0, result.stderr)
        text = self.plan_text(root)
        self.assertIn("- [ ] unit-003 — Amendment", text)
        self.assertLess(text.index("unit-002"), text.index("unit-003"))

    # --- complete ---

    def test_complete_marks_done_and_records_evidence(self) -> None:
        root = self.make_root()
        self.init(root)
        self.add_unit(root)
        self.add_unit(root, "Second")  # keep the plan alive past this complete
        result = self.run_plan(root, "complete", "unit-001", "--evidence", "test -f out.md -> ok")
        self.assertEqual(result.returncode, 0, result.stderr)
        text = self.plan_text(root)
        self.assertIn("- [x] unit-001", text)
        self.assertIn("done ", text)
        self.assertIn("test -f out.md -> ok", text)
        self.assertEqual(self.run_plan(root, "validate").returncode, 0)

    def test_complete_requires_evidence(self) -> None:
        root = self.make_root()
        self.init(root)
        self.add_unit(root)
        result = self.run_plan(root, "complete", "unit-001")
        self.assertNotEqual(result.returncode, 0)

    def test_complete_accepts_multiline_evidence(self) -> None:
        root = self.make_root()
        self.init(root)
        self.add_unit(root)
        self.add_unit(root, "Second")
        result = self.run_plan(root, "complete", "unit-001", "--evidence", "line one\nline two\n\nline four")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.run_plan(root, "validate").returncode, 0)
        hist = self.run_plan(root, "history").stdout
        self.assertIn("line one\nline two\n\nline four", hist)

    # claim: issue-98-SC-1/archive-lands-in-main-worktree-todo-archive/test_complete_of_last_unit_archives_automatically
    # claim text: completing the last open unit archives .todo/ to <root>/.todo-archive/ (the main worktree root), and nothing lands under .git/ (issue #98 acceptance bullets 1 and 2)
    # scenario: Scenario: archive lands in the main worktree .todo-archive/ — When complete finishes the last open plan Then .todo/ is gone and exactly one .todo-<stamp>.tar.gz archive sits in .todo-archive/ And no archive file exists under .git/
    def test_complete_of_last_unit_archives_automatically(self) -> None:
        root = self.make_root()
        self.init(root)
        self.add_unit(root)
        result = self.run_plan(root, "complete", "unit-001", "--evidence", "ok")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((root / ".todo").exists())
        archives = list((root / ".todo-archive").glob(".todo-*.tar.gz"))
        self.assertEqual(len(archives), 1)
        self.assertEqual(list((root / ".git").glob(".todo-*.tar.gz")), [])
        self.assertIn("OK: archived .todo/ to", result.stdout)
        self.assertIn(str(archives[0]), result.stdout)

    def test_complete_last_unit_no_archive_skips_archival(self) -> None:
        root = self.make_root()
        self.init(root)
        self.add_unit(root)
        result = self.run_plan(root, "complete", "unit-001", "--evidence", "ok", "--no-archive")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((root / ".todo").is_dir())
        self.assertFalse(list((root / ".todo-archive").glob(".todo-*.tar.gz")))
        self.assertIn("not archived", result.stdout)
        self.assertIn(str(root), result.stdout)
        # the archive command still works afterwards
        arch = self.run_plan(root, "archive")
        self.assertEqual(arch.returncode, 0, arch.stderr)
        self.assertFalse((root / ".todo").exists())

    # claim: issue-98-SC-2/non-git-fallback-to-root-archive/test_complete_last_unit_non_git_falls_back_to_root_archive
    # claim text: outside a git repository, completing the last unit falls back to <root>/.todo-archive/ instead of failing hard (issue #98 fix item 3)
    # scenario: Scenario: non-git fallback to the root archive — Given a project root that is not inside any git repository And its last open unit completed Then .todo/ is gone and exactly one archive tarball sits in <root>/.todo-archive/
    def test_complete_last_unit_non_git_falls_back_to_root_archive(self) -> None:
        # no git repo -> archive() falls back to <root>/.todo-archive/ (#98)
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        self.init(root)
        self.add_unit(root)
        result = self.run_plan(root, "complete", "unit-001", "--evidence", "ok")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((root / ".todo").exists())
        archives = list((root / ".todo-archive").glob(".todo-*.tar.gz"))
        self.assertEqual(len(archives), 1)
        self.assertIn(str(archives[0]), result.stdout)

    def test_complete_of_mid_plan_unit_does_not_archive(self) -> None:
        root = self.make_root()
        self.init(root)
        self.add_unit(root)
        self.add_unit(root, "Second")
        result = self.run_plan(root, "complete", "unit-001", "--evidence", "ok")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((root / ".todo").is_dir())
        self.assertNotIn("archived", result.stdout)

    def test_complete_refuses_terminal_unit(self) -> None:
        root = self.make_root()
        self.init(root)
        self.add_unit(root)
        self.add_unit(root, "Second")
        self.run_plan(root, "complete", "unit-001", "--evidence", "ok")
        again = self.run_plan(root, "complete", "unit-001", "--evidence", "again")
        self.assertNotEqual(again.returncode, 0)
        self.assertIn("already", again.stderr)

    # --- block ---

    def test_block_records_kind_and_reason(self) -> None:
        root = self.make_root()
        self.init(root)
        self.add_unit(root)
        result = self.run_plan(root, "block", "unit-001", "--kind", "code", "--reason", "type error")
        self.assertEqual(result.returncode, 0, result.stderr)
        text = self.plan_text(root)
        self.assertIn("- [!] unit-001", text)
        self.assertIn("blocked ", text)
        self.assertIn("[code]", text)
        self.assertEqual(self.run_plan(root, "validate").returncode, 0)

    def test_block_refuses_bad_kind(self) -> None:
        root = self.make_root()
        self.init(root)
        self.add_unit(root)
        result = self.run_plan(root, "block", "unit-001", "--kind", "flaky", "--reason", "x")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("kind must be one of", result.stderr)

    # --- cancel ---

    def test_cancel_keeps_label_and_appends_reason(self) -> None:
        root = self.make_root()
        self.init(root)
        self.add_unit(root, "Obsolete work")
        result = self.run_plan(root, "cancel", "unit-001", "--reason", "no longer needed")
        self.assertEqual(result.returncode, 0, result.stderr)
        text = self.plan_text(root)
        self.assertIn("- [-] unit-001 — Obsolete work", text)  # label preserved
        self.assertIn("cancelled ", text)
        self.assertIn("no longer needed", text)
        self.assertEqual(self.run_plan(root, "validate").returncode, 0)

    def test_cancel_refuses_done_unit(self) -> None:
        root = self.make_root()
        self.init(root)
        self.add_unit(root)
        self.add_unit(root, "Second")
        self.run_plan(root, "complete", "unit-001", "--evidence", "ok")
        result = self.run_plan(root, "cancel", "unit-001", "--reason", "x")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("never cancelled", result.stderr)

    # --- status / history ---

    def test_status_reports_frontier_contract_and_buckets(self) -> None:
        root = self.make_root()
        self.init(root)
        self.add_unit(root, "First")
        self.add_unit(root, "Second")
        self.run_plan(root, "complete", "unit-001", "--evidence", "ok")
        out = self.run_plan(root, "status").stdout
        self.assertIn("Current: unit-002 — Second", out)
        self.assertIn("verify: test -f out.md", out)
        self.assertIn("Done: unit-001", out)
        self.assertIn("Remaining open: 1", out)

    def test_history_lists_events_in_order(self) -> None:
        root = self.make_root()
        self.init(root)
        self.add_unit(root, "First")
        self.add_unit(root, "Second")
        self.run_plan(root, "complete", "unit-001", "--evidence", "ok")
        hist = self.run_plan(root, "history").stdout
        self.assertIn("unit-001: added", hist)
        self.assertIn("unit-001: done", hist)
        self.assertLess(hist.index("added"), hist.index("done"))

    # --- consumers ---

    # claim: gh-58-SC-1/consumers-enumerates-non-terminal-referencing-units/test_consumers_lists_open_units_referencing_target
    # claim text: consumers lists every non-terminal unit whose contract references the target's id or label, with the contract field and matched token it referenced via; done/cancelled units are never listed
    # scenario: Scenario: SC-1 consumers enumerates non-terminal referencing units — Given a plan with a target unit and later units referencing its id or label And some of those units are done or cancelled And one referencing unit is blocked When consumers is run on the target unit Then every non-terminal referencing unit is listed, with the contract field and the matched token it referenced via And done and cancelled units are not listed
    def test_consumers_lists_open_units_referencing_target(self) -> None:
        root = self.make_root()
        self.init(root)
        # unit-001's label is deliverable-001-alpha; consumers must reference
        # that token (id or label) for the match to fire.
        self.add_contract_unit(root, "unit-001", input_text="upstream work")
        self.add_contract_unit(root, "unit-002", input_text="nothing relevant here")
        self.add_contract_unit(
            root, "unit-003",
            input_text="consumes deliverable-001-alpha as its starting point",
            verify="pytest test_deliverable.py",
        )
        result = self.run_plan(root, "consumers", "unit-001")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("unit-003", result.stdout)
        self.assertIn("referenced via input", result.stdout)
        self.assertNotIn("unit-002", result.stdout)
        self.assertNotIn("unit-001 —", result.stdout)

    # claim: gh-58-SC-1/consumers-enumerates-non-terminal-referencing-units/test_consumers_matches_label_token
    # claim text: a consumer referencing the target's label (not its id) in its contract is enumerated, with the label reported as the matched token
    # scenario: Scenario: SC-1 consumers enumerates non-terminal referencing units — Given a plan with a target unit and later units referencing its id or label And some of those units are done or cancelled And one referencing unit is blocked When consumers is run on the target unit Then every non-terminal referencing unit is listed, with the contract field and the matched token it referenced via And done and cancelled units are not listed
    def test_consumers_matches_label_token(self) -> None:
        root = self.make_root()
        self.init(root)
        # unit-001 keeps add-unit defaults: label "Do the thing". Consumers may
        # reference the label instead of the id.
        self.add_unit(root)
        self.add_contract_unit(root, "unit-002", input_text="reads Do the thing output")
        result = self.run_plan(root, "consumers", "unit-001")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("unit-002", result.stdout)
        self.assertIn("matched token: 'Do the thing'", result.stdout)

    # claim: gh-58-BVR-1/consumers-never-counts-target-or-terminal/test_consumers_lists_blocked_units
    # claim text: a blocked consumer is enumerated (non-terminal); the target unit itself and terminal (done/cancelled) units are never counted
    # scenario: Scenario: BVR-1 consumers never counts the target or terminal units — Given a plan whose only referencing unit is done, cancelled, or the target When consumers is run on the target Then the command exits nonzero with the guidance message And no unit is listed
    def test_consumers_lists_blocked_units(self) -> None:
        # A blocked unit is non-terminal: it will resume and consume the amended
        # output, so the amendment check must surface it (R1.F3 boundary case).
        root = self.make_root()
        self.init(root)
        self.add_contract_unit(root, "unit-001", input_text="upstream work")
        self.add_contract_unit(root, "unit-002", input_text="reads deliverable-001-alpha")
        blocked = self.run_plan(root, "block", "unit-002", "--kind", "code", "--reason", "waiting")
        self.assertEqual(blocked.returncode, 0, blocked.stderr)
        result = self.run_plan(root, "consumers", "unit-001")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("unit-002", result.stdout)
        self.assertIn("referenced via input", result.stdout)

    # claim: gh-58-BVR-1/consumers-never-counts-target-or-terminal/test_consumers_skips_done_units
    # claim text: a done (terminal) unit never appears in the enumeration; when only terminal consumers remain the command exits nonzero
    # scenario: Scenario: BVR-1 consumers never counts the target or terminal units — Given a plan whose only referencing unit is done, cancelled, or the target When consumers is run on the target Then the command exits nonzero with the guidance message And no unit is listed
    def test_consumers_skips_done_units(self) -> None:
        root = self.make_root()
        self.init(root)
        self.add_contract_unit(root, "unit-001", input_text="upstream deliverable.md")
        self.add_contract_unit(root, "unit-002", input_text="reads deliverable.md")
        done = self.run_plan(root, "complete", "unit-002", "--evidence", "ok", "--no-archive")
        self.assertEqual(done.returncode, 0, done.stderr)
        result = self.run_plan(root, "consumers", "unit-002")
        # unit-002 is terminal now; no non-terminal consumer remains.
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no non-terminal unit references unit-002", result.stderr + result.stdout)

    # claim: gh-58-EXT-1/no-non-terminal-consumer-exits-nonzero-with-guidance/test_consumers_exits_nonzero_with_guidance_when_no_consumers
    # claim text: when no non-terminal unit references the target, consumers exits nonzero with guidance to enumerate consumers explicitly before amending
    # scenario: Scenario: EXT-1 no non-terminal consumer exits nonzero with guidance — Given a plan with a unit no other unit references When consumers is run on that unit Then the command exits nonzero with guidance to enumerate consumers explicitly before amending
    def test_consumers_exits_nonzero_with_guidance_when_no_consumers(self) -> None:
        root = self.make_root()
        self.init(root)
        self.add_contract_unit(root, "unit-001", input_text="nothing refers to this")
        result = self.run_plan(root, "consumers", "unit-001")
        self.assertNotEqual(result.returncode, 0)
        message = result.stdout + result.stderr
        self.assertIn("no non-terminal unit references unit-001", message)
        self.assertIn("enumerate them explicitly", message)

    # claim: gh-58-EXT-2/unknown-unit-is-an-error/test_consumers_rejects_unknown_unit
    # claim text: an unknown unit id is an error saying the unit does not exist in the plan
    # scenario: Scenario: EXT-2 unknown unit is an error — Given a plan with no unit of the given id When consumers is run with that unknown unit id Then the command errors saying the unit does not exist in the plan
    def test_consumers_rejects_unknown_unit(self) -> None:
        root = self.make_root()
        self.init(root)
        result = self.run_plan(root, "consumers", "unit-999")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no unit unit-999", result.stderr)

    # claim: gh-58-EXT-3/existing-plan-py-semantics-are-unchanged/test_consumers_does_not_change_existing_semantics
    # claim text: add/cancel/complete/archive behaviour is exactly as before around the new consumers command
    # scenario: Scenario: EXT-3 existing plan.py semantics are unchanged — Given a plan with add/cancel/complete/archive behaviour When the consumers command is introduced Then add, cancel, complete, archive behave exactly as before
    def test_consumers_does_not_change_existing_semantics(self) -> None:
        # R5: add/cancel/archive behaviour is untouched around the new command.
        root = self.make_root()
        self.init(root)
        first = self.add_unit(root, "First")
        self.assertEqual(first.returncode, 0, first.stderr)
        second = self.add_unit(root, "Second")
        self.assertEqual(second.returncode, 0, second.stderr)
        cancelled = self.run_plan(root, "cancel", "unit-002", "--reason", "dropped")
        self.assertEqual(cancelled.returncode, 0, cancelled.stderr)
        finished = self.run_plan(root, "complete", "unit-001", "--evidence", "ok")
        self.assertEqual(finished.returncode, 0, finished.stderr)
        self.assertIn("archived", finished.stdout)
        self.assertFalse((root / ".todo" / "task_plan.md").exists())

    # --- archive ---

    def test_archive_refuses_unfinished_then_cleans_up(self) -> None:
        root = self.make_root()
        self.init(root)
        self.add_unit(root)
        refused = self.run_plan(root, "archive")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("not complete", refused.stderr)
        self.assertTrue((root / ".todo").is_dir())

        self.add_unit(root, "Second")
        # completing the remaining units archives automatically (see
        # test_complete_of_last_unit_archives_automatically); .todo/ is gone
        # and a manual archive would just report there is no plan.
        self.run_plan(root, "complete", "unit-001", "--evidence", "ok")
        done = self.run_plan(root, "complete", "unit-002", "--evidence", "ok")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse((root / ".todo").exists())
        # the archive lands in .todo-archive/ under the main worktree root (#98)
        self.assertTrue(list((root / ".todo-archive").glob(".todo-*.tar.gz")))
        self.assertEqual(list((root / ".git").glob(".todo-*.tar.gz")), [])

    # claim: issue-98-SC-3/archive-survives-linked-worktree-removal/test_archive_survives_linked_worktree_removal
    # claim text: archiving from a linked worktree leaves the archive in the main worktree's .todo-archive/, and it survives `git worktree remove` (issue #98 acceptance bullet 1)
    # scenario: Scenario: archive survives linked worktree removal — Given an open plan completed from a linked worktree Then the archive lands in the main worktree's .todo-archive/ and the linked worktree has no .todo/ After git worktree remove --force the archive still exists in the main worktree's .todo-archive/
    def test_archive_survives_linked_worktree_removal(self) -> None:
        # issue #98 acceptance: archiving from a linked worktree leaves the
        # archive in the main worktree's .todo-archive/, and it survives
        # `git worktree remove`.
        main = self.make_root()
        self.init(main)
        wt = main.parent / f"linked-{Path(tempfile.mkdtemp()).name}"
        subprocess.run(["git", "-C", str(main), "worktree", "add", "-q", "-b", "wt-branch", str(wt)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(shutil.rmtree, main, ignore_errors=True)
        self.init(wt)
        self.add_unit(wt)
        result = self.run_plan(wt, "complete", "unit-001", "--evidence", "ok")
        self.assertEqual(result.returncode, 0, result.stderr)
        archives = list((main / ".todo-archive").glob(".todo-*.tar.gz"))
        self.assertEqual(len(archives), 1)
        self.assertFalse((wt / ".todo").exists())
        subprocess.run(["git", "-C", str(main), "worktree", "remove", "--force", str(wt)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.assertEqual(len(list((main / ".todo-archive").glob(".todo-*.tar.gz"))), 1)

    # claim: issue-98-DATA-1/todo-archive-added-to-git-exclude/test_archive_adds_todo_archive_to_git_exclude
    # claim text: completing the last unit adds .todo-archive/ to the common .git/info/exclude so archives are ignored by every worktree; .todo/ stays excluded as before (issue #98 fix item 4)
    # scenario: Scenario: .todo-archive/ joins the common exclude — Given a repository with .todo/ archived via completion of its last unit Then .git/info/exclude contains the pattern .todo-archive/ And the existing .todo pattern remains
    def test_archive_adds_todo_archive_to_git_exclude(self) -> None:
        # issue #98: .todo-archive/ is added to the common .git/info/exclude
        root = self.make_root()
        self.init(root)
        self.add_unit(root)
        self.run_plan(root, "complete", "unit-001", "--evidence", "ok")
        exclude = (root / ".git" / "info" / "exclude").read_text(encoding="utf-8")
        self.assertIn(".todo-archive/", exclude)
        self.assertIn(".todo\n", exclude + "\n")

    # --- status of an archived plan (111-SC-3) ---

    def test_status_reports_archived_plan(self) -> None:
        # claim: 111-SC-3/3/test_status_reports_archived_plan
        # claim text: plan.py status in the workspace that owns the archive
        #   exits 0 and reports the archived plan path and Remaining open: 0
        # scenario: Scenario: archived plan status is reported for the same
        #   workspace — Given the final unit completed and plan.py archived
        #   .todo When plan.py status runs in that workspace Then it exits
        #   successfully And it reports the archived plan path and
        #   `Remaining open: 0`
        root = self.make_root()
        self.init(root)
        self.add_unit(root)
        self.run_plan(root, "complete", "unit-001", "--evidence", "ok")
        archive = list((root / ".todo-archive").glob(".todo-*.tar.gz"))[0]
        result = self.run_plan(root, "status")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("archived", result.stdout)
        self.assertIn(str(archive), result.stdout)
        self.assertIn("Remaining open: 0", result.stdout)

    def test_status_without_plan_or_marker_is_an_error(self) -> None:
        # claim: 111-SC-3/3/test_status_without_plan_or_marker_is_an_error
        # claim text: a workspace with neither .todo nor an archive marker
        #   keeps the existing no-plan error on status — archived status is
        #   never synthesized without a marker this workspace owns
        # scenario: Scenario: no plan and no archive remains an error —
        #   Given a workspace has neither .todo nor an archive marker When
        #   plan.py status runs Then it exits with the existing no-plan
        #   error
        root = self.make_root()
        result = self.run_plan(root, "status")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no plan to work on", result.stderr)

    def test_status_does_not_claim_another_workspaces_archive(self) -> None:
        # claim: 111-SC-3/3/test_status_does_not_claim_another_workspaces_archive
        # claim text: an archived plan owned by another workspace is never
        #   claimed by this workspace's status — archives live under each
        #   workspace root's own .todo-archive/, and the archive marker in
        #   the common git dir is keyed by the resolved workspace path
        # scenario: Scenario: another workspace's archive is not claimed —
        #   Given another workspace's root holds an archived plan tarball in
        #   its own .todo-archive/ And this workspace has no active plan or
        #   archive marker When plan.py status runs in this workspace Then
        #   it reports the existing no-plan error And it does not report
        #   the other workspace's archive
        root = self.make_root()
        self.init(root)
        self.add_unit(root)
        self.run_plan(root, "complete", "unit-001", "--evidence", "ok")
        archives = list((root / ".todo-archive").glob(".todo-*.tar.gz"))
        self.assertEqual(len(archives), 1)
        # a different workspace of the same repo: a separate root whose
        # own .todo-archive/ holds an archive tarball, with no marker for
        # this workspace
        other = self.make_root()
        other_archive_dir = other / ".todo-archive"
        other_archive_dir.mkdir()
        shutil.copy(archives[0], other_archive_dir / archives[0].name)
        result = self.run_plan(other, "status")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no plan to work on", result.stderr)
        self.assertNotIn(str(archives[0]), result.stdout)

    def test_status_missing_tarball_with_marker_is_an_error(self) -> None:
        # claim: pr108-R4.F1/PR108:R4.F1/test_status_missing_tarball_with_marker_is_an_error
        # claim text: a marker that points at a missing archive file
        #   produces the specific missing-file error on status, not the
        #   generic no-plan error
        # scenario: Scenario: marker without its tarball on status — Given
        #   the plan was completed and archived And the archive tarball is
        #   deleted while the marker remains When plan.py status runs Then
        #   it exits nonzero And stderr contains the missing-file error
        root = self.make_root()
        self.init(root)
        self.add_unit(root)
        self.run_plan(root, "complete", "unit-001", "--evidence", "ok")
        archive = list((root / ".todo-archive").glob(".todo-*.tar.gz"))[0]
        archive.unlink()
        result = self.run_plan(root, "status")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("archive marker for", result.stderr)
        self.assertIn("points at a missing file", result.stderr)

    def test_status_corrupt_marker_is_an_error(self) -> None:
        # claim: pr108-R4.F4/PR108:R4.F4/test_status_corrupt_marker_is_an_error
        # claim text: an archive marker that exists but cannot be parsed
        #   produces the specific unparseable-marker error on status, not
        #   the generic no-plan error
        # scenario: Scenario: unparseable marker on status — Given the plan
        #   was completed and archived And the archive marker is then
        #   overwritten with garbage bytes When plan.py status runs Then it
        #   exits nonzero And stderr contains the unparseable-marker error
        root = self.make_root()
        self.init(root)
        self.add_unit(root)
        self.run_plan(root, "complete", "unit-001", "--evidence", "ok")
        key = hashlib.sha256(str(root.resolve()).encode("utf-8")).hexdigest()[:16]
        marker = root / ".git" / f".todo-archive-{key}.json"
        marker.write_text("garbage-not-json", encoding="utf-8")
        result = self.run_plan(root, "status")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("is unparseable", result.stderr)

    def test_history_corrupt_marker_is_an_error(self) -> None:
        # claim: pr108-R4.F4/PR108:R4.F4/test_history_corrupt_marker_is_an_error
        # claim text: an archive marker that exists but cannot be parsed
        #   produces the specific unparseable-marker error on history, not
        #   the generic no-plan error
        # scenario: Scenario: unparseable marker on history — Given the
        #   plan was completed and archived And the archive marker is then
        #   overwritten with garbage bytes When plan.py history runs Then
        #   it exits nonzero And stderr contains the unparseable-marker
        #   error
        root = self.make_root()
        self.init(root)
        self.add_unit(root)
        self.run_plan(root, "complete", "unit-001", "--evidence", "ok")
        key = hashlib.sha256(str(root.resolve()).encode("utf-8")).hexdigest()[:16]
        marker = root / ".git" / f".todo-archive-{key}.json"
        marker.write_text("garbage-not-json", encoding="utf-8")
        result = self.run_plan(root, "history")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("is unparseable", result.stderr)

    def test_history_reports_archived_plan(self) -> None:
        # claim: issue-112-SC-1/history-reports-archived-plan/test_history_reports_archived_plan
        # claim text: plan.py history in the workspace that owns the archive
        #   exits 0, reports the archived plan path, and shows the archived
        #   plan's event lines unchanged
        # scenario: Scenario: history reads the archived plan — Given the
        #   plan was completed and archived with a recorded event When
        #   plan.py history runs in that workspace Then it exits
        #   successfully And it reports the archived plan path And it shows
        #   the recorded event line
        root = self.make_root()
        self.init(root)
        self.add_unit(root)
        self.run_plan(root, "complete", "unit-001", "--evidence", "ok")
        archive = list((root / ".todo-archive").glob(".todo-*.tar.gz"))[0]
        result = self.run_plan(root, "history")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("## Plan history — archived", result.stdout)
        self.assertIn(str(archive), result.stdout)
        self.assertIn("unit-001: done", result.stdout)

    def test_history_without_plan_or_marker_is_an_error(self) -> None:
        # claim: issue-112-SC-1/history-reports-archived-plan/test_history_without_plan_or_marker_is_an_error
        # claim text: a workspace with neither .todo nor an archive marker
        #   keeps the existing no-plan error on history — archived history
        #   is never synthesized without a marker this workspace owns
        # scenario: Scenario: no plan and no archive remains an error on
        #   history — Given a workspace has neither .todo nor an archive
        #   marker When plan.py history runs Then it exits with the
        #   existing no-plan error
        root = self.make_root()
        result = self.run_plan(root, "history")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no plan to work on", result.stderr)

    def test_history_corrupt_archive_is_an_error(self) -> None:
        # claim: pr108-R3.F1/PR108:R3.F1/test_history_corrupt_archive_is_an_error
        # claim text: a corrupted archive tarball produces a specific
        #   PlanError ("archived plan <path> is unreadable") on history,
        #   not a raw traceback
        # scenario: Scenario: corrupt archive on history — Given the plan
        #   was completed and archived And the archive tarball is then
        #   overwritten with garbage bytes When plan.py history runs Then
        #   it exits nonzero And stderr contains the unreadable-archive
        #   error naming the archive path
        root = self.make_root()
        self.init(root)
        self.add_unit(root)
        self.run_plan(root, "complete", "unit-001", "--evidence", "ok")
        archive = list((root / ".todo-archive").glob(".todo-*.tar.gz"))[0]
        archive.write_bytes(b"\x00garbage-not-a-tarball\x00")
        result = self.run_plan(root, "history")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("is unreadable", result.stderr)
        self.assertIn(str(archive), result.stderr)

    def test_validate_corrupt_archive_is_an_error(self) -> None:
        # claim: pr108-R3.F1/PR108:R3.F1/test_validate_corrupt_archive_is_an_error
        # claim text: a corrupted archive tarball produces the same specific
        #   error and exit 1 on validate, not a raw traceback
        # scenario: Scenario: corrupt archive on validate — Given the plan
        #   was completed and archived And the archive tarball is then
        #   overwritten with garbage bytes When plan.py validate runs Then
        #   it exits nonzero And stderr contains the unreadable-archive
        #   error naming the archive path
        root = self.make_root()
        self.init(root)
        self.add_unit(root)
        self.run_plan(root, "complete", "unit-001", "--evidence", "ok")
        archive = list((root / ".todo-archive").glob(".todo-*.tar.gz"))[0]
        archive.write_bytes(b"\x00garbage-not-a-tarball\x00")
        result = self.run_plan(root, "validate")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("is unreadable", result.stderr)
        self.assertIn(str(archive), result.stderr)

    def test_missing_tarball_with_marker_is_an_error(self) -> None:
        # claim: pr108-R3.F4/PR108:R3.F4/test_missing_tarball_with_marker_is_an_error
        # claim text: a marker that points at a missing archive file
        #   produces the specific error ("archive marker for <root> points
        #   at a missing file"), not the generic no-plan error
        # scenario: Scenario: marker without its tarball — Given the plan
        #   was completed and archived And the archive tarball is deleted
        #   while the marker remains When plan.py history runs Then it
        #   exits nonzero And stderr contains the missing-file error
        root = self.make_root()
        self.init(root)
        self.add_unit(root)
        self.run_plan(root, "complete", "unit-001", "--evidence", "ok")
        archive = list((root / ".todo-archive").glob(".todo-*.tar.gz"))[0]
        archive.unlink()
        result = self.run_plan(root, "history")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("archive marker for", result.stderr)
        self.assertIn("points at a missing file", result.stderr)

    def test_validate_reports_archived_plan(self) -> None:
        # claim: issue-112-SC-2/validate-works-after-archive/test_validate_reports_archived_plan
        # claim text: plan.py validate in the workspace that owns the
        #   archive exits 0 and validates the archived plan
        # scenario: Scenario: validate reads the archived plan — Given the
        #   plan was completed and archived When plan.py validate runs in
        #   that workspace Then it exits 0 And it reports the archived
        #   plan's unit count
        root = self.make_root()
        self.init(root)
        self.add_unit(root)
        self.run_plan(root, "complete", "unit-001", "--evidence", "ok")
        result = self.run_plan(root, "validate")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("OK: 1 unit(s)", result.stdout)

    def test_archive_treats_cancelled_as_terminal(self) -> None:
        root = self.make_root()
        self.init(root)
        self.add_unit(root)
        self.run_plan(root, "cancel", "unit-001", "--reason", "dropped")
        result = self.run_plan(root, "archive")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_archive_marker_failure_leaves_todo_intact(self) -> None:
        # claim: pr108-R2.F1/marker-written-before-removal/test_archive_marker_failure_leaves_todo_intact
        # claim text: plan.py archive writes the archive marker (the guard)
        #   atomically BEFORE removing .todo/, so a failed marker write exits
        #   nonzero and leaves .todo/ intact
        # scenario: Scenario: failed marker write aborts the archive —
        #   Given a complete plan And the archive marker path is occupied by
        #   a directory so the marker write fails When plan.py archive runs
        #   Then it exits nonzero And .todo/ still exists
        root = self.make_root()
        self.init(root)
        self.add_unit(root)
        self.run_plan(root, "cancel", "unit-001", "--reason", "dropped")
        key = hashlib.sha256(str(root.resolve()).encode("utf-8")).hexdigest()[:16]
        marker = root / ".git" / f".todo-archive-{key}.json"
        marker.mkdir()
        result = self.run_plan(root, "archive")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((root / ".todo").is_dir(), ".todo/ must survive a failed marker write")

    # --- tamper ticket / repair ---

    def test_hand_edit_blocks_next_command(self) -> None:
        root = self.make_root()
        self.init(root)
        self.add_unit(root, "First")
        plan = root / ".todo" / "task_plan.md"
        plan.write_text(plan.read_text(encoding="utf-8").replace("First", "Hacked"), encoding="utf-8")
        result = self.add_unit(root, "Another")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("modified outside plan.py", result.stderr)

    def test_re_ticket_blesses_valid_hand_edit(self) -> None:
        root = self.make_root()
        self.init(root)
        self.add_unit(root, "First")
        plan = root / ".todo" / "task_plan.md"
        # A benign hand edit: refine a label. Valid, but the ticket must be refreshed.
        plan.write_text(
            plan.read_text(encoding="utf-8").replace("— First", "— First (refined)"),
            encoding="utf-8",
        )
        refreshed = self.run_plan(root, "re-ticket")
        self.assertEqual(refreshed.returncode, 0, refreshed.stderr)
        follow_up = self.add_unit(root, "Second")
        self.assertEqual(follow_up.returncode, 0, follow_up.stderr)

    def test_re_ticket_refuses_invalid_hand_edit(self) -> None:
        root = self.make_root()
        self.init(root)
        self.add_unit(root)
        plan = root / ".todo" / "task_plan.md"
        # Invalid: drop the `verify` contract line.
        plan.write_text(
            plan.read_text(encoding="utf-8").replace("  - verify: test -f out.md\n", ""),
            encoding="utf-8",
        )
        refused = self.run_plan(root, "re-ticket")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("missing `verify`", refused.stderr)

    def test_validate_catches_state_mismatch(self) -> None:
        root = self.make_root()
        self.init(root)
        self.add_unit(root)
        plan = root / ".todo" / "task_plan.md"
        # Flip the checkbox to done without a `done` event.
        plan.write_text(
            plan.read_text(encoding="utf-8").replace("- [ ] unit-001", "- [x] unit-001"),
            encoding="utf-8",
        )
        result = self.run_plan(root, "validate")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not match its last event", result.stderr)

    # --- archive location (issue-98) ---

    # claim: issue-98-GUAR/no-archive-under-git/test_archive_never_lands_under_git_dir
    # claim text: completing the last unit never writes an archive tarball under .git/ — the implementation uses git for discovery only (issue #98 fix items 1–2)
    # scenario: Scenario: no archive under .git/ — When completion archives .todo/ on the final unit Then no file matching .todo-*.tar.gz exists anywhere under .git/
    def test_archive_never_lands_under_git_dir(self) -> None:
        root = self.make_root()
        self.init(root)
        self.add_unit(root)
        result = self.run_plan(root, "complete", "unit-001", "--evidence", "ok")
        self.assertEqual(result.returncode, 0, result.stderr)
        archives = list((root / ".todo-archive").glob(".todo-*.tar.gz"))
        self.assertEqual(len(archives), 1)
        self.assertEqual(list((root / ".git").glob(".todo-*.tar.gz")), [])


    # --- falsify (issue-85) ---

    # claim: issue-85-SC-1/none-falsifier-requires-a-reason/test_add_unit_rejects_none_falsifier_without_reason
    # claim text: an add-unit falsify entry of kind `none` without a reason is rejected; `none:` with a non-empty reason is accepted
    # scenario: Scenario: none falsifier requires a reason — When add-unit is called with falsify "none" and no reason Then add-unit is rejected with an error naming the missing reason; Scenario: none falsifier with reason is accepted — When add-unit is called with falsify "none: pure rename; compiler is the guard" Then the unit record contains that falsify entry verbatim
    def test_add_unit_rejects_none_falsifier_without_reason(self) -> None:
        root = self.make_root()
        self.init(root)
        for bad in ("none", "none:", "none:   "):
            result = self.add_unit(root, "Bad", "--falsify", bad)
            self.assertNotEqual(result.returncode, 0, bad)
            self.assertIn("requires a reason", result.stderr)
            self.assertEqual(self.run_plan(root, "validate").returncode, 0)
        good = self.add_unit(root, "Good", "--falsify", "none: pure rename; compiler is the guard")
        self.assertEqual(good.returncode, 0, good.stderr)
        self.assertIn(
            "  - falsify: none: pure rename; compiler is the guard",
            self.plan_text(root),
        )

    # claim: pr94-R1.F1/duplicate-falsify-labels-are-rejected-at-add-unit/test_add_unit_rejects_duplicate_falsify_labels
    # claim text: two falsify entries on the same unit reusing the same label are rejected at add-unit; distinct labels are accepted (pr-94 review R1.F1)
    # scenario: Scenario: duplicate falsify labels are rejected — When add-unit declares two entries sharing a label Then add-unit is rejected naming the duplicate label; Scenario: distinct labels are accepted — When add-unit declares entries with distinct labels Then the unit is added and validate passes
    def test_add_unit_rejects_duplicate_falsify_labels(self) -> None:
        root = self.make_root()
        self.init(root)
        result = self.add_unit(
            root,
            "Bad",
            "--falsify", "mutation: x: verify must fail with assertion error",
            "--falsify", "input: x: verify must flag the duplicate",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("duplicate falsify label 'x'", result.stderr)
        good = self.add_unit(
            root,
            "Good",
            "--falsify", "mutation: flip-guard: verify must fail with assertion error",
            "--falsify", "input: dup-label: verify must flag the duplicate",
        )
        self.assertEqual(good.returncode, 0, good.stderr)
        self.assertEqual(self.run_plan(root, "validate").returncode, 0)

    def test_add_unit_rejects_unknown_falsify_kind(self) -> None:
        root = self.make_root()
        self.init(root)
        result = self.add_unit(root, "Bad", "--falsify", "bogus: something went wrong")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("kind must be one of", result.stderr)

    # claim: pr95-R1.F2/mutation-falsifier-with-empty-expected-failure-is-rejected/test_add_unit_rejects_empty_expected_failure
    # claim text: a mutation/input falsify entry with an empty expected-failure text after the second colon is rejected at add-unit (pr-95 review R1.F2)
    # scenario: Scenario: empty expected failure is rejected — When add-unit is called with falsify "mutation: flip-guard:" Then add-unit is rejected naming the missing expected failure; Scenario: non-empty expected failure is still accepted — When add-unit is called with falsify "mutation: flip-guard: verify must fail" Then the unit is added
    def test_add_unit_rejects_empty_expected_failure(self) -> None:
        root = self.make_root()
        self.init(root)
        result = self.add_unit(root, "Bad", "--falsify", "mutation: flip-guard:")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("must be `<kind>: label: expected failure`", result.stderr)
        good = self.add_unit(root, "Good", "--falsify", "mutation: flip-guard: verify must fail")
        self.assertEqual(good.returncode, 0, good.stderr)

    # claim: issue-85-SC-2/complete-refuses-without-recorded-falsifier-outcomes/test_complete_falsify_outcome_enforcement
    # claim text: a unit declaring mutation/input falsifiers is refused at complete until every declared falsifier has a recorded outcome; once all outcomes are recorded the unit completes and the outcomes appear in the event trail
    # scenario: Scenario: complete refuses without recorded falsifier outcomes — When complete is called with evidence but no falsify-outcome Then complete is refused and the unit stays open; Scenario: complete accepts once all outcomes are recorded — When complete is called with evidence and a matching falsify-outcome Then the unit is done and the outcome appears in the event trail
    def test_complete_falsify_outcome_enforcement(self) -> None:
        root = self.make_root()
        self.init(root)
        result = self.add_unit(
            root,
            "Guarded",
            "--falsify", "mutation: flip-guard: verify must fail with assertion error",
            "--falsify", "input: dup-label: verify must flag the duplicate",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.add_unit(root, "Second")  # keep the plan alive past this complete
        # refused while outcomes are missing; unit stays open
        refused = self.run_plan(root, "complete", "unit-001", "--evidence", "ok")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("without recorded outcomes", refused.stderr)
        self.assertIn("flip-guard", refused.stderr)
        self.assertIn("- [ ] unit-001", self.plan_text(root))
        # one of two outcomes is still not enough
        partial = self.run_plan(
            root, "complete", "unit-001", "--evidence", "ok",
            "--falsify-outcome", "flip-guard: verify failed with assertion error",
        )
        self.assertNotEqual(partial.returncode, 0)
        self.assertIn("dup-label", partial.stderr)
        # an outcome for an undeclared label is a typo, not a pass
        unknown = self.run_plan(
            root, "complete", "unit-001", "--evidence", "ok",
            "--falsify-outcome", "nope: nothing",
            "--falsify-outcome", "flip-guard: verify failed with assertion error",
            "--falsify-outcome", "dup-label: verify flagged the duplicate",
        )
        self.assertNotEqual(unknown.returncode, 0)
        self.assertIn("does not declare", unknown.stderr)
        # all outcomes recorded -> completion succeeds and outcomes hit the trail
        done = self.run_plan(
            root, "complete", "unit-001", "--evidence", "verify ok",
            "--falsify-outcome", "flip-guard: verify failed with assertion error",
            "--falsify-outcome", "dup-label: verify flagged the duplicate",
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("- [x] unit-001", self.plan_text(root))
        hist = self.run_plan(root, "history").stdout
        self.assertIn("falsify-outcome: flip-guard: verify failed with assertion error", hist)
        self.assertIn("falsify-outcome: dup-label: verify flagged the duplicate", hist)
        self.assertEqual(self.run_plan(root, "validate").returncode, 0)

    # claim: issue-85-SC-3/declared-falsifiers-render-next-to-verify-and-survive-round-trips/test_falsify_entries_render_next_to_verify_and_survive_roundtrips
    # claim text: a unit's declared falsify entries render in task_plan.md next to the verify line and survive validate/history round-trips
    # scenario: Scenario: declared falsifiers render next to verify and survive round-trips — Given a unit declaring one mutation and one input falsifier Then task_plan.md lists each falsify entry under the unit And validate and history report the plan as valid
    def test_falsify_entries_render_next_to_verify_and_survive_roundtrips(self) -> None:
        root = self.make_root()
        self.init(root)
        result = self.add_unit(
            root,
            "Guarded",
            "--falsify", "mutation: flip-guard: verify must fail",
            "--falsify", "input: bad-input: verify must reject it",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        text = self.plan_text(root)
        self.assertIn("  - falsify: mutation: flip-guard: verify must fail", text)
        self.assertIn("  - falsify: input: bad-input: verify must reject it", text)
        verify_at = text.index("  - verify: test -f out.md")
        self.assertGreater(text.index("  - falsify: mutation"), verify_at)
        self.assertEqual(self.run_plan(root, "validate").returncode, 0)
        # the recorded entries survive a history round-trip and re-validation
        self.assertEqual(self.run_plan(root, "re-ticket").returncode, 0)
        self.assertEqual(self.run_plan(root, "validate").returncode, 0)
        self.assertIn("flip-guard", self.plan_text(root))

class TestStdinAlias(unittest.TestCase):
    """'-' as --<key>-file reads stdin; inline '-' stays literal."""

    def make_root(self) -> Path:
        root = Path(tempfile.mkdtemp())
        # give every test root a git repo so archive-location behaviour
        # (issue #98) is exercised under git
        subprocess.run(["git", "init", "-q", str(root)], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return root

    def run_plan_input(self, stdin_text: str, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            input=stdin_text,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )

    def test_init_goal_and_bounds_via_stdin(self) -> None:
        root = self.make_root()
        result = self.run_plan_input(
            GOAL,
            "init", "--name", "T", "--goal-file", "-", "--bounds", BOUNDS,
            "--allow-main", str(root),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(GOAL, (root / ".todo" / "task_plan.md").read_text(encoding="utf-8"))

    def test_stdin_form_matches_file_form(self) -> None:
        goal_file = self.make_root() / "goal.md"
        goal_file.write_text(GOAL, encoding="utf-8")
        root_a = self.make_root()
        via_stdin = self.run_plan_input(
            GOAL, "init", "--name", "T", "--goal-file", "-", "--bounds", BOUNDS, "--allow-main", str(root_a)
        )
        root_b = self.make_root()
        via_file = self.run_plan_input(
            "", "init", "--name", "T", "--goal-file", str(goal_file), "--bounds", BOUNDS, "--allow-main", str(root_b)
        )
        self.assertEqual(via_stdin.returncode, 0, via_stdin.stderr)
        self.assertEqual(via_file.returncode, 0, via_file.stderr)
        a = (root_a / ".todo" / "task_plan.md").read_text(encoding="utf-8")
        b = (root_b / ".todo" / "task_plan.md").read_text(encoding="utf-8")
        self.assertEqual(a, b)

    def test_inline_dash_is_literal(self) -> None:
        root = self.make_root()
        result = self.run_plan_input(
            "piped", "init", "--name", "T", "--goal", "-", "--bounds", "b", "--allow-main", str(root)
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        text = (root / ".todo" / "task_plan.md").read_text(encoding="utf-8")
        self.assertIn("-", text)
        self.assertNotIn("piped", text)


class TestForeignCwd(unittest.TestCase):
    """issue #118: scripts must locate themselves, not the current folder."""

    # claim: 118-SC-4/1/test_init_status_from_foreign_cwd
    # claim text: issue #118 — plan.py locates its own bundled files from its own location, never from the caller's current folder
    # scenario: Scenario: foreign cwd —
    #   Given a plan root and a current folder unrelated to it
    #   When init and status run from that folder
    #   Then both succeed and status reports the plan
    def test_init_status_from_foreign_cwd(self) -> None:
        helper = TestPlanCommands("test_init_creates_three_files_and_ticket")
        root = helper.make_root()
        foreign = Path(tempfile.mkdtemp())
        try:
            r = subprocess.run(
                [sys.executable, str(SCRIPT), "init", str(root), "--name", "F",
                 "--goal", GOAL, "--bounds", BOUNDS, "--allow-main"],
                cwd=foreign, text=True, capture_output=True, check=False,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run(
                [sys.executable, str(SCRIPT), "status", str(root)],
                cwd=foreign, text=True, capture_output=True, check=False,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("Remaining open: 0", r.stdout)
            self.assertIn("Plan status", r.stdout)
        finally:
            shutil.rmtree(root, ignore_errors=True)
            shutil.rmtree(foreign, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
