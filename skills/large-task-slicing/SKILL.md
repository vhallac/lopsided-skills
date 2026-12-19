---
name: large-task-slicing
description: Break large or long-horizon tasks into externally tracked, bite-sized work units with verification gates. Use when a task spans many files/items, has more than four meaningful steps, may exceed context, or the user asks to work one-by-one, maintain a TODO, avoid free-reign execution, or amend a live plan.
---

# Large Task Slicing

Use this skill when a task is too large to trust to conversational memory alone.
The goal is to turn a long-horizon task into a small, externally tracked loop:
define state, do one unit, verify, update state, stop or continue only under
the agreed bounds.

All plan state lives in `.todo/` at the project root. Three plan files, one
plan, no exceptions, plus a non-hidden guard file. `task_plan.md` is strictly
owned by a script (`plan.py`); `findings.md` and `progress.md` are free-form
notes.

Paths like `scripts/plan.py` are relative to the directory containing this SKILL.md. Use the absolute path in every command; do not rely on the current directory or a shell variable.

## Working root

Everything is root-relative (`plan.py init <root>`). The root is the plan's
workspace from birth: under plan-work's step 1.5 this is a worktree created
via the worktree-management skill, and all paths, gates, and archives resolve
inside it. In a linked worktree, `.git` is a file pointing at the common
gitdir — `plan.py` handles this (excludes are written to the common gitdir).

## When to Use

Activate this skill when ANY of these are true:

- The task has more than 4 meaningful steps.
- The task spans many files, services, reports, records, errors, stories, endpoints, or commits.
- The task involves classification, extraction, conversion, repair, or review over a corpus.
- The task may exceed the current context window.
- The user says: "one by one", "bite sized", "TODO", "remaining", "work through this", "long horizon", "continue where we left off", "do not have free reign", or similar.

Skip this skill for a single-file edit, a direct factual answer, or a task
with an obvious one-command solution — unless the user explicitly asks for
tracked incremental progress.

---

## Plan Files

### `task_plan.md` — The Plan (script-owned, strict)

The plan is the only strict file. It is written and mutated **only through
`plan.py`** — never by hand. It holds a guard frontmatter block followed by
three fixed sections:

```markdown
---
guard: |
  STOP — READ BEFORE TOUCHING ANYTHING
  This plan is managed by the **large-task-slicing** skill. ...
---
# [Task name]

## Goal memory
- Final artefacts: ...
- Source inputs: ...
- Quality expectations: ...
- Must not lose: ...

## Bounds
- Work unit: ...
- Stop rule: ...
- Verification per unit: ...

## Work units
- [ ] unit-001 — short label
  - input: <named files/notes the unit starts from>
  - scope: <the change; the scope lock's must-not-change applies>
  - output: <what exists after>
  - verify: <one command>
```

Goal memory and Bounds are set once at plan creation and do not change. Each
work unit is a **contract** — `input` / `scope` / `output` / `verify` — so a
fresh session can execute it without re-deriving context. A unit bound to a
plan-work **flow** (see plan-work's "Extra information") reads that flow as
part of its inputs; the plan's **assumptions** are held as
entitlement-without-re-verification — if execution contradicts one, record a
finding and amend through the normal amendment path, never a silent workaround.
The `verify` field is
the unit's verification command.

Unit state lives in the checkbox, derived from the unit's **event trail** —
appended `added` / `done` / `blocked` / `cancelled` sub-lines carrying a
timestamp and, for `done`, the verbatim evidence. A unit's text is never
rewritten once written; changing intent is only ever `cancel` + `add-unit`
(see Plan Amendments). This is the provenance trail: it records what was
intended, what happened, and why it changed.

Checkbox states:

| Marker | State | Meaning |
|--------|-------|---------|
| `[ ]` | open | pending |
| `[x]` | done | verified with evidence |
| `[!]` | blocked | a failure is classified and logged |
| `[-]` | cancelled | abandoned with a reason, text preserved |

### `findings.md` — Research & Decisions (free-form)

Every non-obvious discovery, design decision, dead end, or error goes here.
This is the institutional memory of the task — what you learned and why you
chose each path. Append only; do not rewrite history. Hand-edit freely.

```markdown
# Findings: [Task name]

## YYYY-MM-DD
- **Tried:** ... → **Result:** ...
- **Decision:** ... because ...
- **Error:** ... (do not retry without a different approach)
```

Log every error or dead end with enough detail that a future attempt won't
repeat it. After every 2 operations that produce new information, save findings.

### `progress.md` — Session Log (free-form)

A per-turn log of what was done. One entry per execution loop iteration.
Hand-edit freely. Include the verification command output verbatim here — this
is where the full multi-line output lives when the plan's `done` event carries
only the anchor evidence.

~~~markdown
# Progress: [Task name]

## YYYY-MM-DD

### Unit: unit-001 — short label
- **Action:** ...
- **Verification:**
  ```text
  [command]
  [output]
  ```
- **State after:** unit-001 checked, N remaining
~~~

Update after every unit — do not batch multiple units into one entry.

### `READ-ME-FIRST-use-skill-large-task-slicing.md` — Guard (script-owned)

A non-hidden tripwire file, mirroring the zettelkasten store's guard. Its
imperative name appears in every `.todo/` listing and its body instructs a
reader to load this skill and never hand-edit `task_plan.md`. `plan.py init`
creates it, every mutating `plan.py` command recreates it if it is deleted or
altered, and the same note also rides at the top of `task_plan.md` as YAML
frontmatter (`guard: |`) so an agent that reads only the plan still sees it.
Treat it as immutable — never edit or delete it yourself.

---

## The `plan.py` Tool

The LLM decides a unit's label, contract, and when to verify it. `plan.py` owns
every mechanical mutation: unit IDs, placement, checkbox state, the event trail,
and validation. There is deliberately **no edit/rewrite/reorder command** — so
"no modify" is not a rule you must remember, it is a property of the tool
surface.

**Using `plan.py` is non-negotiable.** Do not hand-edit `task_plan.md`. If
`plan.py` cannot be found or run, HALT the plan work and report the problem to
the user instead of hand-editing. `findings.md` and `progress.md` are the
exceptions — they stay free-form and hand-edited.

Every mutating command verifies the plan against a tamper ticket
(`.todo/.plan-state`) before writing, then refreshes the ticket. Hand edits to
`task_plan.md` are therefore detected and refused. The script lives at
`scripts/plan.py` — relative to this SKILL.md; never guess a fixed absolute path.

Commands:

| Command | Semantics |
|---|---|
| `init <root> --name <t> --goal\|--goal-file <g> --bounds\|--bounds-file <b>` `[--allow-main]` | Create `.todo/`, the plan skeleton (guard frontmatter / Goal memory / Bounds / empty Work units), the guard file, `findings.md`, `progress.md`, and the ticket. Refuses if a plan already exists. Refuses `init` in the main checkout or on the default branch unless `--allow-main` is passed (escape hatch for standalone use outside a worktree). Any `--*-file` flag accepts `-` to read its text from stdin; the inline form treats `-` as literal text. |
| `add-unit <root> --label --input --scope --output --verify [--after <id\|frontier>]` `[--falsify <kind>[: <label>:] <text>]...` | Add a contract unit. New ID (`unit-NNN`, never reused/renumbered), placed at the tail by default, or after `<id>`, or after `frontier` (first open unit). `--falsify` is repeatable and declares falsifiers: kinds are `mutation`, `input`, and `none`. `mutation` and `input` entries require `label: expected failure`; `none:` is a reason record and needs no outcome. |
| `complete <unit> <root> --evidence "<verbatim output>"` `[--falsify-outcome "<label>: <observed failure>"]...` | Mark done **and** record the evidence. Refuses without evidence and refuses an already done or cancelled unit. `--falsify-outcome` is repeatable: one outcome per declared mutation/input falsifier of the unit. Completing the last open unit archives the plan automatically and reports the archive path. |
| `block <unit> <root> --kind <code\|test\|mechanical\|requirement> --reason <why>` | Mark blocked with a failure classification. |
| `cancel <unit> <root> --reason <why>` | Abandon an unfinished unit. Text preserved; reason appended. Refuses a done unit. |
| `status <root>` | The projection to read each loop: current unit + contract, and open/done/blocked/cancelled buckets. |
| `history <root>` | The provenance trail — every event with its timestamp. Works on the archived plan too (after archiving, reports the archive path first). |
| `consumers <unit> <root>` | Read-only query: non-terminal (open or blocked) units whose contract text references the named unit's id or label. Nonzero exit with guidance when none found. Used by procedural amendment checks, not by executor code. |
| `archive <root>` | Archive and remove `.todo/`. Refuses unless every unit is done or cancelled. |
| `validate <root>` | Check plan structure and report the ticket state. Works on the archived plan too. |
| `re-ticket <root>` | Repair: re-bless the current plan as the ticketed state. |

### Operation: Repair a refused command

If a command fails with "the plan file was modified outside plan.py", the plan
was hand-edited. Do not recreate `.plan-state` yourself:

1. Run `python3 scripts/plan.py validate <project-root>`.
2. If the hand edit should be discarded, undo it so the plan matches the last
   `plan.py` state (the event trail in `history` shows what the plan should
   read), then redo the intended change through `add-unit` / `complete` /
   `block` / `cancel`.
3. If the hand edit is correct and `validate` passes, run
   `plan.py re-ticket <project-root>` to re-bless it. **STOP and confirm with
   the user before re-ticketing** — re-ticket blesses whatever is there, so
   never use it to paper over a mess. `validate` refuses a plan whose guard
   frontmatter was stripped, so re-ticket cannot bless that removal.
4. Never delete or rewrite `.todo/.plan-state` by hand; the only writer is `plan.py`.

### Operation: Atomic commits per unit

Each unit is committed exactly once, and the commit is written **after** the
`plan.py complete` mark (the mark is part of the unit's work, so it must land
in the same commit when `.todo/` is tracked). A dirty worktree between units
means work not at its commit boundary — a partial unit or a
completed-but-uncommitted unit. If anything is left uncommitted at the start
of the next frontier dispatch, reconcile the residue against the plan marks
before dispatching the next unit: a unit carrying a DONE completion mark is
a lost commit — offer commit/verify, never discard or re-dispatch it;
keep/discard applies only to units with no completion mark. The commit must not contradict
the unit's recorded evidence: whatever the verify step produced is what the
commit contains.

---

## Single Plan Enforcement

At most one plan exists at any time. The three plan files in `.todo/` are the
plan (the guard file rides alongside them).

When this skill activates:

1. Check if `.todo/task_plan.md` exists.
2. **Exists → resume.** Run `plan.py status <root>` and read `findings.md`.
   Report: "Resuming plan — N units remaining." Do not create a new plan.
   If `.todo/` is absent, `plan.py status` still distinguishes outcomes: an
   archived-plan report means the plan is complete — do not create a new
   plan without the user's say-so; a no-plan error means there never was
   one here — proceed to Required First Move.
3. **Does not exist → new plan.** Proceed to Required First Move.
4. **User wants to abandon the current plan →** archive it first (see Plan
   Cleanup), then create a new one.

> **Gate:** Do not create a second plan alongside an existing one. `plan.py init`
> refuses if `.todo/task_plan.md` already exists. Resume it or get explicit user
> consent to replace it (archive first).

---

## Key Rules

1. **Never repeat a failure.** If a unit fails, log the error in `findings.md` and mark the unit blocked (`plan.py block --kind ... --reason ...`). Do not retry the same approach. Change the approach or skip the unit with a reason.

2. **Diagnose before fixing.** Classify each failure as `code`, `test`, `mechanical`, or `requirement` (the `block --kind` taxonomy), then fix that source. Never weaken a test merely to pass; a changed expectation needs an anchor.

3. **Log all errors.** Every unexpected result, failed verification, or tool error goes into `findings.md` immediately — before moving on.

4. **Save findings after every 2 operations.** "Operations" means tool calls that produce new information (reads, searches, test runs, builds). Prevents losing research context if the session ends unexpectedly.

5. **Verification is external, and evidence is mandatory.** A unit is not done until a shell command confirms it and the output is recorded (`plan.py complete --evidence`). `complete` refuses without evidence. When verification is inspection-only, still pass `--evidence`, labelled honestly as a weak check — never dress up inspection as command evidence. When the unit declares falsifiers, the evidence additionally records one outcome per declared mutation/input falsifier — `label: observed failure` — proving the verify could fail, not just that it passed. A `none:` declaration needs no outcome: the declaration line itself is the reason record.

6. **The tracker is the source of truth.** `plan.py status` reports what is done and what is current — regardless of what chat memory claims. If a unit is unchecked, it is not done.

7. **Never hand-edit `task_plan.md`.** All plan changes go through `plan.py`. This is what makes "no modify" and provenance mechanical rather than a discipline rule.

---

## Required First Move (New Plan)

Before creating a plan for a newly activated task:

1. Restate the original goal in 2-4 bullets (→ Goal memory).
2. Define the smallest useful work unit and its contract (input / scope / output / verify).
3. Define verification for one unit.
4. State the stop rule (→ Bounds).
5. If the user has not already consented to this decomposition, ask for approval before creating the plan.

Output:

```markdown
## Large-task slicing plan

Goal memory:
- ...

Work unit:
- ... (input / scope / output / verify)

Verification per unit:
- ...

Stop rule:
- ...

The plan will be created with `plan.py` (3 files: task_plan.md, findings.md, progress.md).
```

> **Gate:** Do not run `plan.py init` until the work unit, verification, and
> stop rule are explicit AND the user has consented (or already consented to
> the decomposition). When the **plan-work** skill is driving, plan-work's
> review gate replaces this pre-`init` consent — build the plan, present it,
> and stop at plan-work's gate. The consent step here applies only when
> large-task-slicing is used on its own.

After consent, build the plan through the script — never by hand:

```sh
python3 scripts/plan.py init <project-root> \
  --name "<task>" --goal-file <goal.md> --bounds-file <bounds.md>
```

In a worktree workspace this just works. When running standalone outside a
worktree (main checkout, default branch), `init` refuses — pass `--allow-main`
to override deliberately.

Any `--*-file` flag (goal and bounds) accepts `-` to
read its text from stdin (e.g. piped text); the inline form treats `-` as
literal text.

```sh
python3 scripts/plan.py add-unit <project-root> \
  --label "<label>" --input "<input>" --scope "<scope>" \
  --output "<output>" --verify "<verify>"
```

Repeat `add-unit` for each planned unit (they append at the tail in order).

---

## Work Unit Selection

Pick the smallest unit that produces meaningful, verifiable progress.

- **Corpus review:** one document section, one record, one report error group, or one category instance.
- **Code repair:** one failing test, one diagnostic, one compiler error cluster, or one file-local bug.
- **Documentation:** one heading, one use case, one endpoint, one diagram, or one page section.
- **Git cleanup:** one logical changeset, not the whole repository.

If a candidate unit cannot be verified independently, split it smaller or
define a better verification command before proceeding. Each unit's `verify`
must be a single command.

---

## Execution Loop

For every unit:

1. **Read the plan.** Run `plan.py status <root>` and confirm the current unit and its contract. Skim `findings.md` for relevant past attempts or decisions.
2. **Gather context.** Read only the source context needed for that unit.
3. **Apply the change.** Smallest change that completes the unit.
4. **Verify and record.** Run the unit's `verify` command.
   - Pass → if the unit declares falsifiers, run each one before completing: apply the falsifier, re-run the verify command, and confirm it fails with the *named* failure — not just any failure (an unexpected failure means your mental model is wrong; investigate before completing). Then restore the working tree and confirm the diff contains only the unit's real changes (`git status --short` / `git diff` — no falsifier residue). Record one outcome per declared mutation/input falsifier in the evidence (label → observed failure); a `none:` declaration needs no recorded outcome.
   - Pass with falsifiers run and outcomes recorded → `plan.py complete <unit> <root> --evidence "<verbatim output>"` (marks done and records evidence).
   - Fail → classify the failure (`code|test|mechanical|requirement`). If it is `test`-kind and traces to artifacts this unit itself emitted (its fixtures, expectations, or setup), fix them and re-run verify before blocking. Otherwise log the error in `findings.md`, `plan.py block <unit> <root> --kind <kind> --reason "<why>"`, and stop (error mode). Fixing and re-running verify is not "repeating a failure".
5. **Log progress.** Append to `progress.md` with action, verification output, and new state.
6. **Save findings.** If 2+ operations produced new information, append to `findings.md`.
7. **Amend if needed.** If new knowledge invalidates upcoming work, amend the plan (see Plan Amendments) at this unit boundary.
8. **Stop or continue.** Stop if the stop rule is reached; otherwise continue only if the agreed loop permits.

> **Gate:** Update the plan through `plan.py` after each completed, skipped, or
> blocked unit. Do not rely on chat memory. The plan file is the only source of
> truth for progress.

### Verification Commands

Prefer objective, repeatable commands (they become the unit's `verify`):

- File exists: `test -f path && wc -l path`
- Content exists: `grep -n "anchor-or-label" path`
- Count remaining items: `plan.py status <root> | grep "Remaining open"`
- Git state: `git status --short`
- Gates: if the project has a `gates.yaml` manifest (written by the
  commit-gate-wiring skill), take unit, commit, extra gates, and the
  diff-coverage floor (when present) from it verbatim — do not re-derive or
  guess project-specific checks
- Anchor checks: invariant script, golden diff, canary run (project-specific
  when no manifest declares them)
- Tests/build: project-specific test command

---

## Plan Amendments

Plans rarely survive intact. When new knowledge gathered mid-run invalidates
upcoming work, amend the plan — do **not** rewrite it. There is no `modify`
command on purpose: provenance is preserved by only ever appending.

An amendment is **one `cancel` + one `add-unit`**:

1. **Cancel** the now-wrong unit:
   `plan.py cancel <unit> <root> --reason "<why it died>"` — the original text
   stays visible forever with the reason appended.
2. **Add** the replacement right after the current step:
   `plan.py add-unit <root> --label ... --after frontier` — a fresh ID placed
   at the frontier, never renumbering existing units.

The trail then reads: here is what was intended, here is why it died, here is
what replaced it. Position and identity are independent — a new unit gets a new
ID but takes the execution slot you choose with `--after`.

**Amend autonomously, report at the boundary.** Make the amendment at a unit
boundary and continue; surface it in the next report ("Amended: cancelled
unit-005 because ..., added unit-009 after unit-004") so the user can accept or
further revise. Under the cautious stop rule (or the error stop rule), the
amendment ends the round with a report instead of continuing.

---

## Stop Rules

Choose one stop rule before execution starts:

- **Default cautious mode:** process exactly 1 unit, verify, update tracker, then stop.
- **Batch mode:** process at most N units, then stop and report.
- **Time-box mode:** work until the time limit, but finish the current unit before stopping if safe.
- **Error mode:** stop immediately when a unit is blocked, ambiguous, or verification fails. Do not skip to the next unit — the plan may need revision.

If the user says "one by one" or "you do not have free reign", use default
cautious mode unless they explicitly authorize a batch size. If context is
running low, stop after updating the tracker with the next unit and current
state.

---

## Plan Cleanup

Resolving the last open unit with `plan.py complete` archives the plan
automatically: it writes `.todo-<timestamp>.tar.gz` into the main worktree's
`.todo-archive/` directory, removes `.todo/`, and reports the archive path as
part of the `complete` output. Nothing is written under `.git/`; outside a git
repository the archive falls back to `<project-root>/.todo-archive/`. Completion is enforced mechanically, not by remembering to clean up.

If the user explicitly asks to keep `.todo/` for reference, run
`plan.py complete <unit> <project-root> --evidence ... --no-archive`: the unit
completes but the automatic archive is skipped (the archive cannot be undone).
`plan.py archive <project-root>` remains available as a manual command, and to
abort a plan with user consent — do not silently delete findings.

The archive stays as a local record — it is not committed. `status`, `history`,
and `validate` keep working after archiving: they read the archived plan for
the workspace that owns the archive.

---

## Reporting Format

After each bounded run:

~~~markdown
## Progress update

Completed:
- ...

Verification:
```text
[command]
[relevant output]
```

Amended: (since the last report)
- cancelled unit-NNN — ... → added unit-MMM after unit-PPP — ...
  or "none"

Plan:
- Remaining open: N

Next unit:
- ... (unit id, label, verify)

Blocked / uncertain:
- ... or "none"

Status: DONE|NEEDS_INPUT|BLOCKED|FAILED

Open Issues:
- ... or "none"
~~~

Exactly one of the four status values above — never the literal placeholder
text "Status: DONE|NEEDS_INPUT|BLOCKED|FAILED" copied verbatim.

### Completion Criteria

Do not claim the overall task is complete until:

- [ ] Every unit in the plan is done or cancelled (no open or blocked units)
- [ ] Any estimate-vs-actual deviation was noted in `findings.md` **before the
      tail unit completed** (completing the last unit archives and removes
      `.todo/`, so anything that must be recorded there happens in an earlier
      unit)
- [ ] `.todo/` is gone (the final `plan.py complete` archived it automatically)
- [ ] The archive file exists in the main worktree's `.todo-archive/`

---

## Cross-Round Continuity

This skill cannot automatically re-inject the plan into every new round — that
requires platform-level hooks. Instead:

- **Within a session:** The execution loop (step 1: `plan.py status`) ensures the
  plan state is re-read every iteration.
- **Across rounds:** If a working-memory tool is available (e.g.
  `mini_mem__add`), store a reference to the active `.todo/` plan. The next
  round's context will include the working memory slot.
- **Manual resume:** If the LLM has no context of the plan, the user can say
  "continue the plan in .todo/" and the skill's single-plan enforcement will
  pick it up via `plan.py status`.

The `.todo/` directory on disk is the durable source of truth. Any round can
resume it with `plan.py status <root>` plus reading `findings.md`. After
archival, the same `status` command reports the archived plan and
`Remaining open: 0` for the workspace that owns the archive.
