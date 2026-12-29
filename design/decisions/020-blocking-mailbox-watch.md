# 020 — Blocking mailbox watch uses one internal watcher and a final store re-probe

**Status: accepted**

## Context

Issue #144 requires a blocked wait to react to a persisted reply without
recurring spawn-polling or burning idle CPU. Decision 016 originally used a
bounded subprocess design; decision 012 defines the existing CLI error
vocabulary without a timeout exit. Decision 020 replaces that design with the
initial-show, one-watch, final-show contract below.

## Decision

- **Internal watch command.** The extension may invoke
  `mailbox watch --id <request-id> [--timeout <ms>]` as an internal CLI/extension
  contract. The command is read-only: it never consumes or mutates a request,
  lock, or extension state. An already persisted reply returns its record as
  JSON with exit 0; an unknown id returns not-found exit 4; a pending request
  remains blocked until a reply or deadline; a deadline returns exit 5.
  Existing `list`/`show`/`load`/`consume` behavior and their exit vocabulary
  remain governed by decision 012. Exit 5 is watch-only, and `agent_wait` maps
  it to its timeout result.
- **Supported timeout maximum.** The watch CLI and public `waitForOutcome`/`agent_wait` accept 0 through 2147483647 ms (2^31-1), inclusive. Larger CLI values are usage exit 2; larger public values raise `WaitError` before a watcher starts. The inclusive boundary is tested with an injectable timer/clock and no multi-day wait.
- **Watch mechanism.** A watch uses directory `fs.watch` filtered to the exact
  `<id>.json` record plus an approximately two-second reload fallback. It
  re-reads through the existing atomic store read path. Empty reloads,
  unrelated files, and lock, temporary, or archive files do not resolve a
  pending watch. A missed filesystem event is recovered by the fallback
  reload. The watcher takes no mutation lock and writes no record.
- **Single-watcher `agent_wait`.** `agent_wait` first performs the existing
  `show`; an already persisted outcome returns through the existing path
  without starting a watcher. For a pending request it starts one long-lived
  watch child for the remaining deadline, then performs a final `show`
  re-probe and consumes/returns through the existing consume, error, and
  request lifecycle. It does not repeatedly spawn polling children. The watch
  child is exempt from the ordinary 30-second per-invocation child timeout.
  Abort kills the watcher with SIGKILL and returns `cancelled` without an
  outcome; if consume is in flight, consumption may already have committed
  and is not rolled back. Timeout returns `status: timeout` without
  consuming. An injectable block-until-reply seam supports deterministic
  fake-reply and fake-timeout tests.
- **Timing and resource contract.** Normal filesystem-event reply detection
  is required within 250 ms. Missed-event recovery is separately verified
  against the approximately two-second fallback; 250 ms is not a worst-case
  bound for missed events. Idle watch CPU should be approximately zero. Small
  linear scaling with blocked panes is accepted only within the approved
  absolute bound: for each N=1 and N=4 scenario, every one of three repetitions
  must have an enabled-minus-disabled total CPU delta <=0.500 CPU-s (5% of one
  logical CPU for 10 seconds). This is a per-scenario cap, not a per-waiter
  allowance or an unbounded scaling guarantee. Report user, system, and total
  separately for every repetition.
- **R2.F2 tolerance.** R2.F2 operator-approved tolerance: missed-event recovery returns in under 3000 ms.
- **Preserved boundaries.** Decision 011's CLI/package boundary, decision
  013's atomic rename and per-request writer locking, and decision 014's
  terminal cancel remain unchanged. Extension state remains namespaced as
  specified by decision 016, and decision 010's claim-record rules remain
  unchanged.

## Abort/consume arbitration

- **Result arbitration.** When abort is observed while `consume` is in flight
  or before its result is processed, abort wins result arbitration. The wait
  returns `cancelled` without an outcome; it does not return the consume
  result.
- **Commit is independent of cancellation.** Consume and abort are not
  atomic. Consumption may already have committed when abort is observed. A
  committed delivery is not rolled back, and the record retains its
  exactly-once delivered history. If abort wins before commitment, no
  delivered attempt is recorded.
- **Recovery.** A later un-aborted wait returns the persisted outcome
  without another delivery after a committed consume. The request is not
  cancelled by wait cancellation.
- **Lock consequences.** Decision 013's lock semantics apply unchanged. Locks
  are advisory `flock(2)` locks released by the kernel when the holder dies,
  and the lock file persists on disk as an inert file after release, so an
  abort-killed consume leaves no residue a contender must recover from: the
  kernel releases the lock immediately and the remaining lock file does not
  block anyone. This contract adds no new locking guarantee.

## GUAR CPU acceptance

- **Committed GUAR scenario.** The operator-approved `issue-144-GUAR/GUAR`
  claim is covered by the committed targeted test in
  `mailbox/test/mailbox.test.mjs`; it uses real paired `systemd --user`
  scopes and cgroup v2 `cpu.stat` measurements. The former review-only
  waiver and no-driver residue are removed.
- **Paired procedure.** For each N=1 and N=4, run three repetitions. For each
  repetition, pre-register N pending requests in a temporary store. Start two
  otherwise identical dedicated `systemd --user` scopes with the same unit
  properties and lifetime: watcher-disabled runs N idle `sleep` children;
  watcher-enabled runs N `mailbox watch --id <id> --timeout 90000` children
  against the same pending records. Discard the first 10-second window after
  both scopes start. At the start and end of the second, settled 10-second
  window, resolve each scope with
  `systemctl --user show <scope> -p ControlGroup --value` and read
  `/sys/fs/cgroup/<control-group>/cpu.stat` (`user_usec`, `system_usec`, and
  `usage_usec`). Divide each counter difference by 1,000,000 to obtain CPU
  seconds. Compute enabled-minus-disabled user, system, and total deltas for
  every pair. Every repetition passes only when total delta is <=0.500 CPU-s;
  report user, system, and total separately for every repetition and retain
  raw counter evidence for every repetition. Stop and classify any failure; do
  not cherry-pick or repeat a failed measurement to obtain a passing result.
- **Evidence and publication.** The committed targeted test is the CPU driver
  and emits raw repetition diagnostics. Document-anchor grep is weak inspection
  and does not replace the test run. The publication account is prepared for
  the separately approved publication tail; this record does not authorize a
  push or PR comment.

## Amendment reconciliation

- Decision 012 is amended (by 020) only to add watch-only timeout exit 5;
  its existing fail-open discovery, addressed-corruption, usage-error, and
  not-found rules remain unchanged.
- Decision 016 is amended (by 020) to use the initial-`show`, one-watcher,
  final-`show` sequence above instead of its former bounded `show` design. Its
  subprocess CLI integration and namespaced extension state remain unchanged.

## Consequences

- Committed tests cover immediate reply, unknown id, timeout, reply arrival,
  empty fallback, unrelated-file filtering, missed-event recovery, abort, and
  the injectable fake-reply/timeout seam in `mailbox/test/mailbox.test.mjs`
  and `pi-ext/test/wait.test.mjs`; the repeated GUAR scenario is committed in
  `mailbox/test/mailbox.test.mjs`.
- The delivery-probe split is not part of this contract.
- This record was accepted after the watch implementation and documentation
  reconciliation; the current remediation units reconcile its approved finding
  amendments without re-accepting the decision.

## Amendment (2026-12-29, issue #145 R6.F3): reply/deadline collision arbitration

- The deadline's arbitration pass is the observation quantum: when a persisted
  reply and the deadline are both observable in the same pass — including the
  deadline timer's own pre-timeout reload — the reply wins and the wait
  returns the reply rather than timeout. This is an observation rule, not a
  timestamp comparison; elapsed time since the nominal deadline, including
  hundreds of milliseconds, is immaterial when both are first observed
  together.
- Rationale: the deadline prevents indefinite blocking and provides failure
  information; an available reply provides the usable outcome the wait exists
  to deliver, so it takes precedence in this collision. This is a scoped
  clarification of issue #144 EXT-3.a's persistence-time wording; other wait,
  consume/error, and request-lifecycle semantics remain unchanged.
- If the arbitration observes only the deadline, timeout exit 5 is returned.
  Once timeout has been returned, that result is final: a later reply remains
  for a subsequent wait and is not consumed retroactively. Deterministic
  collision regression tests lock this arbitration in
  `mailbox/test/mailbox.test.mjs`.
