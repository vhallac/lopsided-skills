# 012 — Mailbox CLI store error handling: fail-open discovery, rejected-class corruption

**Status:** accepted; amended (by 020) on 2026-12-23; amended 2026-12-29

## Context

MR !44 review round 1 (work item #41) surfaced two durable handling rules for
the mailbox CLI's on-disk store (one JSON file per request under
`$MAILBOX_DIR`): a single damaged file wedged `list` — the pending-discovery
mechanism #41 relies on — with an unhandled crash outside the documented exit
vocabulary; and error exits did not distinguish input errors from store-state
refusals.

## Decision

- **Enumeration fails open:** `list` skips unparseable store files with a
  stderr warning; the exit code stays within the documented 0/2/3/4
  vocabulary. Discovery over the store must degrade, never wedge or crash.
- **Addressed corruption is rejected-class:** `show`/`load` of a specifically
  addressed corrupt record is a clean rejection (exit 3), not a usage error
  (exit 2) — the caller addressed a real record; the store state is what
  failed. `StoreError` carries its exit code; usage errors (invalid id,
  missing flag value) remain exit 2.

## Consequences

- Pending discovery survives a damaged file; the operator is warned and can
  repair the file without the CLI blocking.
- Exit-code consumers (the #42 pi extension) can distinguish "my input was
  wrong" (2) from "the store refused/cannot serve" (3) from "no such record"
  (4).
- A corrupt record is deliberately *not* silently deleted; repair remains an
  operator action.

## Amendment (PR #145 review round 6, 2026-12-29)

amended: the rejected-class principle above covers, in word, two behaviors it
previously carried only in spirit. The existing `list`/`show`/`load`/`consume`
exit vocabulary and the addressed-corruption, usage-error, and not-found rules
are unchanged.

- **Preflight access-error classification:** an existence probe
  (`exists()`/`stat`) that fails with ENOENT means the record is missing —
  not-found (exit 4) applies. Any other access failure (unsearchable store
  directory, permission denial, ...) is a store-state refusal classified
  rejected-class exit 3; it must never be reported as not-found, which would
  misclassify an existing request as missing.
- **Lazy-lock translation:** lock-acquisition failures — including the lazy
  creation of a lock file for a legacy record that predates the locking
  design — translate to clean rejections in the exit-3 vocabulary: `cannot
  lock request` (or `request ... is busy (lock held); retry later` when the
  lock is held). Failures raised by the locked body (`withLock` body
  `StoreError`s) are never caught by this translation; they pass through
  unchanged as rejected-class corruption/lock failures.

## Amendment by 020 (issue #144, 2026-12-23)

amended (by 020): the internal `mailbox watch` command adds exit 5 for its
own deadline. This does not change the existing `list`/`show`/`load`/`consume`
exit vocabulary or the addressed-corruption, usage-error, and not-found rules
above; `agent_wait` maps the watch-only timeout to its timeout result.
