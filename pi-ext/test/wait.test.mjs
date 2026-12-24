// Behavioral tests for pi-extension agent_wait, mapped to the issue-144
// feature. The mailbox CLI is exercised as a real subprocess against a temp
// store (decision 011 integration boundary). Wait semantics: one blocking
// watcher without LLM rounds (MS-2), immediate return on an already-persisted
// outcome (EXT-2a), and timeout without consuming (EXT-4c).

import { spawn } from "node:child_process";
import test from "node:test";
import assert from "node:assert/strict";
import { access, mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { bindPane } from "../agent-mailbox/identity.mjs";
import { dispatchRequest, runMailbox } from "../agent-mailbox/request.mjs";
import { replyOutcome } from "../agent-mailbox/reply.mjs";
import { waitForOutcome, WaitError, resolveRequesterIdentity } from "../agent-mailbox/wait.mjs";

async function setup() {
  const mailboxDir = await mkdtemp(join(tmpdir(), "agent-mailbox-wait-"));
  await bindPane({ mailboxDir, paneName: "worker-b", sessionId: "sess-worker-b" });
  const { requestId } = await dispatchRequest({
    mailboxDir,
    worker: "worker-b",
    instruction: "run the acceptance checks",
    requesterIdentity: "sess-requester-a",
  });
  return { mailboxDir, requestId };
}

async function startLockHolder(mailboxDir, requestId) {
  const storeUrl = new URL("../../mailbox/lib/store.mjs", import.meta.url).href;
  const holder = spawn(
    process.execPath,
    [
      "--input-type=module",
      "-e",
      `
        import { withLock } from ${JSON.stringify(storeUrl)};
        await withLock(${JSON.stringify(mailboxDir)}, ${JSON.stringify(requestId)}, async () => {
          console.log("locked");
          await new Promise((resolve) => process.stdin.once("data", resolve));
        });
      `,
    ],
    { stdio: ["pipe", "pipe", "pipe"] },
  );
  let stderr = "";
  holder.stderr.on("data", (chunk) => {
    stderr += chunk;
  });
  const exited = new Promise((resolve) => holder.once("exit", resolve));
  await new Promise((resolve, reject) => {
    holder.stdout.once("data", resolve);
    holder.once("error", reject);
    holder.once("exit", (code) => {
      reject(new Error("lock holder exited before locking (" + code + "): " + stderr));
    });
  });
  return {
    release: async () => {
      holder.stdin.end("release");
      await exited;
    },
  };
}

async function waitForNotification(filePath, timeoutMs = 2_000) {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    try {
      await access(filePath);
      return;
    } catch (err) {
      if (err.code !== "ENOENT") throw err;
    }
    if (Date.now() >= deadline) {
      throw new Error(`SC-1: consume child did not confirm lock wait within ${timeoutMs}ms`);
    }
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
}

/**
 * Claim block (unit-004):
 *   claim id: mailbox-ext-SC-2/2
 *   claim: agent_wait blocks without polling the LLM (MS-2)
 *   scenario: Given a dispatched request with no outcome yet
 *     When pane A calls agent_wait(requestId, timeout)
 *     Then the call blocks without consuming LLM rounds
 *     And when B replies, the wait returns the outcome
 */
/**
 * Claim block (R1.F3):
 *   claim id: mailbox-ext-SC-5/5
 *   claim: A observes the structured outcome (DONE | NEEDS_INPUT | BLOCKED | FAILED)
 *     and proceeds
 *   scenario: Given a dispatched request whose worker persisted a reply with a
 *     structured status
 *     When A calls agent_wait and the outcome is observed
 *     Then the wait returns the outcome carrying exactly that status and report
 */
/**
 * claim: issue-144-SC-3/3/reply-during-blocked-wait
 * claim text: a pending wait remains blocked until a reply or deadline
 * scenario: Scenario: Reply during a blocked wait is returned
 *   Given a dispatched request with no outcome persisted
 *   When the wait is blocked and a reply persists before the deadline
 *   Then the wait returns that outcome
 */
/**
 * claim: issue-144-SC-4/4/reply-during-blocked-wait
 * claim text: the persisted reply is consumed and returned through agent_wait
 * scenario: Scenario: Reply during a blocked wait is consumed exactly once
 *   Given a dispatched request with no outcome persisted
 *   When a reply persists during the blocked wait and the wait consumes it
 *   Then exactly one delivered attempt is recorded for that blocked-wait path
 *   And repeated consumption does not create another delivered attempt
 */
test("SC-2/2: wait uses one block-until-reply watcher and returns the outcome", async () => {
  const { mailboxDir, requestId } = await setup();

  let releaseReply;
  const replyGate = new Promise((resolve) => {
    releaseReply = resolve;
  });
  let notifyWatchStarted;
  const watchStarted = new Promise((resolve) => {
    notifyWatchStarted = resolve;
  });
  let completed = false;
  let watchCalls = 0;
  const waitPromise = waitForOutcome({
    mailboxDir,
    requestId,
    requesterIdentity: "sess-requester-a",
    timeoutMs: 5_000,
    blockUntilReplyImpl: async ({ timeoutMs }) => {
      watchCalls += 1;
      assert.ok(timeoutMs > 0 && timeoutMs <= 5_000);
      notifyWatchStarted();
      await replyGate;
      await replyOutcome({
        mailboxDir,
        requestId,
        status: "DONE",
        report: "checks pass, 17/17",
        workerIdentity: "sess-worker-b",
      });
      return { code: 0, stdout: "", stderr: "" };
    },
  });
  waitPromise.then(
    () => {
      completed = true;
    },
    () => {
      completed = true;
    },
  );
  await watchStarted;
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(completed, false, "wait must remain blocked until the reply gate opens");
  releaseReply();
  const result = await waitPromise;

  assert.equal(watchCalls, 1);
  assert.equal(result.status, "outcome");
  assert.equal(result.reply.status, "DONE");
  assert.equal(result.reply.report, "checks pass, 17/17");

  // Repeated consumption on the blocked-wait path remains exactly once.
  const repeated = await waitForOutcome({
    mailboxDir,
    requestId,
    requesterIdentity: "sess-requester-a",
    timeoutMs: 5_000,
  });
  assert.equal(repeated.status, "outcome");
  assert.equal(repeated.reply.status, "DONE");

  const show = await runMailbox({ mailboxDir, args: ["show", "--id", requestId] });
  const record = JSON.parse(show.stdout);
  assert.equal(record.delivered, true);
  assert.equal(record.deliveryAttempts.at(-1).requester, "sess-requester-a");
  assert.equal(record.deliveryAttempts.filter((attempt) => attempt.result === "delivered").length, 1);
});

/**
 * Claim block (unit-004):
 *   claim id: mailbox-ext-EXT-2/EXT-2a
 *   claim: Reply before wait returns immediately (EXT-2a)
 *   scenario: Given B replied before A called agent_wait
 *     When A calls agent_wait(requestId, timeout)
 *     Then the wait returns immediately with the already-persisted outcome
 */
/**
 * claim: issue-144-SC-2/2/outcome-persisted-before-wait
 * claim text: checks whether the outcome is already persisted; the outcome is returned
 * scenario: Scenario: Already persisted outcome returns without blocking
 *   Given a request whose outcome is already persisted
 *   When a wait starts for that request
 *   Then the outcome is returned immediately without blocking
 */
/**
 * claim: issue-144-EXT-2/E2/outcome-persisted-before-wait
 * claim text: an outcome that predates the wait returns immediately
 * scenario: Scenario: Already persisted outcome returns without blocking
 *   Given a request whose outcome is already persisted
 *   When a wait starts for that request
 *   Then the outcome is returned immediately without blocking
 */
test("EXT-2/EXT-2a: outcome persisted before the wait returns immediately, first probe", async () => {
  const { mailboxDir, requestId } = await setup();
  await replyOutcome({
    mailboxDir,
    requestId,
    status: "NEEDS_INPUT",
    report: "need the OAS file path",
    workerIdentity: "sess-worker-b",
  });

  const result = await waitForOutcome({
    mailboxDir,
    requestId,
    requesterIdentity: "sess-requester-a",
    timeoutMs: 5_000,
    blockUntilReplyImpl: async () => {
      assert.fail("EXT-2a: no watcher may start when the outcome is already persisted");
    },
  });

  assert.equal(result.status, "outcome");
  assert.equal(result.reply.status, "NEEDS_INPUT");
  assert.equal(result.delivered, false); // not yet delivered when first seen
});

/**
 * Claim block (unit-004):
 *   claim id: mailbox-ext-EXT-4/EXT-4c
 *   claim: Wait timeout leaves the request pending (EXT-4c)
 *   scenario: When agent_wait(requestId, timeout) times out with no reply
 *     persisted
 *     Then the call returns "no outcome yet" without consuming the reply
 *     And the request stays pending and a later wait still receives the
 *     outcome
 */
/**
 * claim: issue-144-SC-3/3/deadline-without-consume
 * claim text: a pending wait blocks until a reply or deadline
 * scenario: Scenario: Deadline returns timeout without consume
 *   Given a wait is blocked and no outcome is persisted
 *   When the deadline passes before a reply persists
 *   Then the caller receives timeout with exit 5 and status "timeout"
 *   And the request remains pending without being consumed
 */
/**
 * claim: issue-144-EXT-3/E3/deadline-without-consume
 * claim text: deadline returns timeout without consuming the request
 * scenario: Scenario: Deadline returns timeout without consume
 *   Given a wait is blocked and no outcome is persisted
 *   When the deadline passes before a reply persists
 *   Then the caller receives timeout with exit 5 and status "timeout"
 *   And the request remains pending without being consumed
 */
test("EXT-4/EXT-4c: timeout returns no-outcome without consuming; a later wait still gets the outcome", async () => {
  const { mailboxDir, requestId } = await setup();

  let watchTimeoutMs;
  const timedOut = await waitForOutcome({
    mailboxDir,
    requestId,
    requesterIdentity: "sess-requester-a",
    timeoutMs: 5_000,
    blockUntilReplyImpl: async ({ timeoutMs }) => {
      watchTimeoutMs = timeoutMs;
      return { code: 5, stdout: "", stderr: "watch timed out" };
    },
  });
  assert.equal(timedOut.status, "timeout");
  assert.ok(watchTimeoutMs > 0 && watchTimeoutMs <= 5_000);

  // No consume happened: the record is still undelivered and reply-less.
  let show = await runMailbox({ mailboxDir, args: ["show", "--id", requestId] });
  let record = JSON.parse(show.stdout);
  assert.equal(record.reply, null);
  assert.equal(record.delivered, false);
  assert.deepEqual(record.deliveryAttempts, []);

  // Later, B replies; the subsequent wait still receives the outcome.
  await replyOutcome({
    mailboxDir,
    requestId,
    status: "DONE",
    report: "late but delivered",
    workerIdentity: "sess-worker-b",
  });
  const second = await waitForOutcome({
    mailboxDir,
    requestId,
    requesterIdentity: "sess-requester-a",
    timeoutMs: 5_000,
  });
  assert.equal(second.status, "outcome");
  assert.equal(second.reply.report, "late but delivered");
});

/**
 * claim: issue-144-EXT-4/E4/abort-during-watch
 * claim text: aborting a blocked wait leaves the request pending and unconsumed
 * scenario: Scenario: Cancel a blocked wait
 *   Given a wait is blocked on a pending request
 *   When the wait is aborted
 *   Then the wait returns cancelled
 *   And the request stays pending and unconsumed
 */
test("issue-144 EXT-4: abort during a real watch returns cancelled without consume", async () => {
  const { mailboxDir, requestId } = await setup();
  const controller = new AbortController();
  let notifyWatchStarted;
  const watchStarted = new Promise((resolve) => {
    notifyWatchStarted = resolve;
  });
  let watchOptions;
  let watchCalls = 0;
  const notifyingRunner = (options) => {
    if (options.args[0] === "watch") {
      watchCalls += 1;
      watchOptions = options;
      notifyWatchStarted();
    }
    return runMailbox(options);
  };

  const waitPromise = waitForOutcome({
    mailboxDir,
    requestId,
    requesterIdentity: "sess-requester-a",
    timeoutMs: 5_000,
    signal: controller.signal,
    runMailbox: notifyingRunner,
  });
  await watchStarted;
  assert.equal(watchOptions.timeoutMs, 0, "watch must exempt the ordinary child timeout");
  const abortedAt = Date.now();
  controller.abort();
  const result = await waitPromise;

  assert.ok(Date.now() - abortedAt < 2_000, "abort must kill the watcher instead of waiting for its deadline");
  assert.equal(watchCalls, 1);
  assert.equal(result.status, "cancelled");
  assert.equal(result.reply, undefined);
  const shown = await runMailbox({ mailboxDir, args: ["show", "--id", requestId] });
  const record = JSON.parse(shown.stdout);
  assert.equal(record.state, "dispatched");
  assert.equal(record.reply, null);
  assert.deepEqual(record.deliveryAttempts, []);
});

test("wait consumes exactly once: repeated waits on the same delivered outcome are a mailbox no-op", async () => {
  const { mailboxDir, requestId } = await setup();
  await replyOutcome({
    mailboxDir,
    requestId,
    status: "FAILED",
    report: "boom",
    workerIdentity: "sess-worker-b",
  });

  const first = await waitForOutcome({
    mailboxDir,
    requestId,
    requesterIdentity: "sess-requester-a",
    timeoutMs: 5_000,
  });
  assert.equal(first.reply.status, "FAILED");

  const second = await waitForOutcome({
    mailboxDir,
    requestId,
    requesterIdentity: "sess-requester-a",
    timeoutMs: 5_000,
  });
  assert.equal(second.reply.status, "FAILED");
  assert.equal(second.delivered, true);

  const show = await runMailbox({ mailboxDir, args: ["show", "--id", requestId] });
  const record = JSON.parse(show.stdout);
  const deliveries = record.deliveryAttempts.filter((a) => a.result === "delivered");
  assert.equal(deliveries.length, 1); // exactly-once delivery, no duplicates
});

test("wait on an unknown requestId surfaces the mailbox not-found rejection", async () => {
  const mailboxDir = await mkdtemp(join(tmpdir(), "agent-mailbox-wait-"));
  await assert.rejects(
    waitForOutcome({
      mailboxDir,
      requestId: "req-unknown",
      requesterIdentity: "sess-requester-a",
      timeoutMs: 100,
    }),
    (err) => err instanceof WaitError && err.kind === "not-found",
  );
});

// R1.F2: anonymous fail-fast — no pane name, or a pane without a bound
// session identity, rejects instead of proceeding as "anonymous".
test("resolveRequesterIdentity fails fast for unbound panes", async () => {
  const mailboxDir = await mkdtemp(join(tmpdir(), "agent-mailbox-wait-"));
  await assert.rejects(
    resolveRequesterIdentity({ mailboxDir, paneName: null }),
    (err) => err instanceof WaitError && /no pane name/.test(err.message),
  );
  await assert.rejects(
    resolveRequesterIdentity({ mailboxDir, paneName: "nobody" }),
    (err) =>
      err instanceof WaitError &&
      /pane "nobody" has no bound session identity/.test(err.message),
  );
  await bindPane({ mailboxDir, paneName: "pane-a", sessionId: "sess-a" });
  assert.equal(
    await resolveRequesterIdentity({ mailboxDir, paneName: "pane-a" }),
    "sess-a",
  );
});

/**
 * Claim block (unit-007, R1.F7):
 *   claim id: mailbox-ext-R1.F7/2
 *   claim: waitForOutcome maps a timed-out mailbox child to a WaitError
 *   scenario: When the mailbox child invoked by the wait times out
 *     Then waitForOutcome rejects with a WaitError (kind "error"), not a raw
 *     RequestError, and other injected rejections still propagate unchanged
 */
test("R1.F7: waitForOutcome surfaces a timed-out child as WaitError; other rejections propagate", async () => {
  const mailboxDir = await mkdtemp(join(tmpdir(), "agent-mailbox-wait-"));

  const timeoutErr = new Error("mailbox show timed out after 30000ms; the child process was killed");
  timeoutErr.timedOut = true;
  await assert.rejects(
    waitForOutcome({
      mailboxDir,
      requestId: "req-1",
      requesterIdentity: "sess-a",
      runMailbox: async () => {
        throw timeoutErr;
      },
    }),
    (err) => err instanceof WaitError && err.kind === "error" && /timed out/.test(err.message),
  );

  await assert.rejects(
    waitForOutcome({
      mailboxDir,
      requestId: "req-1",
      requesterIdentity: "sess-a",
      runMailbox: async () => {
        throw new Error("boom");
      },
    }),
    (err) => !(err instanceof WaitError) && /boom/.test(err.message),
  );
});

/**
 * claim: pr-145-review-r1-SC-1/PR145:R1.F3/test_wait_for_outcome_accepts_maximum_timeout
 * claim text: a public wait timeout of 2147483647 ms is accepted without Node timer overflow
 * scenario: Scenario: Supported timeout boundary is explicit
 *   Given a pending request and an injectable clock/timer seam
 *   When the requested timeout is 2147483647
 *   Then the observed result is accepted without Node timer overflow
 *   And no real multi-day wait is required
 */
test("R1.F3: waitForOutcome accepts the maximum injectable timeout boundary", async () => {
  const { mailboxDir, requestId } = await setup();
  let observedTimeout;

  const result = await waitForOutcome({
    mailboxDir,
    requestId,
    requesterIdentity: "sess-requester-a",
    timeoutMs: 2147483647,
    nowImpl: () => 0,
    blockUntilReplyImpl: async ({ timeoutMs }) => {
      observedTimeout = timeoutMs;
      return { code: 5, stdout: "", stderr: "watch timed out" };
    },
  });

  assert.equal(result.status, "timeout");
  assert.equal(observedTimeout, 2147483647);
});

/**
 * claim: pr-145-review-r1-SC-1/PR145:R1.F3/test_wait_for_outcome_rejects_above_maximum_timeout
 * claim text: a public wait timeout of 2147483648 ms raises WaitError before a watcher starts
 * scenario: Scenario: Supported timeout boundary is explicit
 *   Given a pending request and an injectable clock/timer seam
 *   When the requested timeout is 2147483648
 *   Then the observed result is usage rejection before a watcher starts
 *   And no real multi-day wait is required
 */
test("R1.F3: waitForOutcome rejects above the maximum before watcher start", async () => {
  const { mailboxDir, requestId } = await setup();
  let watcherStarted = false;

  await assert.rejects(
    waitForOutcome({
      mailboxDir,
      requestId,
      requesterIdentity: "sess-requester-a",
      timeoutMs: 2147483648,
      nowImpl: () => 0,
      blockUntilReplyImpl: async () => {
        watcherStarted = true;
        return { code: 5, stdout: "", stderr: "watch timed out" };
      },
    }),
    (err) => err instanceof WaitError && /2147483647/.test(err.message),
  );
  assert.equal(watcherStarted, false);
});

/**
 * claim: issue-146-SC-1/1/abort-blocked-consume
 * claim text: aborting a wait while consume is blocked before commitment returns cancelled without an outcome and prevents late delivery
 * scenario: Scenario: Abort while consume is blocked before commitment
 *   Given a dispatched request with a persisted reply
 *   And another process holds the request's per-request lock
 *   And the consume child confirms that it is waiting on the held lock
 *   When the wait is aborted before the lock is released
 *   Then the wait settles with status cancelled before the lock is released
 *   And no outcome is returned
 *   When the external lock holder releases the lock
 *   Then the record remains undelivered
 *   And no delivered attempt is recorded
 */
test("issue-146 SC-1: abort while consume is blocked before commitment", async () => {
  const { mailboxDir, requestId } = await setup();
  await replyOutcome({
    mailboxDir,
    requestId,
    status: "DONE",
    report: "blocked consume",
    workerIdentity: "sess-worker-b",
  });
  const holder = await startLockHolder(mailboxDir, requestId);
  const controller = new AbortController();
  const notifyPath = join(mailboxDir, `consume-lock-wait-${requestId}.notify`);
  const previousNotifyPath = process.env.MAILBOX_LOCK_WAIT_NOTIFY;
  process.env.MAILBOX_LOCK_WAIT_NOTIFY = notifyPath;
  let waitPromise;
  try {
    waitPromise = waitForOutcome({
      mailboxDir,
      requestId,
      requesterIdentity: "sess-requester-a",
      timeoutMs: 5_000,
      signal: controller.signal,
    });
    waitPromise.catch(() => {});
    await waitForNotification(notifyPath);
    controller.abort();
    let timer;
    const earlyResult = await Promise.race([
      waitPromise,
      new Promise((resolve) => {
        timer = setTimeout(() => resolve(null), 2_000);
      }),
    ]);
    clearTimeout(timer);
    assert.ok(earlyResult, "SC-1: wait did not settle cancelled before lock release");
    assert.equal(earlyResult.status, "cancelled");
    assert.equal(earlyResult.reply, undefined);
  } finally {
    if (previousNotifyPath === undefined) delete process.env.MAILBOX_LOCK_WAIT_NOTIFY;
    else process.env.MAILBOX_LOCK_WAIT_NOTIFY = previousNotifyPath;
    await holder.release();
    if (waitPromise) await waitPromise.catch(() => {});
    await rm(notifyPath, { force: true });
  }

  const shown = await runMailbox({ mailboxDir, args: ["show", "--id", requestId] });
  const record = JSON.parse(shown.stdout);
  assert.equal(record.delivered, false);
  assert.deepEqual(record.deliveryAttempts, []);
});

/**
 * claim: issue-146-SC-2/2/abort-post-commit
 * claim text: aborting after consume commits but before result processing returns cancelled without an outcome while retaining exactly-once delivery and later persisted-outcome recovery
 * scenario: Scenario: Abort after consume commits but before its result is processed
 *   Given a dispatched request with a persisted reply
 *   And consume has committed its delivery successfully
 *   When abort is observed before waitForOutcome processes the consume result
 *   Then the wait returns status cancelled without an outcome
 *   And the record retains its exactly-once delivered history
 *   And a later un-aborted wait returns the persisted outcome without another delivery
 */
test("issue-146 SC-2: abort after consume commits but before result processing", async () => {
  const { mailboxDir, requestId } = await setup();
  await replyOutcome({
    mailboxDir,
    requestId,
    status: "DONE",
    report: "post-commit abort",
    workerIdentity: "sess-worker-b",
  });
  const controller = new AbortController();
  let notifyConsumeCommitted;
  const consumeCommitted = new Promise((resolve) => {
    notifyConsumeCommitted = resolve;
  });
  let releaseConsumeResult;
  const consumeResultGate = new Promise((resolve) => {
    releaseConsumeResult = resolve;
  });
  const gatingRunner = async (options) => {
    const result = await runMailbox(options);
    if (options.args[0] === "consume") {
      notifyConsumeCommitted();
      await consumeResultGate;
    }
    return result;
  };
  const waitPromise = waitForOutcome({
    mailboxDir,
    requestId,
    requesterIdentity: "sess-requester-a",
    timeoutMs: 5_000,
    signal: controller.signal,
    runMailbox: gatingRunner,
  });
  waitPromise.catch(() => {});
  try {
    await consumeCommitted;
    const committedRecord = JSON.parse(
      (await runMailbox({ mailboxDir, args: ["show", "--id", requestId] })).stdout,
    );
    assert.equal(committedRecord.delivered, true);
    controller.abort();
  } finally {
    releaseConsumeResult();
  }

  const result = await waitPromise;
  assert.equal(result.status, "cancelled");
  assert.equal(result.reply, undefined);
  const shown = await runMailbox({ mailboxDir, args: ["show", "--id", requestId] });
  const record = JSON.parse(shown.stdout);
  assert.equal(record.delivered, true);
  assert.equal(record.deliveryAttempts.filter((attempt) => attempt.result === "delivered").length, 1);

  const later = await waitForOutcome({
    mailboxDir,
    requestId,
    requesterIdentity: "sess-requester-a",
    timeoutMs: 5_000,
  });
  assert.equal(later.status, "outcome");
  assert.equal(later.reply.status, "DONE");
  const afterLater = JSON.parse(
    (await runMailbox({ mailboxDir, args: ["show", "--id", requestId] })).stdout,
  );
  assert.equal(afterLater.deliveryAttempts.filter((attempt) => attempt.result === "delivered").length, 1);
});
