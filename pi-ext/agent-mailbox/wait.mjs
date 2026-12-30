// agent_wait: the requesting pane blocks on a dispatched request without
// consuming LLM rounds. After an initial read-only show, one long-lived
// mailbox watch child blocks until a reply or the remaining deadline; a final
// show re-probes before the existing consume path (decision 011). When the
// outcome is already persisted the wait returns immediately (EXT-2a); on
// timeout it returns "no outcome yet" WITHOUT consuming the reply, so the
// request stays pending and a later wait still receives the outcome (EXT-4c).
// Delivery itself is exactly-once via `mailbox consume` (decision 012).
import { runMailbox as defaultRunMailbox } from "./request.mjs";
import { resolvePane } from "./identity.mjs";

export const MAX_TIMEOUT_MS = 2147483647;

export class WaitError extends Error {
  constructor(message, { kind = "error" } = {}) {
    super(message);
    this.kind = kind; // "not-found" | "error"
  }
}

function exitToKind(code) {
  if (code === 4) return "not-found";
  return "error";
}

/**
 * Block in one watch child for the remaining deadline. The watch CLI owns
 * that deadline; timeoutMs: 0 exempts the child from runMailbox's ordinary
 * 30-second per-invocation timeout. The signal kills the child on abort.
 */
async function defaultBlockUntilReply({
  mailboxDir,
  requestId,
  timeoutMs,
  signal,
  runMailbox,
}) {
  return runMailbox({
    mailboxDir,
    args: ["watch", "--id", requestId, "--timeout", String(timeoutMs)],
    timeoutMs: 0,
    signal,
  });
}

/**
 * Block until the reply for requestId is available, or time out.
 * - The initial `mailbox show --id` is read-only and returns an existing
 *   outcome immediately without starting a watcher.
 * - A pending request uses one `mailbox watch` child for the remaining
 *   deadline, followed by a final `mailbox show` re-probe.
 * - On outcome: consumes via `mailbox consume --id --requester` (exactly
 *   once; a second consume is a mailbox-side no-op) and returns the reply.
 * - On timeout: returns { status: "timeout" } without any consume — the
 *   request stays pending (EXT-4c).
 * - Abort kills the watcher with SIGKILL and returns cancelled without an
 *   outcome; abort wins result arbitration. Watch-abort/timeout paths do not
 *   consume. If consume is in flight, consumption may already have committed;
 *   the request is not cancelled, committed delivery is retained, and a later
 *   wait returns the persisted outcome without another delivery; otherwise the
 *   request remains pending.
 * - Unknown requestId surfaces as WaitError kind "not-found" (exit 4).
 * Returns { status: "outcome", requestId, reply, delivered } on success.
 */
export async function waitForOutcome({
  mailboxDir,
  requestId,
  requesterIdentity,
  timeoutMs = 30_000,
  signal, // optional AbortSignal: aborting the wait cancels the WAIT (RC-3), never the request
  runMailbox: runMailboxImpl = defaultRunMailbox,
  blockUntilReplyImpl = defaultBlockUntilReply,
  nowImpl = () => Date.now(),
}) {
  if (!mailboxDir) throw new WaitError("mailboxDir required");
  if (!requestId || typeof requestId !== "string") {
    throw new WaitError("requestId is required");
  }
  if (!requesterIdentity) {
    throw new WaitError(
      "requesterIdentity required (requester session identity or explicit fallback)",
    );
  }
  if (!Number.isFinite(timeoutMs) || timeoutMs < 0) throw new WaitError("timeoutMs must be a non-negative number");
  if (timeoutMs > MAX_TIMEOUT_MS) {
    throw new WaitError("timeoutMs must not exceed 2147483647 ms (2^31-1)");
  }

  // R1.F7: a hung mailbox child is killed by runMailbox's child timeout and
  // surfaces here as a timed-out RequestError — map it to a WaitError so the
  // wait's error vocabulary stays intact. Other rejections propagate unchanged.
  const run = async (args, runSignal) => {
    try {
      return await runMailboxImpl({
        mailboxDir,
        args,
        ...(runSignal ? { signal: runSignal } : {}),
      });
    } catch (err) {
      if (err?.timedOut) throw new WaitError(err.message, { kind: "error" });
      throw err;
    }
  };

  const showRecord = async () => {
    const shown = await run(["show", "--id", requestId]);
    if (shown.code !== 0) {
      // Exit 4 = unknown request (decision 012). Anything else is unexpected.
      const detail = (shown.stderr || shown.stdout).trim();
      throw new WaitError(`mailbox show failed (exit ${shown.code}): ${detail}`, {
        kind: exitToKind(shown.code),
      });
    }
    try {
      return JSON.parse(shown.stdout);
    } catch {
      throw new WaitError(`mailbox show returned unparsable output for ${requestId}`);
    }
  };

  const consumeRecord = async (record) => {
    // Outcome persisted (EXT-2a: may predate the wait). Consume delivers it
    // exactly once; a repeated consume is a mailbox-side no-op.
    let consumed;
    try {
      consumed = await run([
        "consume", "--id", requestId, "--requester", requesterIdentity,
      ], signal);
    } catch (err) {
      if (signal?.aborted) return { status: "cancelled", requestId };
      throw err;
    }
    if (signal?.aborted) return { status: "cancelled", requestId };
    if (consumed.code !== 0) {
      const detail = (consumed.stderr || consumed.stdout).trim();
      throw new WaitError(`mailbox consume failed (exit ${consumed.code}): ${detail}`);
    }
    return {
      status: "outcome",
      requestId,
      reply: record.reply,
      delivered: record.delivered === true,
    };
  };

  const deadline = nowImpl() + timeoutMs;
  // RC-3: a cancelled wait returns without a result. Watch-abort/timeout paths
  // do not consume; if consume is in flight, consumption may already have
  // committed. The request is not cancelled, committed delivery is not rolled
  // back, and a later wait returns the persisted outcome without another
  // delivery; otherwise the request remains pending.
  if (signal?.aborted) return { status: "cancelled", requestId };
  let record = await showRecord();
  if (signal?.aborted) return { status: "cancelled", requestId };
  if (record.reply) return consumeRecord(record);

  const remaining = deadline - nowImpl();
  if (remaining <= 0) {
    // EXT-4c: "no outcome yet" WITHOUT consuming — the request stays pending.
    return { status: "timeout", requestId };
  }

  let watched;
  try {
    watched = await blockUntilReplyImpl({
      mailboxDir,
      requestId,
      timeoutMs: remaining,
      signal,
      runMailbox: runMailboxImpl,
    });
  } catch (err) {
    if (signal?.aborted) return { status: "cancelled", requestId };
    if (err?.timedOut) throw new WaitError(err.message, { kind: "error" });
    throw err;
  }
  if (signal?.aborted) return { status: "cancelled", requestId };
  if (watched?.code !== 0 && watched?.code !== 5) {
    const detail = (watched?.stderr || watched?.stdout || "").trim();
    throw new WaitError(`mailbox watch failed (exit ${watched?.code}): ${detail}`, {
      kind: exitToKind(watched?.code),
    });
  }

  // The final show settles reply-versus-deadline races and keeps consume/error
  // handling on the existing path. A watch timeout is not consumed.
  record = await showRecord();
  if (signal?.aborted) return { status: "cancelled", requestId };
  if (record.reply) return consumeRecord(record);
  if (watched.code === 5 || nowImpl() >= deadline) {
    return { status: "timeout", requestId };
  }
  throw new WaitError(`mailbox watch returned without a reply for ${requestId}`);
}

/**
 * Resolve the waiting pane's own requester identity the same way
 * agent_request does: from the pane's bound session identity. Fail-fast
 * (decision 015) when the pane is unbound — no silent "anonymous" fallback.
 */
export async function resolveRequesterIdentity({ mailboxDir, paneName }) {
  if (!mailboxDir) throw new WaitError("mailboxDir required");
  if (!paneName) {
    throw new WaitError(
      "requester identity required: no pane name (AGENT_PANE, HERDR_PANE_ID, or HC_TERMINAL_ID) is set for this pane; the agent must run in a pane that has started before it can wait",
    );
  }
  const own = await resolvePane({ mailboxDir, paneName });
  if (!own || !own.sessionId) {
    throw new WaitError(
      `requester identity required: pane "${paneName}" has no bound session identity; the agent must run in a pane that has started (AGENT_PANE, HERDR_PANE_ID, or HC_TERMINAL_ID set) before it can wait`,
    );
  }
  return own.sessionId;
}
