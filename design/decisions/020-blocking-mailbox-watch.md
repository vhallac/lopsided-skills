# 020 — Blocking mailbox watch uses one internal watcher and a final store re-probe

**Status: accepted**

## Context

Issue #144 requires a blocked wait to react to a persisted reply without
recurring spawn-polling or burning idle CPU. Decision 016 currently describes
`agent_wait` as a bounded subprocess poll loop on `mailbox show`, while
decision 012 defines the existing CLI error vocabulary without a timeout exit.
Decision 020 reconciles those constraints for the internal watch contract.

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
  Abort kills the watcher with SIGKILL and returns `cancelled` without
  consuming; timeout returns `status: timeout` without consuming. An
  injectable block-until-reply seam supports deterministic fake-reply and
  fake-timeout tests.
- **Timing and resource contract.** Normal filesystem-event reply detection
  is required within 250 ms. Missed-event recovery is separately verified
  against the approximately two-second fallback; 250 ms is not a worst-case
  bound for missed events. Idle watch CPU should be approximately zero and
  should not grow linearly with blocked panes. Unit-004 records bounded N=1/N=4
  manual/weak evidence rather than a flaky committed timing test.
- **Preserved boundaries.** Decision 011's CLI/package boundary, decision
  013's atomic rename and per-request writer locking, and decision 014's
  terminal cancel remain unchanged. Extension state remains namespaced as
  specified by decision 016, and decision 010's claim-record rules remain
  unchanged.

## Amendment reconciliation

- Decision 012 is amended (by 020) only to add watch-only timeout exit 5;
  its existing fail-open discovery, addressed-corruption, usage-error, and
  not-found rules remain unchanged.
- Decision 016 is amended (by 020) to replace the bounded `show` poll loop
  with the initial-`show`, one-watcher, final-`show` sequence above. Its
  subprocess CLI integration and namespaced extension state remain unchanged.

## Consequences

- Later units implement and test immediate reply, unknown id, timeout, reply
  arrival, empty fallback, unrelated-file filtering, missed-event recovery,
  abort, and the injectable fake-reply/timeout seam.
- The delivery-probe split is not part of this contract.
- Unit-001 proposed this record; unit-004 accepted it after the watch
  implementation and documentation reconciliation.
