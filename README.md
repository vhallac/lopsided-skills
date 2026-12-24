# lopsided-skills

A set of agent skills that are highly opinionated, with a dash of NIH thrown in
for fun and profit. They are written in the open
[Agent Skills](https://skills.sh) format (`SKILL.md` with frontmatter), so any
coding agent that reads that format — pi, OpenCode, Claude Code, Codex, Cursor
and friends — can consume them as-is.

All skills here are **GPL-3.0**. See [LICENSE](LICENSE).

## The skills

| Skill | What it does |
|---|---|
| [`plan-work`](skills/plan-work/) | Prepares a controlled code change with strict scope before any implementation — a feature from a groomed story and spec, a bug fix from a bug report, or remediation of review findings. Estimates size first: small changes are solved directly, everything else becomes a right-sized, review-gated plan committed to `.todo`. |
| [`large-task-slicing`](skills/large-task-slicing/) | Breaks large or long-horizon tasks into externally tracked, bite-sized work units with verification gates. One unit at a time, state kept outside the agent's context, so work survives round boundaries and context loss. Includes a `plan.py` state helper. |
| [`commit-gate-wiring`](skills/commit-gate-wiring/) | Installs declared verification gates into a project that has automated tests — a unit gate, a pre-commit "no new red vs base" gate, promoted invariant/golden-diff/canary checks, and an optional diff-coverage floor. Writes a gates manifest consumed by `plan-work`, `large-task-slicing`, and `review-change`. Refuses when the project has no automated tests yet. |
| [`zettelkasten-notetaking`](skills/zettelkasten-notetaking/) | Maintains a zettelkasten-style running-notes store for a project: two files, small greppable cards, append-and-place only, with typed link discovery, structural validation, and a `store.py` helper for validation and tooling. Activated by a `.notes/zettel-index.md` signature file. |
| [`review-change`](skills/review-change/) | Read-only review of a merge/pull request, a work item, or both, against code, evidence, contracts and design decisions. Tries to falsify the work's claims and grades findings by a fixed severity and verdict scheme; writes a report file. In the first review, every new claim must map to a test or scenario — an unmapped claim blocks the verdict until a test is added or the operator grants a one-time waiver (later reviews flag changes under `coverage: review-only` claims). |
| [`use-case-writing`](skills/use-case-writing/) | Alistair Cockburn use-case format — structure, tree model, extension numbering, result binding, and natural language patterns. |
| [`story-writing`](skills/story-writing/) | Project-specific enrichment of use-case-writing for implementation stories and design documents. Covers delegation syntax, variable styling, and JIRA/Confluence formatting. |
| [`story-grooming`](skills/story-grooming/) | Grooms issues (epics/stories/tasks) into Cockburn use cases with a fixed architect/product-owner/reviewer split, using the issues themselves as the only communication medium. Supports a continuing groom → review loop across sessions. |
| [`behavioral-test-writing`](skills/behavioral-test-writing/) | Derives behavioral test specifications from groomed use cases — extracts requirement-level claims, grades them, rewrites as falsifiable scenarios, and emits Gherkin feature files with a claim→scenario traceability report and clarification pushback. Ungroomed inputs route back to story-grooming. |
| [`instruction-reliability`](skills/instruction-reliability/) | Techniques for writing effective AI instructions — from scratch or improving existing ones: de-escalating emphasis, fixing skipped or over-applied rules, and making instruction sets consistent. |
| [`worktree-management`](skills/worktree-management/) | Git worktree veneer for parallel development streams — create, attach, list, release. Enforces one plan per root and one root per stream. |
| [`publish-review`](skills/publish-review/) | Publishes a review produced by `review-change` to its channel — PR/MR comment, forge issue comment, or work-item notes — with the operator's decision (fix / accept / defer, file / decline) on every finding. Never reviews code itself. |

`plan-work` and `large-task-slicing` are designed to be used together: the
former decides *what* the controlled change is, the latter drives its execution
unit by unit. `review-change` and `publish-review` are likewise a pair: the
first writes the report, the second posts it. `worktree-management` gives each
parallel stream an isolated root, one plan per root.

## The mailbox CLI

`mailbox` (issue [#41](https://github.com/vhallac/lopsided-skills/issues/41))
is a CLI in this repo that persists and correlates request-reply pairs between
agents on the **same host, same OS user** — e.g. an orchestrator and its worker
sessions. Store location: `$MAILBOX_DIR` or `~/.local/share/mailbox` (one JSON
file per request, atomic writes).

Identity model: a request binds a **requester** identity (who gets the reply)
and a **worker** identity (who may answer it). Identities are opaque strings
chosen by the clients.

```sh
mailbox register --id r1 --requester q1 --worker w1 --instruction "research X"
                 # creates the reply expectation BEFORE exposure;
                 # re-registering a live expectation is rejected;
                 # re-registering a CANCELLED id supersedes it — the old
                 # record is archived as <id>.cancelled.<ts>.json (its
                 # rejection history stays inspectable) and a fresh
                 # expectation is created
mailbox dispatch --id r1              # mark it dispatched to the worker
mailbox reply --id r1 --worker w1 --status DONE --report "..."
mailbox consume --id r1 --requester q1  # exactly-once delivery of the reply
mailbox list [--pending]              # discover requests (pending = no outcome)
mailbox show --id r1                  # full record, JSON
mailbox watch --id r1 [--timeout 5000] # internal read-only watch; reply or deadline
mailbox pause --id r1                 # hold delivery (settable by any client)
mailbox resume --id r1
mailbox rebind --id r1 --requester q2 # explicit requester rebind
mailbox rebind --id r1 --worker w2    # explicit worker rebind (restarted worker)
mailbox cancel --id r1                # stop the expectation; no delivery
```

Status vocabulary for replies: `DONE`, `NEEDS_INPUT`, `BLOCKED`, `FAILED`.

Delivery semantics:

- **Exactly-once** — the first successful `consume` marks the reply delivered;
  later consume attempts and duplicate replies are no-ops.
- **Acknowledge before mark** — `consume` writes the reply to the requester
  before the record is marked delivered. A crash between the two means the
  next `consume` re-delivers: the reply can repeat after a crash, but it is
  never lost (at-least-once on the crash window, exactly-once otherwise).
- **Pull-only** — there is no push notification. An undelivered reply is
  re-attempted by the client's next `consume`; the service persists it until
  then and nothing is lost, but re-attempt scheduling is the client's (#42's
  extension's) responsibility.
- **Unreachable requester** — if the requester has not consumed yet, the reply
  stays persisted and is delivered on a later `consume`; nothing is lost.
- **Paused** — while paused, delivery is held as inspectable state, not lost.
- **Identity change** — a `consume` from an identity other than the registered
  requester is refused until an explicit `rebind`.
- **Worker guard** — replies from an identity other than the dispatched worker
  are rejected and kept inspectable on the record. A restarted worker recovers
  only through an explicit worker rebind (`rebind --worker`).

Exit codes: `0` success, `2` usage error, `3` rejected (semantic refusal),
`4` not found, and `5` watch-only timeout for the internal `mailbox watch`
command. `agent_wait` maps that timeout to its non-consuming timeout result.

`mailbox watch` is read-only: it returns an existing reply immediately or
watches the exact request record with directory `fs.watch` and an approximately
two-second reload fallback. It does not consume or mutate the request.

The supported watch timeout range is 0 through 2147483647 ms (2^31-1), inclusive.
Larger CLI values are usage errors (exit 2) before a watcher starts. The public
`waitForOutcome`/`agent_wait` timeout has the same maximum; larger values raise
`WaitError` before a watcher starts.

### Manual watcher CPU acceptance

The operator explicitly waives `issue-144-GUAR/GUAR` for this remediation; it
remains `coverage: review-only`. The waiver and residue apply to GUAR only, not
EXT-5 or any other claim. Small linear scaling with blocked panes is accepted
only within the approved absolute bound, not as an unbounded scaling guarantee.

For each N=1 and N=4, run three repetitions of this paired manual procedure:

1. Pre-register N pending requests in a temporary store. Start two otherwise
   identical dedicated `systemd --user` scopes with the same unit properties
   and lifetime. Watcher-disabled runs N idle `sleep` children; watcher-enabled
   runs N `mailbox watch --id <id> --timeout 90000` children against the same
   pending records.
2. Discard the first 10-second window after both scopes start. At the start and
   end of the second, settled 10-second window, resolve each scope with
   `systemctl --user show <scope> -p ControlGroup --value` and read
   `/sys/fs/cgroup/<control-group>/cpu.stat` (`user_usec`, `system_usec`, and
   `usage_usec`). Divide each counter difference by 1,000,000 to obtain CPU
   seconds.
3. Compute enabled-minus-disabled user, system, and total deltas for every
   pair. Every repetition passes only when total delta is <=0.200 CPU-s (2% of
   one logical CPU for 10 seconds). Report user, system, and total separately
   for every repetition and retain the raw counter evidence in `progress.md`.
4. Stop and classify any failure; do not cherry-pick or repeat a failed
   measurement to obtain a passing result. No committed GUAR scenario or CPU
   driver is added. Unit-007 uses the self-contained result account in the
   progress record for the PR report.

pi extension integration (the mailbox as a pi extension tool) is issue #42 and
intentionally out of scope here.

## The agent-mailbox pi extension

The [agent-mailbox](pi-ext/agent-mailbox/) extension (issue
[#42](https://github.com/vhallac/lopsided-skills/issues/42)) exposes the
mailbox service as pi tools so an agent can delegate work to another pane and
get the reply back as a follow-up round — no polling of the CLI by hand, no
LLM rounds burned on waiting.

Installation is covered by the `pi` manifest in `package.json` (`extensions`:
`./pi-ext/agent-mailbox`); `pi install git:github.com/vhallac/lopsided-skills`
installs it like the skills. The mailbox CLI (same repo, `bin: mailbox`) is
its backing store — the extension shells out to it; see the section above for
store location and semantics.

Pane identity: the extension binds the pane name — read from the
`AGENT_PANE` environment variable, falling back to `HERDR_PANE_ID` (as set
by the herdr TUI, which does not set `AGENT_PANE`) and then to
`HC_TERMINAL_ID` (as set per pane by the herdr-app / hc desktop client) — to a
stable session identity at session start. A pane that restarts gets a new session
identity and never receives its predecessor's replies until an explicit
`agent_rebind` binds the pending requests to the replacement session.

Tools:

| Tool | What it does |
|---|---|
| `agent_request` | Register + dispatch a request to a worker pane; returns a `requestId` immediately with a reply obligation. Unknown or unbound worker panes are rejected before any store mutation. |
| `agent_wait` | Block through an initial `mailbox show`, one internal `mailbox watch` child for the remaining deadline, and a final `show` re-probe (no recurring spawn-polling or LLM rounds); return the outcome through the existing consume path, return a timeout without consuming the reply, or return a cancellation without an outcome. Abort wins result arbitration; consumption may already have committed. The request is not cancelled; committed delivery is retained and a later wait returns the persisted outcome without another delivery; otherwise the request remains pending. |
| `agent_reply` | Worker side: submit a `status` (`DONE`, `NEEDS_INPUT`, `BLOCKED`, `FAILED`) and `report` for a dispatched `requestId`. Replies from an identity other than the dispatched worker are rejected. |
| `agent_rebind` | After a pane restart, bind the pane's pending requests from the old session identity to the replacement session — both as requester (requests the pane sent) and as worker (requests dispatched to it, so the replacement can reply). |

Delivery: when a reply settles while the requester is idle or between tool
rounds, the extension starts exactly one follow-up round attributed to the
worker as a custom (agent-attributed) message — never mid-run steering.
Delivery is exactly-once, backed by the mailbox `consume` semantics. If a
worker session ends without replying, the extension settles its dispatched
requests explicitly as FAILED ("stopped without a result") — never DONE —
leaving the request inspectable.

Recovery controls (operator- and agent-facing):

| Tool | What it does |
|---|---|
| `agent_list` | Inspect pending requests and undelivered replies. |
| `agent_pause` | Hold automatic delivery for a request; replies become inspectable state, not lost. |
| `agent_resume` | Release held delivery; the reply goes out on the next wait or probe. |
| `agent_cancel` | Cancel a blocked `agent_wait` — the wait returns without a result; abort wins result arbitration and consumption may already have committed. The request is not cancelled; committed delivery is retained and a later wait returns the persisted outcome without another delivery; otherwise the request remains pending. |

## Installation

### Any Agent-Skills-compatible agent (skills.sh)

```sh
npx skills add vhallac/lopsided-skills
npx skills update        # re-sync installed skills later
```

This detects the agents on your machine and installs the skills into the right
locations.

### pi

```sh
pi install git:github.com/vhallac/lopsided-skills
pi update --extensions   # update installed packages later
```

The package `bin` entries — `mailbox` (the mailbox CLI) plus
`herdr-plan-agent`, the herdr driver wrapper used by `/plan-kick` — are
**not** put on PATH by the pi install. `herdr-drive` is also still shipped
as a legacy wrapper, but the prompts do not use it: it submits with the
manager's blocking prompt call (`--wait`), which the correlated-wait drive
loop replaced.
To make them invocable from a shell, install the package globally
(`npm i -g github:vhallac/lopsided-skills`) or symlink/copy the scripts from
the installed package's `bin/` directory into a directory on your `PATH`.
Assume they are on PATH in the following prompts; each driver prompt states
this precondition where its wrapper is invoked.

The package also publishes two prompts (under `prompts/`, via the `pi`
manifest's `pi.prompts`): `/plan-kick <stream> <task-directive...>` kicks
off a plan agent and has it construct a review-gated plan for an issue,
and `/plan-drive <stream>` drives that agent unit by unit over correlated
mailbox requests, and by default drives the whole plan to completion in one
session (stopping only on a non-clean gate status, a reported open issue,
or an exhausted plan). Both prompts are manager-agnostic: they resolve the
pane manager once per session from the environment (`HC_TERMINAL_ID` → hc,
`HERDR_WORKSPACE_ID` → herdr, neither set → stop with a `NEEDS_INPUT`
request). After installing, the driver prompts are available as slash
commands in your pi session.

Both prompts key everything on a **stream handle** (`$1`), not on a raw
agent or pane name. The stream is resolved to a git worktree at
`../<repo>-wt/<stream>` via `git worktree list` — `/plan-kick` creates the
worktree (and its branch) if absent — and the worker's mailbox identity is
bound to the stream name itself at spawn (`AGENT_PANE=<stream>`, for both
managers), so the stream handle is all you ever pass to the mailbox tools.

`/plan-drive` takes two optional flags: `--renew` retires the stream's
existing pane and spawns a fresh worker before the drive loop (rebinding
the mailbox identity to the stream), and `--model <provider>/<model>[:<thinking>]`
pins the model for that fresh spawn — honored only together with `--renew`
(a bare `--model` is ignored and reported). On a fresh controller session
`/plan-drive` reconciles instead of re-dispatching: each pending mailbox
request is checked against worker liveness — a replaced or gone worker is
instructed (after `agent_rebind`) to execute the request, and if no live
worker can be established the request is surfaced as operator-gated state.
The residue check runs before any re-wait: uncommitted changes are
classified against the plan mark — a unit with no completion mark is
partial work (keep/discard offered, drive stopped); a unit that already
bears its DONE mark is a **lost commit** (commit/verify offered, never
discarded, never re-dispatched). The frontier is not dispatched until the
residue is resolved.

The repo carries a `package.json` with the `pi-package` keyword and a `pi`
manifest pointing at `./skills` and the `agent-mailbox` extension, so the pi
gallery can also index it.

### Claude Code + OpenCode (local symlink)

Both agents scan `~/.claude/skills/*/SKILL.md`:

```sh
git clone https://github.com/vhallac/lopsided-skills
ln -s "$PWD/lopsided-skills/skills" ~/.claude/skills
```

One symlink feeds both agents; the repo stays the single source of truth.

## Status

Early days: these skills are working drafts in daily use. More will follow in
a proper project structure. Expect churn. The published prompts `/plan-kick`
and `/plan-drive` drive plan agents over the agent-mailbox extension, across
any supported pane manager, with each plan agent bound to a named stream and
its git worktree; they are new and expect churn too.

## License

GPL-3.0 — see [LICENSE](LICENSE).
