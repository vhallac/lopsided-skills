# 016 — The agent-mailbox pi extension shells out to the mailbox CLI and keeps its own state namespaced away from the store

**Status:** accepted (amended 2026-11-14); amended (by 020) on 2026-12-23; amended (by 021) on 2026-12-31

## Context

Issue #42 turned the mailbox CLI (#41) into pi tools. Two structural choices
had to be made during execution: how the extension reaches the CLI, and where
extension-only state (the pane → session identity bindings) lives.

## Decision

- **Subprocess, not reimplementation, with the list-only exception in 021.**
  Every tool (`agent_request`, `agent_wait`, `agent_reply`, `agent_rebind`,
  `agent_list`, `agent_pause`, `agent_resume`, `agent_cancel`) shells out to
  `mailbox` (decision 011's bin) for non-list commands and maps its exit
  vocabulary (0/2/3/4, plus watch-only 5 under amendment 020) onto tool errors.
  List enumeration in delivery, settle, rebind, recovery, and `agent_list` uses
  decision 021's shared in-process operation; every non-list mailbox command
  and per-record flow remains subprocess-based. The existing mailbox CLI
  surface remains the integration boundary for those flows; decision 020 adds
  only the internal watch command, with no non-list in-process store
  reimplementation.
- **Identity bindings live at `<MAILBOX_DIR>/ext/session-identities.json`.**
  The namespace subdirectory keeps extension state out of the store root, so
  the CLI never sees it as request state. Pane name source is `AGENT_PANE`;
  a pane without it is anonymous and cannot dispatch or reply (fail-fast).
  Amendment (issue #43 / #67): the source is `AGENT_PANE || HERDR_PANE_ID`
  (empty string counts as unset) so herdr panes — which set only
  `HERDR_PANE_ID` — are no longer anonymous.
  Amendment (issue #77, 2026-11-14): the precedence extends to
  `AGENT_PANE || HERDR_PANE_ID || HC_TERMINAL_ID` (empty string counts as
  unset) so a root pane in the herdr-app / hc desktop client — which sets
  only `HC_TERMINAL_ID` — can bind its own identity, matching the manager
  resolution the driver prompts already use.
- **Blocking waits are extension-internal.** `agent_wait` is the initial-`show`,
  one-watcher, final-`show` sequence specified by amendment 020 — never an LLM
  round or recurring spawn-polling — and consumes via `mailbox consume`,
  inheriting exactly-once (decision 012 error handling and 013 locking
  unchanged).
- **Failed dispatch self-cancels.** A dispatch failure after a successful
  register triggers `mailbox cancel` (decision 014: cancel is terminal) so no
  half-dispatched register survives.

## Consequences

- Decisions 011–014 hold unchanged; the extension adds no mailbox semantics
  of its own.
- Delivery timing (follow-up rounds attributed to the worker via custom
  messages, no mid-run steering) is extension behavior layered on top; the
  mailbox stays pull-only per decision 011.
- A future mailbox implementation in-process must keep the exit vocabulary
  and store layout, or this decision must be revisited.

## Amendment by 020 (issue #144, 2026-12-23)

amended (by 020): `agent_wait` replaces its former bounded `mailbox show`
design with an initial `show`, one internal `mailbox watch` child for the
remaining deadline, and a final `show` before the existing consume/error path.
The subprocess CLI boundary, namespaced extension state, and decisions 011,
013, and 014 remain unchanged; see decision 020 for watch exit 5 and abort
semantics.

## Amendment by 021 (issue #150, 2026-12-31)

Amended (by 021): list enumeration is the sole exception to the extension's
subprocess rule. Delivery, settle, rebind, recovery, and `agent_list` call
the shared `mailbox/lib/list.mjs` operation in process with a caller-resolved
directory, while every non-list mailbox command remains subprocess-based. The
CLI remains the public list adapter. See decision 021 for the structured
result, configuration, warning, and error boundaries.

This amendment does not change decisions 011–014 or 020, the
namespaced extension state, identity binding, failed-dispatch cancellation,
or any watch timeout/abort/consume semantics. Operator acceptance clears
implementation under this amendment.
