// Exclusive lock for ext/ state files (R1.F4, decision 013's lock pattern
// applied outside the mailbox store): any load-mutate-write of a shared
// ext/ state file (session-identities.json, session-replacements.json)
// runs inside a per-file exclusive lock so two concurrent extension
// instances cannot lose each other's write.
//
// The corrected kernel-released algorithm (flock(2) on an open fd — no
// stale-steal, no unlink; a crashed holder's lock dies with the process)
// lives in the shared primitive mailbox/lib/file-lock.mjs; this adapter
// keeps only path derivation and LockBusyError translation. Only the busy
// wait-timeout becomes a LockBusyError; other acquisition failures and
// body exceptions propagate unchanged. The body MUST re-read the state
// under the lock (guards see committed state, never a stale copy); the
// helpers here receive only the lock.
import { LockAcquireError, withFileLock } from "../../mailbox/lib/file-lock.mjs";

export class LockBusyError extends Error {
  constructor(target, err) {
    super(`ext state "${target}" is busy (lock held); retry later: ${err?.message ?? err}`);
    this.name = "LockBusyError";
  }
}

/** Run body() while holding an exclusive lock on <filePath>.lock. */
export async function withStateLock(filePath, body) {
  try {
    return await withFileLock(`${filePath}.lock`, body);
  } catch (err) {
    if (err instanceof LockAcquireError && err.busy) {
      throw new LockBusyError(filePath, err);
    }
    throw err;
  }
}
