# 021 — Shared mailbox list library owns enumeration, while callers own configuration and adaptation

**Status:** proposed

## Context

Issue #150 requires the existing read-only mailbox list operation to be
importable by the CLI and the pi extension without changing public behavior.
The current store enumeration also writes warnings directly, and extension
list consumers enumerate through a CLI subprocess before performing their
existing per-record subprocess flows. The boundaries must therefore be
recorded before implementation: one library operation, caller-supplied
configuration, structured results, and consumer-specific warning/error
handling.

## Decision

- **Single module and export.** `mailbox/lib/list.mjs` is the single shared
  list module. It exports `list(dir, { pendingOnly = false } = {})`. The
  operation is read-only and unlocked, returns live records sorted by
  `requestId`, and applies `pendingOnly` with the existing pending-record
  semantics. Store layout, record mutation, and per-request writer locking
  remain in their existing modules.
- **Configuration belongs to callers.** Every caller supplies the resolved
  directory. The CLI owns argv parsing and resolves the directory through
  `storeDir()`, including `MAILBOX_DIR` and the existing default. The
  extension owns `options.mailboxDir ?? storeDir()` at its existing consumer
  boundary and passes that directory to the library. The library must not
  parse environment variables, argv, or configuration files, read process
  configuration itself, write output, exit the process, or spawn a mailbox
  subprocess.
- **Structured result.** The operation returns
  `{ records, warnings }`. `records` is the sorted record array. `warnings`
  is an array of structured warning objects; the damaged-file warning has
  the shape `{ code: "unparseable-store-file", files: [...] }`, with `files`
  containing the skipped file names in enumeration order. A missing store
  directory returns `{ records: [], warnings: [] }`. Damaged or unreadable
  record files are skipped and reported in `warnings`, not printed by the
  library and not allowed to wedge enumeration.
- **Enumeration errors.** Directory enumeration failures other than ENOENT
  throw the existing `StoreError` with rejected-class exit 3. The library
  does not convert these failures into an empty successful result. Addressed
  `show`/`load` corruption, usage errors, and not-found behavior remain
  governed by decision 012 and are outside this list operation.
- **CLI adaptation.** The CLI remains the public list adapter: it owns
  `list [--pending]`, renders the existing tab-separated stdout, formats the
  structured damaged-file warning to the existing stderr line, and maps
  `StoreError` through the existing exit vocabulary. Unknown options remain
  usage exit 2 before store access.
- **Extension adaptation.** Only list enumeration moves in-process. Delivery,
  settle, rebind, recovery, and `agent_list` pass the resolved directory and
  their existing `pendingOnly` value, ignore successful-result warnings, and
  retain their existing per-record `show`, `consume`, `reply`, `rebind`,
  `pause`, and `resume` subprocess flows:
  - delivery returns no deliveries on enumeration failure and surfaces no
    success-path warning;
  - settle settles nothing on enumeration failure and surfaces no
    success-path warning;
  - rebind preserves its surfaced enumeration error and surfaces no
    success-path warning;
  - recovery/`agent_list` preserves its surfaced tool-error behavior and
    surfaces no success-path warning.
- **Other commands.** Every non-list mailbox command remains subprocess-based
  in the extension. In particular, watch, show, consume, reply, rebind,
  pause, resume, and mutation behavior is not reimplemented by the library.

## Impact checks

- **Decision 012:** fail-open discovery, skipped damaged files, rejected-class
  directory errors, addressed-corruption handling, and the existing CLI exit
  vocabulary remain unchanged. The library returns warning data instead of
  printing it; each adapter preserves its established routing.
- **Decision 020:** the initial-`show`, one-watcher, final-`show` sequence,
  watch-only exit 5, timeout/abort arbitration, exactly-once consume behavior,
  and CPU contract remain unchanged. The watch child and final/show/consume
  subprocess flows are not list enumeration. Decision 020's general reference
  to decision 016's subprocess integration is qualified only by decision
  021's proposed list-enumeration exception; no watch semantics change.
- **Cross-references:** decisions 011, 013, and 014 remain unchanged. The
  package/bin boundary, unlocked read-only enumeration, atomic-rename writer
  behavior, per-request mutation locks, and terminal cancel semantics are
  preserved. Decision 016 is amended only as recorded below; its namespaced
  extension state and identity rules remain unchanged.

## Consequences

The CLI and all extension list consumers share one enumeration implementation
without sharing configuration or output policy. This is a proposed internal
interface change only; it does not authorize implementation before operator
acceptance, and it does not change the store format or public CLI/tool
behavior.

## Proposed amendment to decision 016

Decision 016's subprocess rule is amended for list enumeration only: the
extension's delivery, settle, rebind, recovery, and `agent_list` consumers may
call `mailbox/lib/list.mjs` in process under this decision. All non-list
mailbox commands remain subprocess-based. Decision 016's namespaced extension
state, identity binding, failed-dispatch cancellation, and decision 020 watch
behavior remain unchanged.
