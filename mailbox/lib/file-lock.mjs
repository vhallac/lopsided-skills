// Shared path-based exclusive file lock used by both the mailbox store
// (lib/store.mjs) and the ext/ state helpers (decision 013's lock pattern,
// corrected per R4.F1).
//
// The lock is an OS advisory exclusive lock (flock(2)) held on an open fd.
// A lock held this way is released by the kernel when the process dies, so
// a crashed holder can never leave a lock behind that a contender could
// steal while the real owner is still contending — the pathname-based
// stale-steal mechanism that permitted exactly that race is gone. Zero npm
// dependencies: the lock-file fd is passed through to a short-lived
// util-linux `flock -x -w <secs>` child; because the fd is inherited,
// parent and child share the same open-file-description, so the lock stays
// held while our fd is open and is released by `close` (or by process
// death) in all cases. A hung (alive) holder surfaces as a busy rejection
// after the wait timeout. The lock file itself remains on disk after
// release — unlinking it would reintroduce the pathname races the flock
// design exists to eliminate.
import childProcess from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const LOCK_WAIT_MS = 5000;

// Marks failures of acquisition itself (lock-file open, spawn failure,
// wait timeout) so adapters can translate exactly these; exceptions thrown
// by the locked body are never wrapped and propagate unchanged. `busy` is
// true only for the wait-timeout busy rejection.
export class LockAcquireError extends Error {
  constructor(message, { busy = false } = {}) {
    super(message);
    this.name = "LockAcquireError";
    this.busy = busy;
  }
}

/** Run body() while holding an exclusive lock on lockPath.
 *
 * waitMs is rounded up to the next whole second (`flock -w` takes whole
 * seconds), so the effective wait is ceil(waitMs/1000) seconds.
 */
export async function withFileLock(lockPath, body, { waitMs = LOCK_WAIT_MS } = {}) {
  await fs.promises.mkdir(path.dirname(lockPath), { recursive: true });
  let handle;
  try {
    handle = await fs.promises.open(lockPath, "a");
  } catch (err) {
    throw new LockAcquireError(`cannot open lock file "${lockPath}": ${err.message}`);
  }
  try {
    // fd passthrough: entry index 3 of stdio reaches the child as fd 3.
    const acquired = await new Promise((resolve, reject) => {
      const child = childProcess.spawn("flock", ["-x", "-w", String(Math.ceil(waitMs / 1000)), "3"], {
        stdio: ["ignore", "ignore", "ignore", handle.fd],
      });
      child.on("error", reject);
      child.on("close", (code) => resolve(code === 0));
    }).catch((err) => {
      throw new LockAcquireError(`cannot lock "${lockPath}": ${err.message}`);
    });
    if (!acquired) {
      throw new LockAcquireError(`lock "${lockPath}" is busy (lock held); retry later`, { busy: true });
    }
    return await body();
  } finally {
    await handle.close().catch(() => {});
  }
}
