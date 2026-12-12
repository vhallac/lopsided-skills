# 017 — Contract-unit authoring and drift checking belong to plan-work; large-task-slicing stays task-type-agnostic

**Status:** proposed

## Context

Issue #58: when an amendment changes a unit's `output`, nothing forces the
consuming units' `input`/`verify` to follow, so contract drift goes undetected
until end-of-plan review. Closing that gap could be done by editing
large-task-slicing's wording or its script surface, but R4 requires any change
to large-task-slicing's wording to establish a separation of purpose first,
and the mechanical surface (`plan.py`) is shared by both skills.

## Decision

- **Contract units are a development-task shape owned by plan-work.**
  plan-work is the driver that authors unit contracts (`input` / `scope` /
  `output` / `verify`) from stories and designs; large-task-slicing defines
  the neutral slicing machinery (units, trail, amendments) and remains
  task-type-agnostic. Drift-detection procedure text therefore lives in
  plan-work's SKILL.md, not in large-task-slicing's.
- **The checkable surface is mechanical and skill-neutral.** A new
  `plan.py consumers <unit-id> <root>` command enumerates non-terminal units
  (open and blocked; done/cancelled are terminal) whose `input`/`scope`/`output`/`verify`
  text — all `CONTRACT_KEYS` — references another unit's id or label. It is a
  generic query over the plan file — it encodes no task-type knowledge, so
  adding it does not touch large-task-slicing's wording. The planner's
  explicit enumeration of consumers remains the oracle; the command is the
  check, not the oracle.
- **Amendment-time obligation is procedural.** An amendment that touches any
  unit's `output` must run `consumers` and, within the same amendment, either
  replace each consumer's contract via cancel + add-unit or record explicit
  re-confirmation per consumer. This obligation is recorded as required
  behaviour of plan-work's amendment procedure; residual drift stays
  end-of-plan-review territory (R3: no executor runtime cost).

## Consequences

- plan-work carries extra amendment-procedure text; large-task-slicing's
  wording is untouched, satisfying R4 without rewording it.
- `plan.py` gains one read-only command; existing semantics
  (`init`/`add-unit`/`cancel`/`complete`/`archive`, append-only amendments)
  are unchanged, satisfying R5.
- Token-match detection (id/label) is case-sensitive substring containment:
  it can miss semantic references and can also match a token embedded in a
  longer word (false positives), driving spurious amendments of unrelated
  units — both directions accepted: the procedure requires the planner to
  enumerate consumers explicitly, and the command only checks that
  enumeration happened.
- If future evidence shows consumer detection belongs in the slicing
  machinery itself rather than as a generic query, this decision is amended,
  not silently overridden.
