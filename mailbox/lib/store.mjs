// Persistent store for the mailbox service (issue #41).
//
// One JSON file per request under the store directory. Same host, same OS
// user: the default location is $MAILBOX_DIR or ~/.local/share/mailbox.
// Writes are atomic (tmp file + rename) so a crash never leaves a torn file.

import fs from "node:fs";
import os from "node:os";
import path from "node:path";

import { LockAcquireError, withFileLock } from "./file-lock.mjs";

export class StoreError extends Error {
  constructor(message, { exit = 2 } = {}) {
    super(message);
    this.exit = exit;
  }
}

export function storeDir() {
  return process.env.MAILBOX_DIR || path.join(os.homedir(), ".local", "share", "mailbox");
}

function recordPath(dir, requestId) {
  if (!/^[A-Za-z0-9._-]+$/.test(requestId)) {
    throw new StoreError(`invalid requestId: ${JSON.stringify(requestId)}`);
  }
  return path.join(dir, `${requestId}.json`);
}

export { recordPath };

// Serialize a per-request read-modify-write (R2.F1; redesigned per R4.F1,
// creation mode per R5.F3): the corrected kernel-released flock locking,
// shared with the ext/ state helpers. The algorithm (fd-passed `flock -x`,
// never steal/unlink) lives in lib/file-lock.mjs; this adapter keeps only
// path derivation and StoreError translation, so body failures propagate
// unchanged.
//
// create=false (every command except register) never introduces a lock for
// a nonexistent request: the record's existence is confirmed first, and a
// missing record rejects with exit 4 (the command vocabulary's not-found)
// before any lock file is touched (A-1: lazy creation only after confirming
// the record exists; never unlink online). A record without a lock file
// (legacy record predating the locking design) still operates: the
// no-create open's missing condition falls back to lazy creation here.
// A missing flock binary surfaces as a plain acquisition failure (exit 3),
// never as a missing request.
export async function withLock(dir, requestId, body, { create = true } = {}) {
  const lockPath = `${recordPath(dir, requestId)}.lock`;
  if (!create && !(await exists(dir, requestId))) {
    throw new StoreError(`no request "${requestId}"`, { exit: 4 });
  }
  // One translation for every LockAcquireError this adapter surfaces (R6.F4:
  // the A-1 lazy creation is included). Body failures are never caught here —
  // only acquisition errors match instanceof below; everything else
  // propagates unchanged.
  const lockFailure = (err) => err.busy
    ? new StoreError(`request "${requestId}" is busy (lock held); retry later`, { exit: 3 })
    : new StoreError(`cannot lock request "${requestId}": ${err.message}`, { exit: 3 });
  try {
    return await withFileLock(lockPath, body, { create });
  } catch (err) {
    if (!create && err instanceof LockAcquireError && err.missing) {
      // Legacy record: exists without a lock file. Only reached after the
      // existence gate above, so this creation is the A-1 lazy creation.
      // Its own acquisition failures translate identically (R6.F4).
      try {
        return await withFileLock(lockPath, body, { create: true });
      } catch (retryErr) {
        if (retryErr instanceof LockAcquireError) throw lockFailure(retryErr);
        throw retryErr;
      }
    }
    if (err instanceof LockAcquireError) throw lockFailure(err);
    throw err;
  }
}

export async function load(dir, requestId) {
  let raw;
  try {
    raw = await fs.promises.readFile(recordPath(dir, requestId), "utf8");
  } catch (err) {
    if (err.code === "ENOENT") return null;
    // Non-parse read failures (EISDIR from a directory at the record path,
    // EACCES, …) are rejected-class store failures (R2.F2): a clean one-line
    // message within the exit vocabulary, never a raw stack.
    throw new StoreError(`cannot read record "${requestId}": ${err.message}`, { exit: 3 });
  }
  try {
    return JSON.parse(raw);
  } catch {
    // A specifically addressed corrupt record is a rejected-class failure
    // (R1.F3): report cleanly within the exit vocabulary, never a raw stack.
    throw new StoreError(`record "${requestId}" is corrupt (unparseable store file)`, { exit: 3 });
  }
}

export async function save(dir, record) {
  await fs.promises.mkdir(dir, { recursive: true });
  const target = recordPath(dir, record.requestId);
  const tmp = `${target}.tmp.${process.pid}.${Date.now()}`;
  const data = JSON.stringify(record, null, 2) + "\n";
  const fh = await fs.promises.open(tmp, "w");
  try {
    await fh.writeFile(data);
    await fh.sync();
  } finally {
    await fh.close();
  }
  // Test-only hook (R2.F3 regression): simulate a crash after the tmp write
  // but before the rename — the window between the requester's acknowledgment
  // and the delivered mark. Inert without the env var.
  if (process.env.MAILBOX_FAIL_SAVE === "1") {
    await fs.promises.rm(tmp, { force: true });
    throw new StoreError("simulated save failure (MAILBOX_FAIL_SAVE)", { exit: 3 });
  }
  await fs.promises.rename(tmp, target);
}

export async function exists(dir, requestId) {
  try {
    await fs.promises.access(recordPath(dir, requestId));
    return true;
  } catch (err) {
    if (err.code === "ENOENT") return false;
    // A record we cannot even probe (unsearchable store directory, ...) is a
    // rejected-class store failure (R6.F1): it must never be reported as
    // not-found, which would misclassify an existing request as missing.
    throw new StoreError(`cannot access record "${requestId}": ${err.message}`, { exit: 3 });
  }
}

export async function list(dir, { pendingOnly = false } = {}) {
  let names;
  try {
    names = await fs.promises.readdir(dir);
  } catch (err) {
    if (err.code === "ENOENT") return [];
    // Directory-level enumeration failures (EACCES on the store dir, …) are
    // rejected-class store failures (R3.F3): a clean one-line message within
    // the exit vocabulary, never a raw stack — decision 012 holds here too.
    throw new StoreError(`cannot read store directory: ${err.message}`, { exit: 3 });
  }
  const records = [];
  const damaged = [];
  for (const name of names) {
    // Only exact <name>.json record files participate in discovery;
    // archived superseded records (<id>.cancelled.<ts>.json, R3.F4), lock
    // files, and tmp files are not live expectations.
    if (!/^[A-Za-z0-9._-]+\.json$/.test(name) || name.includes(".cancelled.")) continue;
    let record;
    try {
      record = JSON.parse(await fs.promises.readFile(path.join(dir, name), "utf8"));
    } catch {
      // A damaged or unreadable file must not wedge pending discovery
      // (R1.F3/R2.F2): skip it with a warning; the exit code stays within
      // the documented vocabulary.
      damaged.push(name);
      continue;
    }
    if (pendingOnly && !isPending(record)) continue;
    records.push(record);
  }
  if (damaged.length) {
    console.error(`mailbox: warning: skipping unparseable store file(s): ${damaged.join(", ")}`);
  }
  records.sort((a, b) => a.requestId.localeCompare(b.requestId));
  return records;
}

// Pending = a live reply expectation: registered (dispatched or not), no
// reply bound, and not cancelled. Matches the feature file's "discoverable
// as pending".
export function isPending(record) {
  return (record.reply === null || record.reply === undefined) && record.state !== "cancelled";
}
