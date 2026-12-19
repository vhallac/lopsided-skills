#!/usr/bin/env python3
"""Lint: skill script references must follow the Agent Skills convention.

Refs: issue #118, decision 018 (design/decisions/018-skill-script-relative-paths.md).

Rules over skills/**/*.md:
  (a) no `<skill-directory>` placeholder references;
  (b) no repo-relative `skills/<skill>/scripts/...` paths (they only work
      inside a checkout of this repository);
  (c) every `scripts/<file>` reference must resolve to a real file inside
      that skill's own folder.

Exempt: skills/commit-gate-wiring/reference/manifest.md — its `scripts/...`
entries describe the *target project's* gates manifest, not this skill's
bundled scripts.

Run: python3 tests/test_skill_script_paths.py
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SKILLS = REPO / "skills"

EXEMPT = {
    Path("skills/commit-gate-wiring/reference/manifest.md"),
}

RESOLUTION_INSTRUCTION = "relative to the directory containing this SKILL.md"

PLACEHOLDER = re.compile(r"<skill-directory>")
REPO_RELATIVE = re.compile(r"(?<![\w/.])skills/[\w.-]+/scripts/")
SCRIPT_REF = re.compile(r"(?<![\w./-])scripts/([\w./-]+)")
# Leading ./ and ../ spellings are normalized away before matching: after
# normalization the dotted form is indistinguishable from the bare form, and
# both remain linted. The prefix may sit anywhere in a token (a path can be
# preceded by prose), so the strip applies at any word boundary, not just
# at line start.
DOTTED_PREFIX = re.compile(r"(?<![\w/])(?:\.{1,2}/)+")
# Script references only normalize a leading ./ — a leading ../ can never
# resolve inside the skill root, so it is flagged as a violation instead of
# being normalized into the bare form.
DOT_SLASH_PREFIX = re.compile(r"(?<![\w/])(?:\./)+")
DOTDOT_SCRIPT_REF = re.compile(r"(?<![\w/])(?:\.\./)+scripts/")
# A leading <name>/ prefix (e.g. <skill-name>/scripts/x) is not the Agent
# Skills relative-path form (spec form is `scripts/<file>` relative to the
# skill root), so it is flagged as a violation wherever it appears — even
# when followed by a real path, and even when prefixed with ./ or ../.
NAMED_PREFIX = re.compile(r"(?<![\w/])[^\s]+/(?:\.{1,2}/)*scripts/")
# A runner-prefixed invocation: python3/python/bash/sh followed by
# scripts/<file>. Recognized anywhere in a line — including inside prose and
# inline code spans — because a prose sentence can legitimately instruct the
# agent to run it (PR 119 round 7, R7.F1). Leading ./ spellings are
# normalized away before matching.
RUNNER_INVOCATION = re.compile(
    r"(?<![\w./-])(?:python3|python|bash|sh)\s+scripts/[\w./-]+"
)


def skill_md_files():
    return sorted(
        p for p in SKILLS.rglob("*.md")
        if p.relative_to(REPO) not in EXEMPT
    )


def script_ref_targets(md_path: Path):
    """Yield (lineno, matched-script-path) for every scripts/<file> reference.

    A leading ./ is stripped from the line before matching, so a dotted
    spelling of a real file is checked like the bare form. A leading ../ is
    NOT normalized: it is flagged as a violation by
    test_script_refs_resolve_within_own_skill, because a path above the
    skill root can never resolve inside it.
    """
    text = md_path.read_text(encoding="utf-8")
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = DOT_SLASH_PREFIX.sub("", raw)
        for m in SCRIPT_REF.finditer(line):
            yield lineno, m.group(1)


def invokes_bundled_script(line: str) -> bool:
    """True when the line genuinely invokes a bundled script.

    Recognized forms (after normalizing any leading ./ prefix):
      - a runner (python3 / python / bash / sh) followed by scripts/<file>,
        recognized anywhere in the line, including inside prose and inline
        code spans — a prose sentence may instruct the agent to run it;
      - a bare scripts/<file> token in command position: line start, or
        immediately after a command separator ( ; & && || ), a subshell/brace
        group, or then/do.

    Command separators deliberately exclude a single `|`, so a bare
    `scripts/<file>` mention in a markdown table row or backticked prose is
    NOT an invocation (PR 119 round 7, R7.F1). A runner-prefixed reference
    is matched anywhere in the line, including inside a table cell.
    """
    normalized = DOT_SLASH_PREFIX.sub("", line)
    if RUNNER_INVOCATION.search(normalized):
        return True
    for segment in re.split(r";|&{1,2}|\|\||[()]|\bthen\b|\bdo\b", normalized):
        tokens = segment.split()
        if tokens and tokens[0].startswith("scripts/"):
            return True
    return False


def repo_relative_targets(md_path: Path):
    """Yield (lineno, matched-repo-relative-path) for every repo-relative path.

    Dotted spellings (./skills/..., ../skills/...) are normalized before
    matching so they cannot hide the repo-relative form.
    """
    text = md_path.read_text(encoding="utf-8")
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = DOTTED_PREFIX.sub("", raw)
        for m in REPO_RELATIVE.finditer(line):
            yield lineno, m.group(0)


class TestSkillScriptPaths(unittest.TestCase):
    # claim: 118-SC-1/1/test_no_placeholder_references
    # claim text: no <skill-directory> placeholder references remain in any skill markdown file
    # scenario: Scenario: lint the skills tree —
    #   Given skills/**/*.md
    #   When scanned for the placeholder
    #   Then no reference to it is found
    def test_no_placeholder_references(self):
        violations = []
        for md in skill_md_files():
            text = md.read_text(encoding="utf-8")
            for lineno, line in enumerate(text.splitlines(), 1):
                if PLACEHOLDER.search(line):
                    violations.append(f"{md.relative_to(REPO)}:{lineno}: {line.strip()}")
        self.assertEqual(
            violations, [],
            "<skill-directory> placeholder references found (decision 018 forbids them):",
        )

    # claim: 118-SC-1/2/test_no_repo_relative_script_paths
    # claim text: no repo-relative skills/<skill>/scripts/ paths remain in any skill markdown file; dotted spellings (./skills/..., ../skills/...) are normalized and linted like the bare form, and the exempt file skills/commit-gate-wiring/reference/manifest.md (whose scripts/... entries describe the target project's gates manifest) is not linted
    # scenario: Scenario: lint the skills tree —
    #   Given skills/**/*.md
    #   When scanned for repo-relative script paths, with leading ./ and ../ stripped
    #   Then none is found
    def test_no_repo_relative_script_paths(self):
        violations = []
        for md in skill_md_files():
            for lineno, match in repo_relative_targets(md):
                violations.append(f"{md.relative_to(REPO)}:{lineno}: {match}")
        self.assertEqual(
            violations, [],
            "repo-relative skills/<skill>/scripts/ paths found (only valid inside a checkout):",
        )

    # claim: 118-SC-1/3/test_script_refs_resolve_within_own_skill
    # claim text: every scripts/<file> reference resolves to a real file inside the referencing skill's own folder; a leading ./ spelling is normalized and linted like the bare form, a leading ../ spelling is itself a violation because a path above the skill root can never resolve inside it, a leading <name>/ prefix is a violation regardless of whether its target exists, and the exempt file skills/commit-gate-wiring/reference/manifest.md (whose scripts/... entries describe the target project's gates manifest) is not linted
    # scenario: Scenario: lint the skills tree —
    #   Given each scripts/<file> reference in skills/**/*.md
    #   When checked against that skill's own scripts/ folder, with a leading ./ stripped and a leading ../ flagged
    #   Then every target exists and no reference carries a leading ../
    def test_script_refs_resolve_within_own_skill(self):
        violations = []
        for md in skill_md_files():
            # References are relative to the skill root = the folder
            # containing SKILL.md; walk up from the referencing file.
            skill_root = md.parent
            while skill_root.name != "scripts" and not (skill_root / "SKILL.md").is_file():
                parent = skill_root.parent
                if parent == skill_root:
                    break
                skill_root = parent
            text = md.read_text(encoding="utf-8")
            for lineno, raw in enumerate(text.splitlines(), 1):
                if DOTDOT_SCRIPT_REF.search(raw):
                    violations.append(
                        f"{md.relative_to(REPO)}:{lineno}: leading ../ can never resolve inside the skill root: {raw.strip()}"
                    )
            for lineno, target in script_ref_targets(md):
                # target is what follows the `scripts/` prefix.
                target = target.rstrip(".,;:)")
                if not (skill_root / "scripts" / target).exists():
                    violations.append(
                        f"{md.relative_to(REPO)}:{lineno}: scripts/{target} does not exist in {skill_root.name}"
                    )
        self.assertEqual(
            violations, [],
            "scripts/<file> references that do not exist in the skill's own folder, or carry a leading ../:",
        )

    # claim: 118-SC-1/3/test_no_non_spec_script_prefixes
    # claim text: every script reference is the spec form scripts/<file> relative to the skill root; a leading <name>/ prefix (e.g. <skill-name>/scripts/x) is a repo-relative-style violation wherever it appears, even when its target exists, and a leading ./ or ../ prefix is normalized so it cannot mask the <name>/ form
    # scenario: Scenario: prefixed spellings —
    #   Given skills/**/*.md
    #   When scanned for references carrying a leading <name>/ prefix
    #   Then none is found
    def test_no_non_spec_script_prefixes(self):
        violations = []
        for md in skill_md_files():
            text = md.read_text(encoding="utf-8")
            for lineno, raw in enumerate(text.splitlines(), 1):
                line = DOTTED_PREFIX.sub("", raw)
                if NAMED_PREFIX.search(line):
                    violations.append(f"{md.relative_to(REPO)}:{lineno}: {raw.strip()}")
        self.assertEqual(
            violations, [],
            "references with a leading <name>/ prefix found (spec form is scripts/<file> relative to the skill root):",
        )

    # claim: 118-SC-2/1/test_skills_with_scripts_state_resolution_rule
    # claim text: every skill shipping a scripts/ folder carries the resolution instruction in its SKILL.md, and the instruction appears before the file's first command that invokes a bundled script (decision 018); recognized invocation forms are (i) python3/python/bash/sh followed by scripts/<file>, recognized anywhere in the line including inside prose and inline code, and (ii) a bare scripts/<file> token in command position — line start or after ; & && || then/do; a bare scripts/<file> mention in a markdown table cell or backticked prose is not an invocation, while the runner form is recognized anywhere including table cells; leading ./ normalization applies; the lint enforces both presence and ordering
    # scenario: Scenario: resolution instruction present and early —
    #   Given a skill ships a scripts/ folder
    #   When its SKILL.md is read
    #   Then it states that script paths are relative to the directory containing this SKILL.md, and the instruction line precedes the first scripts/<file> invocation (runner-form anywhere in the line, or a bare command-position reference)

    def test_skills_with_scripts_state_resolution_rule(self):
        """Every skill shipping a scripts/ folder must carry the resolution instruction, before its first script invocation."""
        missing = []
        late = []
        for scripts_dir in sorted(SKILLS.glob("*/scripts")):
            skill_dir = scripts_dir.parent
            if not any(skill_dir.rglob("SKILL.md")):
                continue
            md = skill_dir / "SKILL.md"
            if not md.is_file():
                continue
            text = md.read_text(encoding="utf-8")
            if RESOLUTION_INSTRUCTION not in text:
                missing.append(str(md.relative_to(REPO)))
                continue
            instruction_line = next(
                i for i, line in enumerate(text.splitlines(), 1)
                if RESOLUTION_INSTRUCTION in line
            )
            invocation_line = next(
                (i for i, line in enumerate(text.splitlines(), 1)
                 if invokes_bundled_script(line)),
                None,
            )
            if invocation_line is not None and instruction_line > invocation_line:
                late.append(
                    f"{md.relative_to(REPO)}: instruction at line {instruction_line} "
                    f"follows the first script invocation at line {invocation_line}"
                )
        self.assertEqual(
            missing, [],
            "skills with bundled scripts missing the resolution instruction:",
        )
        self.assertEqual(
            late, [],
            "skills whose resolution instruction follows the first script invocation (decision 018 requires it before):",
        )

    # claim: 118-SC-2/2/test_detector_recognizes_invocation_forms
    # claim text: invokes_bundled_script classifies exactly the genuine bundled-script invocation forms: a runner (python3/python/bash/sh) + scripts/<file> anywhere in the line including inside prose and inline code, ./-prefixed spellings, and a bare scripts/<file> at command position (line start or after ; & && || then/do); a bare scripts/<file> mention in a markdown table cell, backticked, or plain prose is not an invocation, while a runner-prefixed reference is recognized anywhere including table cells
    # scenario: Scenario: detector classification —
    #   Given representative lines covering each form
    #   When classified by invokes_bundled_script
    #   Then runner-form and command-position lines invoke; bare table-row, backticked, and prose mentions do not
    def test_detector_recognizes_invocation_forms(self):
        positives = [
            # the prose/backtick runner form R7.F1 reported missed
            ("Run it as `python3 scripts/contracts-cli.py <command>`"),
            # runner form inside a markdown table cell: R7.F1 recognizes it anywhere
            ("| `python3 scripts/contracts-cli.py <command>` | runs a command |"),
            ("Run it as `python3 ./scripts/contracts-cli.py <command>`"),
            ("python3 ./scripts/contracts-cli.py init"),
            ("scripts/contracts-cli.py init"),
            ("if ready; then scripts/plan.py status"),
            ("echo done && scripts/rounds.py marker round"),
        ]
        for line in positives:
            self.assertTrue(invokes_bundled_script(line), f"expected invocation: {line}")
        negatives = [
            # markdown table cell: a single | is not a command separator
            ("| `scripts/rounds.py` | rendering and fetching the round markers |"),
            ("| `scripts/worktree.sh` | creating and removing the review worktree |"),
            # backticked bare mention inside prose
            ("The script lives at `scripts/plan.py` \u2014 relative to this SKILL.md."),
            # plain prose mention
            ("See scripts/rounds.py documentation below for details."),
        ]
        for line in negatives:
            self.assertFalse(invokes_bundled_script(line), f"expected non-invocation: {line}")

    # claim: 118-SC-3/1/test_rounds_copies_are_identical
    # claim text: the duplicated rounds.py shipped by publish-review and review-change stays byte-identical, so the copies cannot drift silently
    # scenario: Scenario: duplicate-copy identity —
    #   Given the rounds.py in both skills
    #   When the two files are compared byte-for-byte
    #   Then they are identical
    def test_rounds_copies_are_identical(self):
        publish_copy = REPO / "skills" / "publish-review" / "scripts" / "rounds.py"
        review_copy = REPO / "skills" / "review-change" / "scripts" / "rounds.py"
        self.assertTrue(publish_copy.is_file() and review_copy.is_file(),
                        "both skills must ship their own rounds.py copy")
        self.assertEqual(
            publish_copy.read_bytes(), review_copy.read_bytes(),
            "publish-review and review-change rounds.py copies have drifted",
        )

    # claim: 118-SC-3/2/test_rounds_test_copies_match_modulo_claim_block
    # claim text: the duplicated test_rounds.py shipped by publish-review and review-change are identical outside their claim-block region (the claim lines legitimately differ: 118-SC-6/1 vs 118-SC-6/2), so a drift outside that region is caught
    # scenario: Scenario: duplicate-test-copy identity —
    #   Given the test_rounds.py in both skills
    #   When the two files are compared with claim-block lines stripped
    #   Then they are identical
    def test_rounds_test_copies_match_modulo_claim_block(self):
        publish_copy = REPO / "skills" / "publish-review" / "scripts" / "test_rounds.py"
        review_copy = REPO / "skills" / "review-change" / "scripts" / "test_rounds.py"
        self.assertTrue(publish_copy.is_file() and review_copy.is_file(),
                        "both skills must ship their own test_rounds.py copy")
        # Strip the whole claim-block region: claim/claim-text/scenario
        # lines plus their indented continuation lines (Given/When/Then),
        # so only legitimate claim-block differences are tolerated.
        claim_start = re.compile(r"^\s*#\s*claim(:| text:)|^\s*#\s*scenario:")
        continuation = re.compile(r"^\s*#\s+\S")
        stripped = []
        for copy in (publish_copy, review_copy):
            lines = copy.read_text(encoding="utf-8").splitlines()
            out = []
            in_block = False
            for ln in lines:
                if claim_start.match(ln):
                    in_block = True
                    continue
                if in_block and continuation.match(ln):
                    continue
                in_block = False
                out.append(ln)
            stripped.append(out)
        self.assertEqual(
            stripped[0], stripped[1],
            "publish-review and review-change test_rounds.py copies have drifted outside their claim-block region",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
