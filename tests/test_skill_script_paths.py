#!/usr/bin/env python3
"""Lint: skill script references must follow the Agent Skills convention.

Refs: issue #118, decision 017 (design/decisions/017-skill-script-relative-paths.md).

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

PLACEHOLDER = re.compile(r"<skill-directory>")
REPO_RELATIVE = re.compile(r"(?<![\w/.])skills/[\w.-]+/scripts/")
SCRIPT_REF = re.compile(r"(?<![\w./-])scripts/([\w./-]+)")


def skill_md_files():
    return sorted(
        p for p in SKILLS.rglob("*.md")
        if p.relative_to(REPO) not in EXEMPT
    )


def script_ref_targets(md_path: Path):
    """Yield (lineno, matched-script-path) for every scripts/<file> reference."""
    text = md_path.read_text(encoding="utf-8")
    for lineno, line in enumerate(text.splitlines(), 1):
        for m in SCRIPT_REF.finditer(line):
            yield lineno, m.group(1)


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
            "<skill-directory> placeholder references found (decision 017 forbids them):",
        )

    # claim: 118-SC-1/2/test_no_repo_relative_script_paths
    # claim text: no repo-relative skills/<skill>/scripts/ paths remain in any skill markdown file
    # scenario: Scenario: lint the skills tree —
    #   Given skills/**/*.md
    #   When scanned for repo-relative script paths
    #   Then none is found
    def test_no_repo_relative_script_paths(self):
        violations = []
        for md in skill_md_files():
            text = md.read_text(encoding="utf-8")
            for lineno, line in enumerate(text.splitlines(), 1):
                if REPO_RELATIVE.search(line):
                    violations.append(f"{md.relative_to(REPO)}:{lineno}: {line.strip()}")
        self.assertEqual(
            violations, [],
            "repo-relative skills/<skill>/scripts/ paths found (only valid inside a checkout):",
        )

    # claim: 118-SC-1/3/test_script_refs_resolve_within_own_skill
    # claim text: every scripts/<file> reference resolves to a real file inside the referencing skill's own folder
    # scenario: Scenario: lint the skills tree —
    #   Given each scripts/<file> reference in skills/**/*.md
    #   When checked against that skill's own scripts/ folder
    #   Then every target exists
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
            for lineno, target in script_ref_targets(md):
                # target is what follows the `scripts/` prefix.
                target = target.rstrip(".,;:)")
                if not (skill_root / "scripts" / target).exists():
                    violations.append(
                        f"{md.relative_to(REPO)}:{lineno}: scripts/{target} does not exist in {skill_root.name}"
                    )
        self.assertEqual(
            violations, [],
            "scripts/<file> references that do not exist in the skill's own folder:",
        )

    # claim: 118-SC-2/1/test_skills_with_scripts_state_resolution_rule
    # claim text: every skill shipping a scripts/ folder carries the resolution instruction near the top of its SKILL.md
    # scenario: Scenario: resolution instruction present —
    #   Given a skill ships a scripts/ folder
    #   When its SKILL.md is read
    #   Then it states that script paths are relative to the directory containing this SKILL.md
    def test_skills_with_scripts_state_resolution_rule(self):
        """Every skill shipping a scripts/ folder must carry the resolution instruction."""
        missing = []
        for scripts_dir in sorted(SKILLS.glob("*/scripts")):
            skill_dir = scripts_dir.parent
            if not any(skill_dir.rglob("SKILL.md")):
                continue
            md = skill_dir / "SKILL.md"
            if not md.is_file():
                continue
            text = md.read_text(encoding="utf-8")
            if "relative to the directory containing this SKILL.md" not in text:
                missing.append(str(md.relative_to(REPO)))
        self.assertEqual(
            missing, [],
            "skills with bundled scripts missing the resolution instruction:",
        )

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
