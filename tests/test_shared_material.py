#!/usr/bin/env python3
"""Drift test: registry-named shared material must stay complete and identical.

Refs: issue #123, decision 017 (self-containment — extended by design's
decision 019), tests/shared-material.json (the external registry).

The registry names, per entry, an item shared between skills (a file at a
path relative to each carrier's skill root, or a markdown heading whose body
must match verbatim — the heading's carrier file is named by the entry's
optional `path`, defaulting to `SKILL.md`) and the skill directories that
carry it. Shared material
is duplicated into each carrier and never cross-referenced; this test verifies
that duplication stays honest:

  - completeness: every named carrier exists under skills/ and carries the item;
  - identity: file entries compare bytes across carriers; fragment entries
    extract the named heading's body from each carrier and compare verbatim
    (line endings normalized only);
  - violations name the entry, the carrier, and the difference;
  - malformed registry entries fail loudly, naming the offending entry;
  - the test never writes to any tree file (fixtures live in a temp dir).

Run: python3 tests/test_shared_material.py
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SKILLS = REPO / "skills"
REGISTRY = Path(__file__).resolve().parent / "shared-material.json"

REQUIRED_KEYS = {"id", "kind", "carriers", "note"}
KINDS = {"reference", "script", "fragment"}


def load_registry(raw):
    """Validate raw registry JSON; return the parsed entry list.

    Every violation is one line naming the offending entry. Raises
    AssertionError when the registry is malformed so the caller fails loudly.
    """
    violations = []
    if not isinstance(raw, list):
        raise AssertionError("registry: top-level value must be a JSON array")
    seen_ids = set()
    for index, entry in enumerate(raw):
        label = f"entry[{index}]"
        if not isinstance(entry, dict):
            violations.append(
                f"{label}: must be an object, got {type(entry).__name__}")
            continue
        missing = REQUIRED_KEYS - set(entry)
        if missing:
            violations.append(f"{label}: missing required key(s) {sorted(missing)}")
        entry_id = entry.get("id", "<no id>")
        label = f"entry '{entry_id}'"
        kind = entry.get("kind")
        if kind not in KINDS:
            violations.append(
                f"{label}: kind must be one of {sorted(KINDS)}, got {kind!r}")
        carriers = entry.get("carriers")
        if (not isinstance(carriers, list) or not carriers
                or not all(isinstance(c, str) for c in carriers)):
            violations.append(
                f"{label}: carriers must be a non-empty list of strings, "
                f"got {carriers!r}")
        elif len(set(carriers)) != len(carriers):
            violations.append(f"{label}: duplicate carrier names {carriers}")
        if entry_id in seen_ids:
            violations.append(f"{label}: duplicate entry id")
        seen_ids.add(entry_id)
        if kind == "fragment":
            heading = entry.get("heading")
            if not isinstance(heading, str) or not heading.strip():
                violations.append(
                    f"{label}: fragment entries need a non-empty 'heading', "
                    f"got {heading!r}")
            path = entry.get("path")
            if path is not None and (
                    not isinstance(path, str) or not path.strip()):
                violations.append(
                    f"{label}: fragment 'path' must be a non-empty string "
                    f"when present, got {path!r}")
        else:
            path = entry.get("path")
            if not isinstance(path, str) or not path.strip():
                violations.append(
                    f"{label}: file entries need a non-empty 'path', got {path!r}")
    assert not violations, (
        "malformed registry entry:" + "".join("\n" + v for v in violations))
    return raw


HEADING = re.compile(r"^#{1,6}\s")


def read_text_normalized(path):
    """Read a text file with CRLF/CR normalized to LF (the only normalization)."""
    return (path.read_bytes().decode("utf-8")
            .replace("\r\n", "\n").replace("\r", "\n"))


FENCE_RUN = re.compile(r"^ {0,3}(`{3,}|~{3,})")


def fenced_line_flags(lines):
    """Return one flag per line: True for lines inside a fenced code block
    (the fence delimiter lines included). Fence state is tracked so `#`-like
    lines inside fences are never mistaken for headings. Per CommonMark a
    fence closes only on the same delimiter character with a run at least as
    long as the opener, so a shorter nested run stays inside the block."""
    flags = [False] * len(lines)
    fence = None  # (delimiter char, opener run length) while a fence is open
    for i, line in enumerate(lines):
        match = FENCE_RUN.match(line)
        if fence is None:
            if match:
                fence = (match.group(1)[0], len(match.group(1)))
                flags[i] = True
        else:
            flags[i] = True
            if (match and match.group(1)[0] == fence[0]
                    and len(match.group(1)) >= fence[1]
                    and not line[match.end():].strip()):
                fence = None
    return flags


def extract_heading_body(text, heading):
    """Return the body under `heading`: everything after the heading line up
    to the next heading of level <= the matched heading's level. None if the
    heading is absent. Lines inside fenced code blocks never start or end a
    body (`#`-like lines there are not headings)."""
    lines = text.splitlines()
    fenced = fenced_line_flags(lines)
    target_level = None
    start = None
    wanted = heading.strip()
    for i, line in enumerate(lines):
        if fenced[i] or not HEADING.match(line):
            continue
        if (line.strip() == wanted
                or line.strip().lstrip("#").strip() == wanted):
            target_level = len(line) - len(line.lstrip("#"))
            start = i + 1
            break
    if start is None:
        return None
    end = len(lines)
    for j in range(start, len(lines)):
        if fenced[j] or not HEADING.match(lines[j]):
            continue
        level = len(lines[j]) - len(lines[j].lstrip("#"))
        if level <= target_level:
            end = j
            break
    return "\n".join(lines[start:end])


def identity_violations(repo_root, registry):
    """Completeness + identity checks over `registry` against `repo_root`.

    Returns one line per violation, naming the entry, the carrier, and the
    difference. The same code path guards the real tree and the synthetic
    fixtures used by the failure-mode tests below.
    """
    skills_root = repo_root / "skills"
    violations = []
    for entry in registry:
        eid = entry["id"]
        payloads = {}
        for carrier in entry["carriers"]:
            skill_root = skills_root / carrier
            if not skill_root.is_dir():
                violations.append(
                    f"{eid}: carrier skill directory does not exist: {skill_root}")
                continue
            if entry["kind"] == "fragment":
                target = skill_root / entry.get("path", "SKILL.md")
                if not target.is_file():
                    violations.append(
                        f"{eid}: carrier {carrier} has no {target} to hold the fragment")
                    continue
                body = extract_heading_body(
                    read_text_normalized(target), entry["heading"])
                if body is None:
                    violations.append(
                        f"{eid}: carrier {carrier} does not contain heading "
                        f"'{entry['heading']}' in {target}")
                    continue
                payloads[carrier] = body
            else:
                target = skill_root / entry["path"]
                if not target.is_file():
                    violations.append(
                        f"{eid}: carrier {carrier} is missing registered file {target}")
                    continue
                payloads[carrier] = target.read_bytes()
        reference = None
        for carrier in entry["carriers"]:
            if carrier not in payloads:
                continue
            if reference is None:
                reference = (carrier, payloads[carrier])
                continue
            base_carrier, base = reference
            if payloads[carrier] != base:
                diff = ("verbatim bodies differ" if entry["kind"] == "fragment"
                        else "bytes differ")
                violations.append(
                    f"{eid}: drifted copy in carrier {carrier} vs {base_carrier} ({diff})")
    return violations


def build_fixture_tree(tmpdir, entries):
    """Materialize a minimal skills/ tree for entries (each carrier gets an
    identical payload copy). Only used by synthetic-fixture tests; writes go
    to a temp dir, never to the repo tree."""
    root = Path(tmpdir)
    for entry in entries:
        for carrier in entry["carriers"]:
            skill_root = root / "skills" / carrier
            skill_root.mkdir(parents=True, exist_ok=True)
            if entry["kind"] == "fragment":
                target = skill_root / entry.get("path", "SKILL.md")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(
                    f"# {carrier}\n\n{entry['heading']}\n\nbody text\n",
                    encoding="utf-8")
            else:
                script = skill_root / entry["path"]
                script.parent.mkdir(parents=True, exist_ok=True)
                script.write_bytes(b"fixture payload\n")
    return root


class TestSharedMaterial(unittest.TestCase):
    def setUp(self):
        self.registry = load_registry(
            json.loads(REGISTRY.read_text(encoding="utf-8")))
        # Snapshot tree files (modification time and content hash) so the
        # never-rewrites check can detect accidental mutation of real files
        # during this run — including a rewrite that restores mtimes.
        self.snapshot = {}
        for path in sorted(REPO.rglob("*")):
            if path.is_file() and ".git" not in path.parts:
                self.snapshot[path] = (
                    path.stat().st_mtime_ns,
                    hashlib.sha256(path.read_bytes()).hexdigest())

    # claim: 123-SC-1/1/test_carriers_carry_identical_registered_items
    # claim text: every carrier named in the registry exists under skills/ and carries an identical copy of the registered item — file kinds byte-for-byte, fragment kinds as verbatim heading+body (line endings normalized only)
    # scenario: Scenario: 123-SC-1/1 — Registry-named carriers all carry an identical copy
    #   Given the registry names carriers "publish-review" and "review-change" for "scripts/rounds.py"
    #   When the drift test runs against the tree
    #   Then it exits 0
    def test_carriers_carry_identical_registered_items(self):
        violations = identity_violations(REPO, self.registry)
        self.assertEqual(violations, [],
                         "shared-material drift/completeness violations:")

    # claim: 123-SC-2/1/test_missing_carrier_is_reported
    # claim text: a registry entry naming a carrier that does not carry the registered file fails the test, and the report names the entry and the missing carrier
    # scenario: Scenario: 123-SC-2/1 — A carrier missing the shared file is reported
    #   Given a registry entry naming a carrier that does not carry the registered file
    #   When the drift test runs
    #   Then it exits non-zero
    #   And the report names the entry and the missing carrier
    def test_missing_carrier_is_reported(self):
        tmpdir = tempfile.mkdtemp(prefix="shared-material-sc2-")
        self.addCleanup(shutil.rmtree, tmpdir, True)
        entry = {"id": "probe-missing", "kind": "script",
                 "path": "scripts/probe.py", "note": "falsification fixture"}
        # Fixture tree carries only alpha; beta is named but deliberately absent.
        root = build_fixture_tree(tmpdir, [dict(entry, carriers=["alpha"])])
        violations = identity_violations(root, [dict(entry, carriers=["alpha", "beta"])])
        self.assertTrue(violations, "missing-carrier probe produced no violation")
        joined = "\n".join(violations)
        self.assertIn("probe-missing", joined)
        self.assertIn("beta", joined)

    # claim: 123-SC-3/1/test_drifted_copy_is_reported_with_carrier_and_difference
    # claim text: two carriers carrying different bytes at the registered path fail the test, and the report names the entry, the drifted carrier, and the difference
    # scenario: Scenario: 123-SC-3/1 — A drifted copy is reported with its carrier
    #   Given two carriers carrying different bytes at the registered path
    #   When the drift test runs
    #   Then it exits non-zero
    #   And the report names the entry, the drifted carrier, and the difference
    def test_drifted_copy_is_reported_with_carrier_and_difference(self):
        tmpdir = tempfile.mkdtemp(prefix="shared-material-sc3-")
        self.addCleanup(shutil.rmtree, tmpdir, True)
        entry = {"id": "probe-drift", "kind": "script",
                 "path": "scripts/probe.py",
                 "carriers": ["alpha", "beta"], "note": "falsification fixture"}
        root = build_fixture_tree(tmpdir, [entry])
        (root / "skills" / "beta" / "scripts" / "probe.py").write_bytes(
            b"drifted payload\n")
        violations = identity_violations(root, [entry])
        self.assertEqual(len(violations), 1,
                         f"expected exactly one drift violation, got: {violations}")
        self.assertIn("probe-drift", violations[0])
        self.assertIn("beta", violations[0])
        self.assertIn("bytes differ", violations[0])

    # claim: 123-SC-4/1/test_fragment_entries_compare_heading_plus_verbatim_body
    # claim text: a fragment entry extracts the named heading's body from each carrier and compares the bodies verbatim — line endings normalized only; any other byte difference is reported as drift
    # scenario: Scenario: 123-SC-4/1 — A fragment is compared as heading plus verbatim body
    #   Given a registry fragment entry naming a heading and its carriers
    #   When the drift test extracts the heading's body from each carrier
    #   Then it compares the bodies verbatim (line endings normalized only)
    #   And any other byte difference is reported as drift
    def test_fragment_entries_compare_heading_plus_verbatim_body(self):
        tmpdir = tempfile.mkdtemp(prefix="shared-material-sc4-")
        self.addCleanup(shutil.rmtree, tmpdir, True)
        heading = "## Extra information"
        entry = {"id": "probe-fragment", "kind": "fragment", "heading": heading,
                 "carriers": ["alpha", "beta"], "note": "falsification fixture"}
        root = build_fixture_tree(tmpdir, [entry])
        md_beta = root / "skills" / "beta" / "SKILL.md"
        # Identical bodies compare equal (build_fixture_tree wrote them alike).
        self.assertEqual(identity_violations(root, [entry]), [])
        # Line endings are normalized: CRLF must still match LF.
        md_beta.write_bytes(md_beta.read_bytes().replace(b"\n", b"\r\n"))
        self.assertEqual(identity_violations(root, [entry]), [],
                         "CRLF-vs-LF must normalize, not drift")
        # Any other byte difference is drift.
        md_beta.write_text(
            f"# beta\n\n{heading}\n\ndifferent body\n", encoding="utf-8")
        violations = identity_violations(root, [entry])
        self.assertEqual(len(violations), 1, f"unexpected violations: {violations}")
        self.assertIn("probe-fragment", violations[0])
        self.assertIn("beta", violations[0])
        self.assertIn("verbatim bodies differ", violations[0])
        # Falsifier: `#`-like lines inside a fenced code block are not
        # headings; drift below the fence must still be reported.
        fenced = {"id": "probe-fenced", "kind": "fragment", "heading": heading,
                  "carriers": ["alpha", "beta"], "note": "falsification fixture"}
        build_fixture_tree(tmpdir, [fenced])
        for carrier, secret in (("alpha", "secret A"), ("beta", "secret B")):
            (root / "skills" / carrier / "SKILL.md").write_text(
                f"# {carrier}\n\n{heading}\n\n```sh\n# not a heading\n```\n\n"
                f"{secret}\n", encoding="utf-8")
        violations = identity_violations(root, [fenced])
        self.assertEqual(
            len(violations), 1,
            f"drift below a fenced block must be reported, got: {violations}")
        self.assertIn("probe-fenced", violations[0])
        self.assertIn("beta", violations[0])
        # Falsifier (R2.F1): a short delimiter run inside a longer fence does
        # not close the fence; a `#`-like line below the nested run stays
        # inside the block and drift beneath it must still be reported.
        nested = {"id": "probe-nested-fence", "kind": "fragment",
                  "heading": heading, "carriers": ["alpha", "beta"],
                  "note": "falsification fixture"}
        build_fixture_tree(tmpdir, [nested])
        for carrier, secret in (("alpha", "secret A"), ("beta", "secret B")):
            (root / "skills" / carrier / "SKILL.md").write_text(
                f"# {carrier}\n\n{heading}\n\n````text\n```\n# inner run\n\n"
                f"{secret}\n```\n````\n", encoding="utf-8")
        violations = identity_violations(root, [nested])
        self.assertEqual(
            len(violations), 1,
            f"a 3-run inside a 4-run fence must not close it, got: {violations}")
        self.assertIn("probe-nested-fence", violations[0])
        self.assertIn("beta", violations[0])
        # Falsifier: a deeper subheading stays inside the compared body;
        # drift under `### Sub` must be reported.
        sub = {"id": "probe-sub", "kind": "fragment", "heading": heading,
               "carriers": ["alpha", "beta"], "note": "falsification fixture"}
        build_fixture_tree(tmpdir, [sub])
        for carrier, secret in (("alpha", "secret A"), ("beta", "secret B")):
            (root / "skills" / carrier / "SKILL.md").write_text(
                f"# {carrier}\n\n{heading}\n\n### Sub\n\n{secret}\n",
                encoding="utf-8")
        violations = identity_violations(root, [sub])
        self.assertEqual(
            len(violations), 1,
            f"drift under a deeper subheading must be reported, got: {violations}")
        self.assertIn("probe-sub", violations[0])
        self.assertIn("beta", violations[0])
        # Falsifier: a fragment registered at a non-default carrier file
        # (optional 'path') is extracted from there and drift-reported.
        offpath = {"id": "probe-fragment-path", "kind": "fragment",
                   "heading": heading, "path": "reference/shared.md",
                   "carriers": ["alpha", "beta"], "note": "falsification fixture"}
        load_registry([offpath])
        build_fixture_tree(tmpdir, [offpath])
        for carrier, secret in (("alpha", "secret A"), ("beta", "secret B")):
            target = root / "skills" / carrier / "reference" / "shared.md"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                f"# {carrier}\n\n{heading}\n\n{secret}\n", encoding="utf-8")
        violations = identity_violations(root, [offpath])
        self.assertEqual(
            len(violations), 1,
            f"drift in a non-default fragment file must be reported, got: {violations}")
        self.assertIn("probe-fragment-path", violations[0])
        self.assertIn("beta", violations[0])
        # The missing-file report names the actual target file.
        (root / "skills" / "beta" / "reference" / "shared.md").unlink()
        violations = identity_violations(root, [offpath])
        self.assertTrue(
            any("probe-fragment-path" in v and "reference/shared.md" in v
                for v in violations),
            f"missing-file report must name the target path, got: {violations}")

    # claim: 123-SC-5/1/test_never_rewrites_tree_files
    # claim text: running the drift test modifies no file in the tree — every pre-existing file's modification time and content are unchanged afterwards (this test reads only; its fixtures live in a temp dir)
    # scenario: Scenario: 123-SC-5/1 — The drift test never rewrites files
    #   When the drift test runs against the tree
    #   Then no file in the tree is modified afterwards
    def test_never_rewrites_tree_files(self):
        # Exercise the real-tree check once more, then confirm mtimes and
        # content intact (a rewrite that restores mtimes is still a rewrite).
        identity_violations(REPO, self.registry)
        mutated = []
        for path, (mtime, digest) in self.snapshot.items():
            if (not path.exists() or path.stat().st_mtime_ns != mtime
                    or hashlib.sha256(path.read_bytes()).hexdigest() != digest):
                mutated.append(str(path.relative_to(REPO)))
        self.assertEqual(mutated, [],
                         "drift test rewrote tree files (it must never write):")

    # claim: 123-SC-6/1/test_malformed_registry_entry_fails_loudly
    # claim text: a registry entry missing a required key fails the test loudly, and the report names the offending entry
    # scenario: Scenario: 123-SC-6/1 — A malformed registry entry fails loudly
    #   Given a registry entry missing a required key
    #   When the drift test runs
    #   Then it exits non-zero
    #   And the report names the offending entry
    def test_malformed_registry_entry_fails_loudly(self):
        good = {"id": "probe-good", "kind": "script", "path": "scripts/p.py",
                "carriers": ["alpha"], "note": "n"}
        malformed = {"id": "probe-no-path", "kind": "script",
                     "carriers": ["alpha"], "note": "missing 'path' on purpose"}
        with self.assertRaises(AssertionError) as ctx:
            load_registry([good, malformed])
        message = str(ctx.exception)
        self.assertIn("probe-no-path", message,
                      "malformed-entry report must name the offending entry")
        self.assertIn("'path'", message)


if __name__ == "__main__":
    unittest.main(verbosity=2)