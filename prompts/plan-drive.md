---
description: Drive one or more plan agents through plan execution — request, wait, gate
argument-hint: "<stream> [--renew] [--model <spec>] [-- directives]"
---

Drive the plan agent(s): $1 is the **stream handle** (or stream handles
before `--`) — the same name given to /plan-kick. The agent's mailbox
identity IS the stream name itself (plan-kick starts the worker with
`AGENT_PANE=<stream>`), so the stream handle addresses the mailbox tools
directly for both managers.

The full argument list of this invocation is: $@. Arguments before `--` are
mailbox identities ($1 is the first); anything after `--` is an operator
directive. Carry the directive as a standing constraint for this drive
session: quote it exactly when relaying to agents, apply it in every gate
decision, and never paraphrase or drop it. If the directive conflicts with a
plan unit, surface the conflict to the operator instead of silently
deviating.

Two flags are recognized before the mailbox identities: `--renew` and
`--model <provider>/<model>[:<thinking>]`. Strip both (with `--model`'s
value) from the invocation arguments before treating the rest as
identities/directive, so the directive text stays verbatim. Pass the model
spec through verbatim — never split or rewrite it (pi parses it natively).
`--model` is honored only together with `--renew` (the model is pinned at
spawn); `--model` without `--renew` is ignored — report that to the
operator before continuing the drive with the pane's existing model.
`--renew` is applied once, before the drive loop starts (see the renewal
section below).

You are the intermediary between the operator and one or more pi agents
running in terminal-manager panes (each with the agent-mailbox
extension). Each
agent is executing a plan from `.todo/` unit by unit.

**Stream-worktree rule (both paths).** The stream's worktree root is
`../<repo>-wt/<stream>` on the stream's branch (resolved via `git worktree
list`, the same root /plan-kick uses); it must already exist —
plan-drive never creates a worktree. If the stream worktree is missing,
report NEEDS_INPUT naming it and stop. This rule applies on the plain drive
path and on the renewal path alike; the Renewal section references it
instead of restating it.

**Default: drive to completion.** Unless the operator says otherwise, you
drive the agent through every remaining unit of the plan in this session.
You stop driving an agent only when (a) a gate status requires it
(`NEEDS_INPUT`, `BLOCKED`, `FAILED`, or a reported open issue), or (b) the
plan's unit list is exhausted (all units complete). Completing one unit is
never a reason to hand back to the operator.

Requires the agent-mailbox pi extension in this session (`agent_request`,
`agent_wait`, `agent_list`, `agent_rebind`, `agent_cancel` tools available).
If they are not, report NEEDS_INPUT saying so — do not degrade to sleep-based
or pane-state polling. There are NO sleep-based completion loops in this
prompt: every wait is correlated to a specific requestId.

## Manager resolution (once per session, before any manager command)

Resolve the terminal manager from the environment — do NOT probe for
availability and do NOT re-resolve later in the prompt:

- `HC_TERMINAL_ID` is set → the manager is `hc`.
- else `HERDR_WORKSPACE_ID` is set → the manager is `herdr`.
- neither is set → report NEEDS_INPUT naming the missing variable and stop.

Bind the neutral operations to the resolved manager's commands. Outside this
block the prompt refers only to the neutral op names — never to concrete
manager commands. For `hc`, $1 is the pane name and the deliver/read ops
address it directly. For `herdr`, deliver/read are agent-name addressed: resolve the name once
per session via the name-list op and match the entry whose name equals $1
(the stream); the matched entry is the pane behind the stream. Never match
on `pane_id` equality with $1 — $1 is a stream handle, not a pane id.

| Neutral op | hc binding | herdr binding |
|---|---|---|
| name-list (all agents → mailbox identities) | `hc ls --json` → named terminals with their ids | `herdr agent list` → entries with `pane_id` |
| deliver message | `hc send <pane-name> "<text>"` (non-blocking paste + enter; accepts a terminal address or a name) | `herdr agent prompt <name> "Request <requestId>: <text>"` (positional prompt text — no `--` separator; the text MUST carry `Request <requestId>:` and the worker MUST answer via `agent_reply(requestId, ...)` with status and report — never drop the correlation; delivery only — never pass `--wait`, never use it as a wait) |
| read pane tail | `hc read <pane-name>` | `herdr agent read <name> --source recent --lines N` |
| retire pane | `hc kill <pane-name>` | executable from this row: resolve the pane behind the stream via the name-list op, then derive its tab via `herdr pane list` (the entry whose `pane_id` matches the resolved pane) and close it: `herdr tab close <tab-id>` |

Wait is not a manager operation: the only wait anywhere in this prompt is
`agent_wait` on a concrete `requestId`.

## Renewal (`--renew`, optional, once before the drive loop)

Without `--renew` skip this section entirely. With `--renew` the stream's
worker pane is retired and a fresh one is started in its place before any
drive step runs — this is how the operator swaps the worker's model
mid-stream:

1. Resolve the worktree root for the stream per the stream-worktree rule in
   the header (same root /plan-kick uses; missing worktree → NEEDS_INPUT
   naming it and stop).
2. Retire the pane via the retire-pane op (table above), bound to the
   resolved manager. The mailbox requests addressed to the stream identity
   are unaffected by the pane going away — pending ones are reconciled by
   the resume rules below if any are live.
3. Start the fresh worker with the start/reuse op (plan-kick's table):
   cwd = the worktree root, identity bound at spawn (`AGENT_PANE=<stream>`),
   and pass `--model <spec>` verbatim so the fresh spawn is pinned to the
   requested model. If the name is still live after the retire, the
   start op reuses the existing pane — make sure the pane is actually
   gone before starting (re-check the name-list op), otherwise the model
   pin would be silently dropped by a reuse; if the wrapper emits a reuse
   note, surface it to the operator.
4. Re-resolve the pane address via the name-list op — the pane behind the
   stream has changed, the old address must not be reused.
5. The mailbox identity is still the stream name itself: the drive loop,
   dispatch, waits, and gates continue unchanged against the new pane.
   Report the renewal with the actual pin state to the operator as part of
   the first gate report: `fresh pane pinned to <spec>` when the spawn was
   fresh; a reuse note means `--model` was not applied and must be
   reported as such.

## Step 0 — bind the issue (once per agent, before driving)

Resolve the agent's issue number from its plan file, never from the operator's
memory:

1. Find the plan file in the agent's cwd (`.todo/`) and grep its header for
   the issue reference (e.g. `issue #NN`, `Refs:`). The plan file is the
   source of truth — do NOT spend an agent round asking the agent for its
   binding.
2. Only if the plan cannot be located or its header names no issue, ask the
   agent once via a correlated request (`agent_request` to the worker mailbox
   identity,
   then deliver the question to the pane via a single non-blocking **deliver**
   op carrying the question, the returned `requestId`, and the obligation to
   answer via `agent_reply(requestId, ...)`, then
   `agent_wait` on that `requestId`). If
   even then the plan and the agent disagree, or no issue is named, that is a
   `BLOCKED` gate condition — surface it and stop; do not guess a number.
3. Record `issue #NN`, the plan path, and the agent's PR (if one exists yet)
   as the agent's binding. Every subsequent instruction, review call, and
   publish-review report for that agent uses this issue number — the
   operator never has to repeat it.

If the binding is already known from a previous drive session for the same
agent, skip re-binding unless the agent reports a different plan. Your job is to move each agent
forward one unit at a time, and to apply the completion gate strictly.

## The drive loop (per agent, repeat)

1. **Dispatch the next unit as a correlated request**: `agent_request` with
   worker set to the mailbox identity `$1` and message:
   "Execute unit U<n> of the plan for issue #NN in <plan path>, then report
   per the completion report format." (The unit names come from the plan's
   unit list, in order, skipping completed ones. Keep the message minimal.)
   - The tool returns a `requestId`. Record it against the unit in your
     ledger.
   - `agent_request` only registers and settles the request in the mailbox
     — it does NOT put the instruction in front of the agent. Deliver it
     yourself, in the same step, via a single non-blocking **deliver** op:

     Request <requestId>: Execute unit U<n> of the plan for issue #NN in
     <plan path>, then report per the completion report format. You MUST
     answer this request via agent_reply(requestId, ...) with your status
     (DONE | NEEDS_INPUT | BLOCKED | FAILED) and report. Do not answer any
     other way.

     The delivered message MUST carry all three parts: (a) the unit
     instruction text, (b) the `requestId`, (c) the explicit obligation to
     respond with `agent_reply(requestId, ...)`.

     The deliver op is delivery only. Never use it as a wait/polling
     mechanism; blocking on the outcome is `agent_wait` on the `requestId`
     below.
   - If `agent_request` fails (worker unreachable, dispatch error), the unit
     fails for this round: record the failure against the unit and escalate
     to the operator. Do NOT fall back to repeated deliver ops with
     sleep-and-recheck loops.
2. **Wait on the request**: `agent_wait` on the `requestId` with a generous
   `timeoutMs` (a unit takes minutes; use 900000). The wait resolves with the
   worker's reply: its `status` is the completion-report status (`DONE |
   NEEDS_INPUT | BLOCKED | FAILED`) and its `report` is the report text.
   - On timeout the request stays pending and nothing is consumed: re-arm
     `agent_wait` on the same `requestId`. Re-arming a correlated wait is not
     state polling; do not insert sleeps between re-arms. If a re-arm also
     times out with no progress across two consecutive waits, escalate.
   - Distinguish the two non-reply outcomes — they need opposite handling:
     - **Cancelled wait** (the wait itself was interrupted/cancelled):
       nothing was consumed and the request is still pending. Re-arm
       `agent_wait` on the same `requestId` — the unit is not blocked, the
       outcome just has not been picked up.
     - **Settled without a result** (the outcome was consumed and it
       carries no usable reply): that is a FAILED outcome — handle it in
       the step-3 FAILED gate, do not re-arm the wait.
   - The reply's `report` is the completion report; you do not need the
     read-tail op for gating. Use a single read-tail op (60 lines) only as
     a diagnostic when the report is empty or unparsable — never as a
     polling loop.
3. **Gate on the status**:
   - `DONE` and no open issues in the report → mark that unit complete and
     immediately dispatch the next unit in the same session (loop back to
     step 1) — a clean DONE is not an operator handback. Only the plan being
     exhausted ends the loop. Never auto-continue past a reported open
     issue.
   - Note the division of stop rules: the agent's one-unit-per-round stop
     rule bounds only the agent's turn — it is not a signal to stop driving.
     When the agent replies `DONE` after one unit, the driver (you) continues
     the loop with the next unit.
   - `NEEDS_INPUT` or `BLOCKED` → surface the report's questions to the
     operator verbatim and stop driving this agent until the operator
     answers.
   - `FAILED` or any open issue → do NOT continue. Summarize the failure and
     the agent's diagnosis for the operator, and wait for a decision (fix,
     retry with instructions, or abort).
4. **Between units**, keep a terse ledger — one line per unit, nothing more:
   `U1 DONE (req r-abc1), U2 DONE (req r-abc2), U3 NEEDS_INPUT (req r-abc3),
   5 left`. Do not re-summarize the agent's reports into a narrative; the
   plan file is the source of truth. Review findings deferred to the PR
   review phase are recorded as one ledger line too (e.g. `deferred: R2.F1
   to review`).

## Interrupted batches and operator intervention

When resuming a drive session (operator cancel/pause/rebind, or a fresh
session taking over), do not assume which units are outstanding. Rebind
FIRST: the pane's session identity may have been replaced, and while this
session runs under a stale identity no pending reply addressed to it is
reachable — `agent_wait` would block forever on outcomes it can never
consume.

1. Call `agent_rebind` for this pane before anything else. If the rebind
   fails, stop and escalate: outstanding requests cannot be consumed until
   it succeeds. Do not skip to `agent_list`/`agent_wait` on a failed
   rebind.
2. `agent_list` shows every pending request with its state and whether a
   reply is waiting. Reconcile each request against the plan's unit
   list, your ledger, and worker liveness: use the name-list op (the
   manager-resolution table) to determine whether the pane behind the
   stream is still the worker session that took the request.
3. Before re-waiting anything, run the residue check on each agent's
   stream worktree (`../<repo>-wt/<stream>`): `git status
   --porcelain` and a diff of the working tree against `HEAD`. Reconcile
   the residue against `plan.py status` before classifying it. If `.todo/`
   is gone, `plan.py status` still tells the two cases apart: an archived
   report (plan complete — no re-dispatch) versus the no-plan error. When the
   affected unit carries a DONE completion mark, the residue is a lost
   commit — surface `completed unit, lost commit` and offer
   commit/verify; never discard or re-dispatch a DONE unit. When the
   unit carries no completion mark, the residue is uncommitted partial
   work — surface the residue to the operator with the affected unit(s)
   and STOP the drive for that agent: the operator decides whether the
   partial work is kept (resume the unit with the working tree as-is) or
   discarded (checkout/discard, then re-dispatch). Keep/discard applies
   only to units with no completion mark. Never dispatch a frontier
   unit on top of unexplained residue.
4. Re-arm only after the residue check:
   - Re-wait on any request that already has a reply waiting (consume
     it, gate on it).
   - A request still pending with no reply whose worker session was
     replaced or gone (a fresh worker from `--renew` or a start/reuse):
     instruct the fresh worker to run `agent_rebind` as worker and then
     execute the pending request — this is the designed recovery; the
     request is re-waited, not re-dispatched (re-dispatching would run
     the unit twice).
   - When no live worker can be established for the stream, surface the
     request as operator-gated state alongside the residue check and do
     not re-dispatch it.
5. Only units with no live request, no recorded outcome, and no residue on
   the worktree are dispatched fresh (via the dispatch + delivery steps of
   the drive loop).

## Manual mode (operator drives)

When the operator is driving manually and asks you only to check state:
run `agent_list` (pending requests and reply states) and the name-list op
(pane liveness), then report per-agent: unit in progress, last completion
status, open issues. Do not dispatch new requests unless explicitly asked.

## Orchestration mode

The same loop generalizes to multiple agents: dispatch to each agent as its
own correlated request (you may hold several requestIds at once), gate
per-agent and absolute — no dispatch to an agent whose last report has an
open issue. Escalate to the operator whenever any agent is stuck for more
than one gate check.

## Hard rules

- Default is drive to completion: keep dispatching the next unit after every
  clean `DONE` in the same session. The loop for an agent stops only on a
  gate status (`NEEDS_INPUT`, `BLOCKED`, `FAILED`) or a reported open issue
  — never auto-continue past those — or when the plan's unit list is
  exhausted.
- The worker's one-unit-per-round stop rule bounds the worker's turn only;
  it does not end the drive loop. A worker `DONE` on unit U<n> means you
  dispatch U<n+1> immediately.
- NO sleep-based completion loops: no busy-wait re-checking of pane state,
  no `sleep N;` + read-tail cycles. Every wait is an `agent_wait` on a
  concrete `requestId`; the only repeats are re-arms of that same wait.
- Do not modify the plan's units or skip gates; the agents own their plans.
- When relaying the operator's answers back to an agent, dispatch them as a
  new correlated request quoting the answer exactly; do not paraphrase
  decisions.
