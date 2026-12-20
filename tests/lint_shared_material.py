#!/usr/bin/env python3
"""Advisory lint — surface unregistered shared-material candidates (issue #124).

Scans every text file under skills/, compares file pairs for common blocks of
>= MIN_COMMON_BLOCK consecutive normalized lines (normalized: leading/trailing
whitespace trimmed; blank and <4-char lines dropped), and suppresses pairs that
are (a) carriers of the same tests/shared-material.json entry at the entry's
path (already drift-guarded by tests/test_shared_material.py) or (b) on the
inline exclusion list below. Remaining pairs are candidates and are reported
with both paths, line ranges, a block preview and the disposition reminder
(register / deduplicate / leave).

Scope rules (maintainer decisions, 2026-12-19, issue #124):
1. Only cross-skill pairs are candidates — the registry concept is
cross-skill by construction (carriers are skill directories), so
same-skill duplication has no registerable disposition.
2. Test files are out of scope entirely: their subject is fixed, so they
cannot drift much.
3. Script-to-script pairs are out of scope: at this stage no fragment is
shared between scripts — scripts are either duplicated fully or not at
all, so a shared script fragment has no usable disposition.

Advisory contract: the exit status is 0 whenever the scan completes, regardless
of findings — a warning can never fail a verification run. Nonzero is reserved
for internal errors (unreadable file, malformed registry), which the caller
must resolve before trusting the run.

Usage: python3 tests/lint_shared_material.py
"""

import itertools
import json
import sys
from collections import defaultdict
from pathlib import Path

# Tuning constant, pinned by tests/test_lint_shared_material.py: a candidate is
# a pair sharing at least this many consecutive normalized lines.
MIN_COMMON_BLOCK = 6

REGISTRY_KINDS = ("reference", "script", "fragment")

# Exclusion list for false-positive pairs, kept inside the lint so the registry
# schema stays untouched (decision 019: kinds are exhaustive; a schema change
# would require a new decision). One reason per entry; keyed by the frozenset
# of repo-relative paths.
EXCLUDED_PAIRS = {
    frozenset((
        "skills/review-change/scripts/worktree.sh",
        "skills/worktree-management/scripts/worktree.sh",
    )): "same basename, deliberately different tools; verified: 17 of 98 "
        "lines common, all git plumbing (issue #124 design decisions)",
}


# Extensions treated as scripts for scope rule 3.
SCRIPT_SUFFIXES = frozenset((".py", ".sh", ".bash", ".zsh", ".ps1", ".pl", ".rb"))


class LintError(Exception):
    """Internal error: unreadable file, malformed registry, or similar."""


def is_test_file(path):
    """Scope rule 2: test files never participate in detection."""
    name = path.name
    return ("tests" in path.parts or name.startswith("test_")
            or name.endswith("_test.py"))


def is_script_file(path):
    """Scope rule 3: scripts are duplicated fully or not at all.
    Structural rule: any file under a scripts/ directory is a script,
    regardless of suffix; the suffix whitelist also applies elsewhere."""
    return "scripts" in path.parts or path.suffix in SCRIPT_SUFFIXES


def skill_of(path, skills_root):
    """Top-level skill directory a file belongs to (scope rule 1)."""
    parts = path.relative_to(skills_root).parts
    return parts[0] if parts else ""


def load_registry(repo):
    """Load tests/shared-material.json; raise LintError if malformed."""
    path = repo / "tests" / "shared-material.json"
    try:
        raw = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise LintError("cannot read registry {}: {}".format(path, exc))
    try:
        entries = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise LintError("malformed registry {}: {}".format(path, exc))
    if not isinstance(entries, list):
        raise LintError(
            "malformed registry {}: top level must be a list".format(path))
    for index, entry in enumerate(entries):
        label = "registry entry {}".format(index)
        if not isinstance(entry, dict):
            raise LintError("{}: must be an object".format(label))
        if not isinstance(entry.get("id"), str) or not entry["id"].strip():
            raise LintError("{}: needs a non-empty 'id'".format(label))
        kind = entry.get("kind")
        if kind not in REGISTRY_KINDS:
            raise LintError(
                "{}: kind must be one of {} (got {!r})".format(
                    label, REGISTRY_KINDS, kind))
        carriers = entry.get("carriers")
        if (not isinstance(carriers, list) or not carriers
                or not all(isinstance(c, str) and c.strip() for c in carriers)):
            raise LintError(
                "{}: needs a non-empty 'carriers' list".format(label))
        path = entry.get("path")
        if path is not None and (not isinstance(path, str) or not path.strip()):
            raise LintError(
                "{}: 'path' must be a non-empty string when present, "
                "got {!r}".format(label, path))
        if kind == "script" and not (isinstance(path, str) and path.strip()):
            raise LintError("{}: script entries need a non-empty 'path'".format(
                label))
    return entries


def registered_pairs(entries):
    """Frozenset pairs of carrier files that one registry entry names at its
    path. Entries without a resolvable file path (pathless references) do not
    form pairs; fragments resolve to the SKILL.md default. Mirrors the drift
    test's path resolution."""
    pairs = set()
    for entry in entries:
        default = "SKILL.md" if entry["kind"] == "fragment" else None
        path = entry.get("path") or default
        if not path:
            continue
        for a, b in itertools.combinations(sorted(set(entry["carriers"])), 2):
            pairs.add(frozenset((
                "skills/{}/{}".format(a, path),
                "skills/{}/{}".format(b, path))))
    return pairs


def collect_text_files(skills_root):
    """Return (files, skipped): files is a list of (path, normalized_lines);
    skipped is the list of paths that are not decodable text (use case 2.b).
    Unreadable files are internal errors, not skips."""
    files = []
    skipped = []
    for path in sorted(skills_root.rglob("*")):
        if not path.is_file():
            continue
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise LintError("unreadable file {}: {}".format(path, exc))
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            skipped.append(path)
            continue
        files.append((path, normalize(text)))
    return files, skipped


def normalize(text):
    """Sequence of (original line number, stripped text) for lines that
    survive normalization: trimmed, blank and <4-char lines dropped."""
    out = []
    for lineno, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if len(stripped) >= 4:
            out.append((lineno, stripped))
    return out


def longest_common_block(a, b):
    """Longest common run of consecutive normalized lines between a and b.
    Returns (length, index_in_a, index_in_b) or None."""
    if not a or not b:
        return None
    positions = defaultdict(list)
    for i, (_, text) in enumerate(a):
        positions[text].append(i)
    best = None
    for j, (_, text) in enumerate(b):
        for i0 in positions.get(text, ()):
            k = 0
            while (i0 + k < len(a) and j + k < len(b)
                   and a[i0 + k][1] == b[j + k][1]):
                k += 1
            if k and (best is None or k > best[0]):
                best = (k, i0, j)
    return best


def rel(path, repo):
    return path.relative_to(repo).as_posix()


def build_report(candidates, skipped, repo):
    lines = []
    for (path_a, lines_a), (path_b, lines_b), best in candidates:
        length, ia, ib = best
        preview = [lines_a[ia + n][1] for n in range(min(3, length))]
        lines.append("WARNING: possible unregistered shared material")
        lines.append("  {}  lines {}-{}".format(
            rel(path_a, repo), lines_a[ia][0], lines_a[ia + length - 1][0]))
        lines.append("  {}  lines {}-{}".format(
            rel(path_b, repo), lines_b[ib][0], lines_b[ib + length - 1][0]))
        lines.append("  shared block (first {} of {} normalized lines):".format(
            len(preview), length))
        for text in preview:
            lines.append("    | {}".format(text))
        lines.append("  disposition: register via tests/shared-material.json,"
                     " deduplicate by hand, or leave")
    if not candidates:
        lines.append("no unregistered shared-material candidates")
    skipped_note = ("{} non-decodable file(s) skipped: {}".format(
        len(skipped), ", ".join(rel(p, repo) for p in skipped))
        if skipped else "0 non-decodable files skipped")
    lines.append("Summary: {} candidate pair(s); {}.".format(
        len(candidates), skipped_note))
    return "\n".join(lines)


def run(repo):
    """Scan and report; return 0 on completion, raise LintError on internal
    error. Returns (report_text, exit_status)."""
    entries = load_registry(repo)
    files, skipped = collect_text_files(repo / "skills")
    skills_root = repo / "skills"
    # Scope rules 1-3: test files drop out; only cross-skill pairs compare;
    # script-to-script pairs are never candidates.
    scoped = [(path, lines) for path, lines in files
              if not is_test_file(path)]
    registry_pairs = registered_pairs(entries)
    candidates = []
    for (path_a, lines_a), (path_b, lines_b) in itertools.combinations(scoped, 2):
        if skill_of(path_a, skills_root) == skill_of(path_b, skills_root):
            continue
        if is_script_file(path_a) and is_script_file(path_b):
            continue
        pair = frozenset((rel(path_a, repo), rel(path_b, repo)))
        if pair in registry_pairs or pair in EXCLUDED_PAIRS:
            continue
        best = longest_common_block(lines_a, lines_b)
        if best and best[0] >= MIN_COMMON_BLOCK:
            candidates.append(((path_a, lines_a), (path_b, lines_b), best))
    return build_report(candidates, skipped, repo), 0


def main():
    repo = Path(__file__).resolve().parents[1]
    try:
        report, status = run(repo)
    except LintError as exc:
        print("lint_shared_material: internal error: {}".format(exc),
              file=sys.stderr)
        return 2
    print(report)
    return status


if __name__ == "__main__":
    sys.exit(main())