// Prompt-contract tests for the driver surface (issue #70, issue #71).
//
// These tests read the shipped prompt text and pin the claims that the
// field-run verification (unit-004) depends on: manager-neutral steps, the
// hc identity-at-spawn binding, the absence of a manager blocking wait or a
// sleep loop, and the drive-to-completion default.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const promptsDir = join(dirname(fileURLToPath(import.meta.url)), "..", "..", "prompts");
const PROMPT_FILES = ["plan-kick.md", "plan-drive.md"];

function readPrompt(name) {
  return readFileSync(join(promptsDir, name), "utf8");
}

function linesOf(name) {
  return readPrompt(name).split("\n");
}

function resolutionBlock(name) {
  const lines = linesOf(name);
  const start = lines.findIndex((line) => line.startsWith("## Manager resolution"));
  assert.notEqual(start, -1, `${name} carries a manager-resolution block`);
  const end = lines.findIndex((line, index) => index > start && line.startsWith("## "));
  return lines.slice(start, end === -1 ? lines.length : end);
}

const MANAGER_COMMAND =
  /\b(?:hc\s+(?:run|send|read|ls|get|wait)\b|herdr(?:-plan-agent|-drive)\b|herdr\s+(?:agent|tab)\b)/;
const BLOCKING_OR_SLEEP = /--wait\b|\bhc\s+wait\b|\bsleep\s+(?:\d+|N)\b/;

/**
 * claim: driver-prompts-BR-1/BVR-1/test_manager_commands_only_in_resolution_block
 * claim text: no prompt step names a manager-specific command; a concrete
 *   command occurs only in the manager-resolution block
 * scenario: Scenario: manager-agnostic prompts — Given prompts/plan-kick.md
 *   and prompts/plan-drive.md When every line outside the manager-resolution
 *   block is inspected Then no hc or herdr command occurs there And each
 *   manager-specific command occurs only in the resolution table
 */
test("C1: manager-specific commands occur only in the manager-resolution block", () => {
  for (const name of PROMPT_FILES) {
    const lines = linesOf(name);
    const start = lines.findIndex((line) => line.startsWith("## Manager resolution"));
    assert.notEqual(start, -1, `${name} carries a manager-resolution block`);
    const end = lines.findIndex((line, index) => index > start && line.startsWith("## "));
    const outside = [
      ...lines.slice(0, start),
      ...lines.slice(end === -1 ? lines.length : end),
    ];

    for (const line of outside) {
      assert.doesNotMatch(
        line,
        MANAGER_COMMAND,
        `${name} names a manager-specific command outside the resolution block: ${line}`
      );
    }
  }
});

/**
 * claim: driver-prompts-SC-1/1/test_worker_identity_bound_to_stream_at_spawn
 * claim text: the start/reuse operation binds the mailbox identity at spawn
 *   to the stream name for both managers — hc via `--name <stream>` and
 *   `env AGENT_PANE=<stream> MAILBOX_DIR=<mailbox-store>`, herdr via the
 *   `herdr-plan-agent <stream>` wrapper passing `--env AGENT_PANE=<stream>`
 *   on `herdr tab create` — so agent_request addressed to the stream name
 *   reaches a bound session (identity precedence: AGENT_PANE over the
 *   manager's native id)
 * scenario: Scenario: worker binds the mailbox identity to the stream at a
 *   literal spawn — Given the manager-resolution table of plan-kick.md Then
 *   the start/reuse row binds AGENT_PANE=<stream> in both manager columns
 *   And the address-map row resolves the pane address from the stream name
 */
test("C2: the worker gets its mailbox identity from the stream at spawn", () => {
  const block = resolutionBlock("plan-kick.md");
  const startRow = block.find((line) => line.startsWith("| start/reuse worker |"));
  assert.ok(startRow, "plan-kick.md has a start/reuse row");
  const hcStart = startRow.split("|")[2]?.trim() ?? "";
  assert.match(hcStart, /\bhc run\b/);
  assert.match(hcStart, /--name <stream>/);
  assert.match(hcStart, /env AGENT_PANE=<stream> MAILBOX_DIR=<mailbox-store>/);
  const herdrStart = startRow.split("|")[3]?.trim() ?? "";
  assert.match(herdrStart, /herdr-plan-agent <stream>/);
  assert.match(herdrStart, /--env AGENT_PANE=<stream>/);

  const addressRow = block.find((line) => line.startsWith("| address map"));
  assert.ok(addressRow, "plan-kick.md has an address-map row");
  assert.match(addressRow, /\bhc ls --json\b/);
  assert.match(addressRow, /herdr agent get <stream>/);
  assert.match(addressRow, /mailbox identity is the stream itself via AGENT_PANE/);
});

/**
 * claim: driver-prompts-BR-2/BVR-2/test_no_blocking_wait_or_sleep_loop
 * claim text: neither prompt uses a manager blocking wait or a sleep-based
 *   completion loop; the only wait is agent_wait on a concrete requestId
 * scenario: Scenario: request-correlated waits only — Given
 *   prompts/plan-kick.md and prompts/plan-drive.md Then no line invokes
 *   hc wait, sleep N, or --wait as a wait And every mention of those forms
 *   is a prohibition
 */
test("C3: neither prompt carries a manager blocking wait or sleep loop", () => {
  for (const name of PROMPT_FILES) {
    const offending = linesOf(name).filter((line) => BLOCKING_OR_SLEEP.test(line));
    for (const line of offending) {
      assert.match(
        line,
        /\bnever\b|\bnot\b|\bno\b/i,
        `${name} uses a blocking wait or sleep loop without prohibiting it: ${line}`
      );
    }
  }

  const drive = readPrompt("plan-drive.md");
  assert.match(drive, /agent_wait` on a concrete `requestId`/);
  assert.match(drive, /no `sleep N;` \+ read-tail cycles/);
});

/**
 * claim: driver-prompts-SC-2/4/test_drive_to_completion_by_default
 * claim text: plan-drive makes drive-to-completion the default with its stop
 *   conditions in the same session, and scopes the worker's one-unit rule to
 *   the worker's turn
 * scenario: Scenario: drive a plan to completion without an operator
 *   directive — Given prompts/plan-drive.md Then it states the default is
 *   drive to completion with its stop conditions And a clean DONE
 *   immediately dispatches the next unit in the same session And the
 *   worker's one-unit stop rule bounds only the worker's turn
 */
test("C4: plan-drive drives to completion by default", () => {
  const drive = readPrompt("plan-drive.md");

  assert.match(drive, /\*\*Default: drive to completion\.\*\*/);
  assert.match(drive, /gate status requires it\s+\(`NEEDS_INPUT`, `BLOCKED`, `FAILED`, or a reported open issue\)/);
  assert.match(drive, /plan's unit list is exhausted/);
  assert.match(drive, /immediately dispatch the next unit in the same session/);
  assert.match(drive, /a clean DONE is not an operator handback/);
  assert.match(
    drive,
    /one-unit-per-round stop\s+rule bounds only the agent's turn/
  );
  assert.match(drive, /A worker `DONE` on unit U<n> means you\n {2}dispatch U<n\+1> immediately/);
});

/**
 * claim: driver-prompts-plan-kick-directive/test_directive_rendered_not_issue_centric
 * claim text: plan-kick treats everything after the stream name as a
 *   free-form task directive and renders it via ${@:2}, so a non-issue
 *   directive (e.g. `/plan-kick pr-95-review fix the review findings of
 *   pr 95`) reaches the agent verbatim; the issue reference is optional
 *   within the directive. plan-drive renders its full argument list via $@
 *   so operator directives after `--` survive expansion.
 * scenario: Scenario: non-issue directive survives expansion — Given the
 *   invocation `/plan-kick pr-95-review fix the review findings of pr 95`
 *   When the template text is inspected Then the expansion paragraph
 *   references the stream $1 followed by the ${@:2} remainder And no line
 *   still addresses the second argument as an issue ref
 */
test("C5: plan-kick renders the task directive; plan-drive renders directives", () => {
  const kick = readPrompt("plan-kick.md");
  const hint = kick.split("\n").find((l) => l.startsWith("argument-hint:")) ?? "";
  assert.doesNotMatch(hint, /issue-ref/);
  assert.match(hint, /<stream> <task-directive\.\.\.>/);
  assert.match(kick, /stream \$1, task: \$\{@:2\}/);
  assert.doesNotMatch(kick, /issue \$2/);

  const drive = readPrompt("plan-drive.md");
  assert.match(drive, /argument list of this invocation is: \$@/);
  assert.match(drive, /anything after `--` is an operator\s+directive/);
});

/**
 * claim: driver-prompts-plan-kick-model/test_model_flag_rendered_into_start_op
 * claim text: plan-kick accepts an optional --model <provider>/<model>[:<thinking>]
 *   flag, pins it to the worker at spawn, and renders it into the start/reuse
 *   resolution rows; on reuse the flag is ignored and reported, and the flag
 *   is stripped from the task directive expansion.
 * scenario: Scenario: model-pinned worker spawn — Given the invocation
 *   `/plan-kick --model anthropic/claude-opus-4-6:high pr-96-review fix the
 *   findings` When the template text is inspected Then the argument-hint
 *   names the --model flag And the start/reuse rows carry [--model <spec>]
 *   And a reuse-ignored rule is stated
 */
test("C6: plan-kick renders the --model flag into the start/reuse op", () => {
  const kick = readPrompt("plan-kick.md");
  const hint = kick.split("\n").find((l) => l.startsWith("argument-hint:")) ?? "";
  assert.match(hint, /--model <provider>\/<model>\[:<thinking>\]/);
  const block = resolutionBlock("plan-kick.md");
  const startRow = block.find((l) => l.startsWith("| start/reuse worker"));
  assert.ok(startRow, "plan-kick.md has a start/reuse row");
  assert.match(startRow, /pi \[--model <spec>\]/);
  assert.match(startRow, /herdr-plan-agent <stream>/);
  assert.match(startRow, /\[--model <spec>\]/);
  assert.match(kick, /pinned at spawn/);
  assert.match(kick, /reused the flag is ignored/);
  assert.match(kick, /Strip the flag and its value from the invocation\narguments/);
});

/**
 * claim: 104-SC-1/GUAR/test_plan_kick_stream_binding_and_create_if_absent
 * claim text: plan-kick takes $1 as the stream handle, resolves the worktree
 *   at ../<repo>-wt/<stream> via git worktree list, creates it
 *   create-if-absent via the worktree-management create command, and never
 *   spawns the worker outside the worktree root
 * scenario: Scenario: plan-kick stream binding row — Given the plan-kick
 *   prompt file When the binding text is inspected Then $1 is the stream and
 *   the worktree path is resolved/created create-if-absent
 */
test("104-SC-1: plan-kick binds by stream with create-if-absent worktree", () => {
  const kick = readPrompt("plan-kick.md");
  assert.match(kick, /\$1` names the stream/);
  assert.match(kick, /\.\.\/<repo>-wt\/<stream>/);
  assert.match(kick, /`git worktree list`/);
  assert.match(kick, /create it with the worktree-management skill's `create` command/);
  assert.match(kick, /cwd = the worktree root/);
});

/**
 * claim: 104-EXT-9/E1/test_plan_drive_never_creates_a_worktree_reports_needs_input
 * claim text: plan-drive never creates a worktree and reports NEEDS_INPUT
 *   naming the stream worktree when it is missing
 * scenario: Scenario: missing stream worktree — Given the plan-drive prompt
 *   file When the text is inspected Then plan-drive requires the worktree to
 *   already exist and surfaces a missing one as NEEDS_INPUT
 */
test("104-EXT-9: plan-drive never creates a worktree; missing worktree is NEEDS_INPUT", () => {
  const drive = readPrompt("plan-drive.md");
  const renewalIdx = drive.indexOf("## Renewal");
  assert.ok(renewalIdx > 0, "Renewal section exists");
  const header = drive.slice(0, renewalIdx);
  assert.match(
    header,
    /plan-drive never creates a worktree/,
    "the rule is stated on the plain drive path (header/Step 0 region), not only in Renewal"
  );
  assert.match(
    header,
    /report NEEDS_INPUT naming it and stop/,
    "missing stream worktree is surfaced as NEEDS_INPUT on the plain path"
  );
  const renewal = drive.slice(renewalIdx);
  assert.match(
    renewal,
    /stream-worktree rule/,
    "the Renewal section references the header rule instead of restating it"
  );
});

/**
 * claim: 104-EXT-2/E2/test_renew_row_retires_and_restarts_pinned
 * claim text: plan-drive's --renew retires the stream's pane via the
 *   retire-pane op, starts a fresh worker with cwd = the worktree root,
 *   identity bound at spawn (AGENT_PANE=<stream>), and --model <spec> passed
 *   verbatim so the fresh spawn is pinned; the pane address is re-resolved
 *   and the mailbox identity stays the stream name; the retire-pane row is
 *   executable from its own row — for herdr it derives the tab from the
 *   pane via `herdr pane list` (the entry whose `pane_id` matches) and
 *   closes it with `herdr tab close <tab-id>`
 * scenario: Scenario: --renew with model pin — Given the renewal section of
 *   plan-drive.md When the section text is inspected Then it retires the
 *   pane via the retire-pane op And starts the fresh worker pinned to
 *   --model under AGENT_PANE=<stream> And re-resolves the pane address
 */
test("104-EXT-2: --renew retires the pane and restarts pinned to --model", () => {
  const drive = readPrompt("plan-drive.md");
  const section = drive.split(/^## /m).find((s) => s.startsWith("Renewal"));
  assert.ok(section, "plan-drive.md carries a Renewal section");
  assert.match(section, /retire-pane op/);
  assert.match(
    drive,
    /resolve the pane behind the stream via the name-list op, then derive its tab via `herdr pane list` \(the entry whose `pane_id` matches the resolved pane\) and close it: `herdr tab close <tab-id>`/,
    "retire-pane row is executable from its own row: pane-to-tab derivation pinned"
  );
  assert.match(section, /AGENT_PANE=<stream>/);
  assert.match(section, /--model <spec>` verbatim so the fresh spawn is pinned/);
  assert.match(section, /Re-resolve the pane address via the name-list op/);
  assert.match(section, /The mailbox identity is still the stream name itself/);
  assert.match(section, /if the wrapper emits a reuse\n {3}note, surface it to the operator/);
  assert.match(section, /actual pin state/);
  assert.match(section, /a reuse note means `--model` was not applied/);
});

/**
 * claim: 104-EXT-3/E3/test_model_without_renew_is_ignored_and_reported
 * claim text: --model is honored only together with --renew (the model is
 *   pinned at spawn); --model without --renew is ignored and reported to the
 *   operator before the drive continues with the pane's existing model
 * scenario: Scenario: --model without --renew — Given the flag rules of
 *   plan-drive.md When the text is inspected Then the ignored-without-renew
 *   rule is stated with the operator report
 */
test("104-EXT-3: --model without --renew is ignored and reported", () => {
  const drive = readPrompt("plan-drive.md");
  assert.match(
    drive,
    /`--model` is honored only together with `--renew` \(the model is pinned at\nspawn\)/
  );
  assert.match(
    drive,
    /`--model` without `--renew` is ignored — report that to the\noperator before continuing the drive with the pane's existing model/
  );
});

/**
 * claim: 104-EXT-4/E4/test_resume_reconciles_pending_requests
 * claim text: a resumed/fresh drive session rebinds first (agent_rebind,
 *   escalate on failure), reconciles each pending request via agent_list
 *   against the plan, the ledger, and worker liveness (name-list op), runs
 *   the residue check before any re-wait, re-waits live requests instead of
 *   re-dispatching them, instructs a replaced worker's fresh session to run
 *   agent_rebind as worker and execute the pending request, and surfaces
 *   requests with no establishable live worker as operator-gated state
 * scenario: Scenario: resume reconciliation — Given the interrupted batches
 *   section of plan-drive.md When the section text is inspected Then rebind,
 *   liveness reconciliation via agent_list and the name-list op, the
 *   residue-before-re-wait ordering, the rebind-and-execute recovery on a
 *   replaced worker, the operator-gated fallback, and re-wait-over-re-dispatch
 *   are all present
 */
test("104-EXT-4: resume rebinds, reconciles pending requests, re-waits over re-dispatch", () => {
  const drive = readPrompt("plan-drive.md");
  const section = drive
    .split(/^## /m)
    .find((s) => s.startsWith("Interrupted batches"));
  assert.ok(section, "plan-drive.md carries the resume/reconciliation section");
  assert.match(section, /Call `agent_rebind` for this pane before anything else/);
  assert.match(section, /If the rebind\n {3}fails, stop and escalate/);
  assert.match(section, /`agent_list` shows every pending request/);
  assert.match(
    section,
    /Reconcile each request against the plan's unit\n {3}list, your ledger, and worker liveness/,
    "pending requests are reconciled against worker liveness"
  );
  assert.match(
    section,
    /use the name-list op \(the\n {3}manager-resolution table\) to determine whether the pane behind the\n {3}stream is still the worker session that took the request/,
    "liveness is checked via the name-list op"
  );
  const residuePos = section.search(/residue check/);
  const rearmPos = section.search(/Re-arm only after the residue check/);
  assert.ok(residuePos !== -1 && rearmPos > residuePos, "residue check precedes any re-wait");
  assert.match(
    section,
    /instruct the fresh worker to run `agent_rebind` as worker and then\n {5}execute the pending request/,
    "replaced worker recovery: rebind as worker, then execute"
  );
  assert.match(
    section,
    /When no live worker can be established for the stream, surface the\n {5}request as operator-gated state alongside the residue check and do\n {5}not re-dispatch it/,
    "operator-gated fallback when no live worker"
  );
  assert.match(
    section,
    /the\n {5}request is re-waited, not re-dispatched \(re-dispatching would run\n {5}the unit twice\)/,
    "requests are re-waited, not re-dispatched"
  );
});

/**
 * claim: 104-EXT-5/E5/test_residue_check_precedes_fresh_dispatch
 * claim text: a resumed/fresh drive session runs the residue check (git
 *   status --porcelain + diff against HEAD on the stream worktree) and
 *   reconciles the residue against plan.py status before any fresh
 *   dispatch; residue on a DONE-marked unit is classified completed unit,
 *   lost commit (offer commit/verify, never discard or re-dispatch the
 *   DONE unit); residue on a unit with no completion mark is surfaced to
 *   the operator and the drive stops for that agent
 * scenario: Scenario: residue check — Given the interrupted batches section
 *   of plan-drive.md When the section text is inspected Then the residue
 *   check, the mark-reconciliation classification split (lost commit vs
 *   keep/discard on unmarked units), and the no-dispatch-on-residue rule
 *   all appear, with the residue check ordered before fresh dispatch
 */
test("104-EXT-5: residue check runs before fresh dispatch and stops on residue", () => {
  const drive = readPrompt("plan-drive.md");
  const section = drive
    .split(/^## /m)
    .find((s) => s.startsWith("Interrupted batches"));
  assert.ok(section, "plan-drive.md carries the resume/reconciliation section");
  assert.match(section, /run the residue check on each\s+agent's\s+stream worktree/);
  assert.match(section, /`git status\n {3}--porcelain`/);
  assert.match(
    section,
    /surface the residue to the\s+operator with the affected unit\(s\)\s+and STOP the drive for that agent/,
    "crash residue is surfaced and the drive stops for the operator"
  );
  assert.match(section, /Never dispatch a frontier\s+unit on top of unexplained\s+residue/);
  assert.match(
    section,
    /Reconcile\s+the residue against `plan\.py status` before classifying it/,
    "residue classification reconciles against the plan marks"
  );
  assert.match(
    section,
    /the residue is a lost\s+commit — surface `completed unit, lost commit` and offer\s+commit\/verify; never discard or re-dispatch a DONE unit/,
    "DONE-marked unit residue is classified as a lost commit"
  );
  assert.match(
    section,
    /Keep\/discard applies\s+only to units with no completion mark/,
    "keep/discard is restricted to units without a completion mark"
  );
  const residuePos = section.search(/residue check/);
  const freshPos = section.search(/are dispatched fresh/);
  assert.ok(residuePos !== -1 && freshPos > residuePos, "residue check precedes fresh dispatch");
});

/**
 * claim: 104-SC-2/2/test_plan_drive_resolves_pane_by_stream_name
 * claim text: for herdr, plan-drive resolves the pane behind the stream via
 *   the name-list op by matching the entry whose name equals the stream
 *   ($1); pane_id equality with $1 is never used as the match rule
 * scenario: Scenario: name-match pane resolution — Given the
 *   manager-resolution block of plan-drive.md When the herdr addressing
 *   text is inspected Then the name-equality match rule is stated and
 *   pane_id equality with $1 is named as never-the-match-rule
 */
/**
 * claim: 111-SC-1/1/test_herdr_deliver_row_uses_positional_text
 * claim text: the herdr deliver-row op is `herdr agent prompt <name>
 *   "<text>"` — positional prompt text with no `--` separator before the
 *   prompt text — while keeping the delivery-only/no-`--wait` rule
 * scenario: Scenario: herdr deliver row uses positional prompt text — Given
 *   the manager-resolution deliver rows in plan-kick.md and plan-drive.md
 *   When the herdr binding is inspected Then it invokes `herdr agent prompt
 *   <name> "<text>"` without a `--` separator And the prompt text is
 *   delivered to the worker
 */
test("111-SC-1: herdr deliver row uses positional text without a -- separator", () => {
  for (const name of PROMPT_FILES) {
    const row = resolutionBlock(name).find((line) =>
      line.startsWith("| deliver message |")
    );
    assert.ok(row, `${name} has a deliver-message row`);
    const herdrCell = row.split("|")[3]?.trim() ?? "";
    assert.match(herdrCell, /`herdr agent prompt <name> "Request <requestId>: <text>"`/,
      `${name} herdr deliver cell uses positional prompt text carrying the requestId`);
    assert.doesNotMatch(herdrCell, /prompt <name> -- /,
      `${name} herdr deliver cell carries no -- separator before the text`);
    assert.match(herdrCell, /never pass `--wait`/,
      `${name} keeps the delivery-only/no---wait rule`);
  }
});

/**
 * claim: 111-SC-2/2/test_herdr_delivery_carries_request_id
 * claim text: the herdr deliver-row prompt text is `Request <requestId>:
 *   <text>` and the row obliges the worker to answer via
 *   `agent_reply(requestId, ...)` with status and report — the op cannot
 *   silently drop correlation
 * scenario: Scenario: herdr delivery carries the correlated request
 *   identity — Given a correlated agent_request returned a requestId When
 *   the manager delivers the request through the herdr deliver op Then the
 *   delivered text includes `Request <requestId>:` And it requires the
 *   worker to answer via `agent_reply(requestId, ...)` with status and
 *   report
 */
test("111-SC-2: herdr delivery carries requestId and reply obligation", () => {
  for (const name of PROMPT_FILES) {
    const row = resolutionBlock(name).find((line) =>
      line.startsWith("| deliver message |")
    );
    assert.ok(row, `${name} has a deliver-message row`);
    const herdrCell = row.split("|")[3]?.trim() ?? "";
    assert.match(herdrCell, /Request <requestId>: <text>/,
      `${name} herdr deliver cell carries Request <requestId>: in the text`);
    assert.match(herdrCell, /agent_reply\(requestId, \.\.\.\)/,
      `${name} herdr deliver cell obliges agent_reply(requestId, ...)`);
    assert.match(herdrCell, /with status and report/,
      `${name} herdr deliver cell requires status and report in the reply`);
  }
});

test("104-SC-2: herdr pane resolution matches by stream name, never by pane_id", () => {
  const drive = readPrompt("plan-drive.md");
  const block = drive
    .split(/^## /m)
    .find((s) => s.startsWith("Manager resolution"));
  assert.ok(block, "plan-drive.md carries the manager-resolution block");
  assert.match(
    block,
    /match the entry whose name equals \$1\n\(the stream\)/,
    "the name-match rule is stated in the resolution block"
  );
  assert.match(
    block,
    /Never match\non `pane_id` equality with \$1/,
    "pane_id equality with $1 is named as never the match rule"
  );
});
