# 019 — Shared material between skills is registered and drift-guarded

**Status:** accepted (amended 2026-12-20, amended 2026-12-23)

**Amendment (2026-12-23):** corrected stale authority references: decision
018 governs script self-containment and relative paths; decision 017 is cited
only for contract-authoring and drift-checking lineage.

## Context

Issue #123: some material is genuinely shared between skills — a script
carried by two skills (`scripts/rounds.py` in `publish-review` and
`review-change`), a markdown fragment that must stay verbatim-identical
across carriers, or a pointer-style reference to another skill. Decision
018 established self-containment for scripts: each carrier ships its own
copy, duplication accepted, an ad-hoc lint compared the `test_rounds.py`
copies. That guarded exactly one known case. Nothing recorded which other
items were shared intentionally, what counted as shared material, or how
a future copy had to stay honest. The inventory of existing shared material
(and the issue's duplicates/references findings) needed one place that
names every such item and its disposition.

## Decision

- **Duplication stays the mechanism.** Material shared between skills is
  duplicated into each carrier; carriers never cross-reference each other's
  copies. A dedicated shared *reference* skill (a skill whose only purpose
  is to hold common text) is declined: it would make every consumer depend
  on a third skill and violate the very self-containment 018 protects.
  Light references to other skills remain allowed (AGENTS.md).
- **An external registry names the shared material.**
  `tests/shared-material.json` lists each shared item with an id, kind,
  path, carrier list, and note; for fragment entries an optional `path`
  names the carrier file holding the heading (default `SKILL.md`). The
  registry lives outside `skills/`: it
  has exactly one consumer, the drift test; no skill loads anything from
  it, so installed skill copies behave identically.
  Amendment (issue #125, 2026-12-20): single-carrier edge call — no
  registry entry is owed while `duplicate_check.py` has one carrier
  (`review-change`); a second consumer triggers a registry entry, and a
  carrier outside `skills/` requires a new decision rather than an entry.
- **A drift test enforces it.** `python3 tests/test_shared_material.py`
  checks completeness (every named carrier exists and carries the item)
  and identity (bytes equal for file entries; verbatim heading bodies for
  fragment entries), and fails loudly on malformed entries. This is a hard
  gate: this repo has no CI workflow, the command itself is the gate.
- **The kinds are exhaustive.** Each entry is `reference`, `script`, or
  `fragment`. Introducing a fourth kind requires a new decision.
- **Extends 017, supersedes nothing.** 017's contract-authoring and
  drift-checking approach applies unchanged. 018's self-containment and
  no-cross-skill-references rationale is tightened: a reference between
  skills states a dependency, nothing else; its script-specific rule
  generalizes: *all* shared material is duplicated into each carrier, not
  just scripts. Affected decisions: 007 (skill-file shape — the fragments
  and pointers stay inside ordinary instruction files), 010 (claim-record
  location — `scripts/test_rounds.py` is deliberately unregistered because
  its claim block is scoped per skill and committed claim ids are stable),
  017 (extended as above), and 018 (self-containment authority).

## Consequences

- `tests/shared-material.json` holds exactly one entry at merge time
  (`rounds-script`, issue #123 acceptance condition); the inventoried
  remaining items are pointers or excluded, recorded in the work story's
  findings rather than in skill files.
- The former ad-hoc `test_rounds.py` copy guard in
  `tests/test_skill_script_paths.py` keeps only the modulo-claim-block
  comparison; generic file-identity checking moved into the registry test.
- New shared material is admitted by adding a registry entry, not by
  duplicating silently; drift outside a claim block is caught by the test
  at commit time.