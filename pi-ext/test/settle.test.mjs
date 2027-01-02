// Behavioral tests for pi-extension unit-006 (settle-without-reply-detection),
// mapped to .todo/specs/issue-42.feature. The mailbox CLI is exercised as a
// real subprocess against a temp store (decision 011 integration boundary).
// Settle semantics: a worker session that settles without agent_reply resolves
// pending waits and queued follow-ups with an explicit "stopped without a
// result" outcome — never DONE — and the request stays inspectable (EXT-3a).

import assert from "node:assert/strict";
import { mkdtemp, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { probeDeliveries } from "../agent-mailbox/delivery.mjs";

import { bindPane } from "../agent-mailbox/identity.mjs";
import { replyOutcome } from "../agent-mailbox/reply.mjs";
import { dispatchRequest, runMailbox } from "../agent-mailbox/request.mjs";
import {
	STOPPED_REPORT,
	settlePendingOnShutdown,
} from "../agent-mailbox/settle.mjs";
import { waitForOutcome } from "../agent-mailbox/wait.mjs";
import { withinExternalGuard } from "./external-guard.mjs";

async function setup() {
	const mailboxDir = await mkdtemp(join(tmpdir(), "agent-mailbox-settle-"));
	await bindPane({
		mailboxDir,
		paneName: "worker-b",
		sessionId: "sess-worker-b",
	});
	const { requestId } = await dispatchRequest({
		mailboxDir,
		worker: "worker-b",
		instruction: "run the acceptance checks",
		requesterIdentity: "sess-requester-a",
	});
	return { mailboxDir, requestId };
}

/**
 * claim: issue-150-EXT-4/E4a-settle/settle-enumeration-failure-is-fail-open
 * claim text: an enumeration failure settles nothing without surfacing a new error
 * scenario: Scenario: Settle preserves fail-open enumeration behavior
 *   Given a settle sweep receives an enumeration failure
 *   When the sweep runs
 *   Then it settles nothing without surfacing a new error
 */
test("settle enumeration failure is fail-open", async () => {
	const root = await mkdtemp(join(tmpdir(), "agent-mailbox-settle-"));
	const mailboxDir = join(root, "not-a-directory");
	await writeFile(mailboxDir, "not a directory");

	const result = await settlePendingOnShutdown({
		mailboxDir,
		workerIdentity: "sess-worker-b",
	});

	assert.deepEqual(result, { settled: [] });
});

// claim: pr-151-review-r1-EXT-1/PR151:R1.F2/r1_f2_settle_returns_no_settlements_on_timeout
// claim text: settle returns no settlements and sends no reply when enumeration exceeds its bound
// scenario: Scenario: R1.F2: settle returns no settlements when enumeration exceeds its bound
//   Given a caller-supplied enumeration that never completes
//   And a short injected enumeration bound with a longer external test guard
//   When settle enumerates request records
//   Then settle returns no settlements within the external guard
//   And no reply command is sent
test("R1.F2: settle returns no settlements when enumeration exceeds its bound", async () => {
	const mailboxDir = await mkdtemp(
		join(tmpdir(), "agent-mailbox-settle-timeout-"),
	);
	const commands = [];
	const result = await withinExternalGuard(
		settlePendingOnShutdown({
			mailboxDir,
			workerIdentity: "sess-worker-b",
			listOperation: () => new Promise(() => {}),
			listTimeoutMs: 25,
			runMailbox: async ({ args }) => {
				commands.push(args);
				return { code: 1, stdout: "", stderr: "unexpected" };
			},
		}),
		"settle enumeration",
	);

	assert.deepEqual(result, { settled: [] });
	assert.deepEqual(commands, []);
});

// claim: pr-151-review-r1-SC-1/PR151:R1.F1/r1_f1_settle_delegates_to_shared_list
// claim text: settle consumes the sentinel structured record through the caller-supplied shared operation without a list subprocess
// scenario: Scenario: R1.F1: settle delegates enumeration to the shared list operation
//   Given a caller-supplied shared operation returns a structured sentinel record
//   And the mailbox runner records every command
//   When settle enumerates request records
//   Then settle consumes the sentinel structured record
//   And the shared operation receives the resolved directory and pendingOnly false
//   And the runner log contains no list command
test("R1.F1: settle delegates enumeration to the shared list operation", async () => {
	const mailboxDir = await mkdtemp(join(tmpdir(), "agent-mailbox-settle-f1-"));
	const requestId = "sentinel-settle";
	const listCalls = [];
	const commands = [];
	const record = {
		requestId,
		requester: "sess-requester-a",
		worker: "sess-worker-b",
		state: "dispatched",
		reply: null,
		delivered: false,
	};

	const result = await settlePendingOnShutdown({
		mailboxDir,
		workerIdentity: "sess-worker-b",
		listOperation: async (dir, options) => {
			listCalls.push({ dir, options });
			return { records: [record], warnings: [] };
		},
		runMailbox: async ({ args }) => {
			commands.push(args);
			if (args[0] === "list") throw new Error("list subprocess is forbidden");
			if (args[0] === "show") {
				return { code: 0, stdout: JSON.stringify(record), stderr: "" };
			}
			if (args[0] === "reply") {
				return { code: 0, stdout: "reply recorded", stderr: "" };
			}
			throw new Error(`unexpected mailbox command: ${args.join(" ")}`);
		},
	});

	assert.deepEqual(listCalls, [
		{ dir: mailboxDir, options: { pendingOnly: false } },
	]);
	assert.deepEqual(result, {
		settled: [requestId],
		skipped: { cancelled: 0, failed: 0 },
	});
	assert.ok(commands.some((args) => args[0] === "show"));
	assert.ok(commands.some((args) => args[0] === "reply"));
	assert.equal(
		commands.some((args) => args[0] === "list"),
		false,
	);
});

/**
 * claim: issue-150-EXT-2b/E2b-settle/settle-damaged-file-warning-is-not-surfaced
 * claim text: a successful settle enumeration ignores damaged-file warnings
 * scenario: Scenario: Settle success path does not surface damaged-file warnings
 *   Given a successful settle list result contains damaged-file warnings
 *   When the sweep completes
 *   Then the warnings are not surfaced as tool errors or success-path output
 */
test("settle does not surface damaged-file warnings", async (t) => {
	const { mailboxDir, requestId } = await setup();
	await writeFile(join(mailboxDir, "bad.json"), "garbage{");
	const output = [];
	t.mock.method(console, "error", (...args) => output.push(args.join(" ")));
	t.mock.method(console, "warn", (...args) => output.push(args.join(" ")));

	const result = await settlePendingOnShutdown({
		mailboxDir,
		workerPane: "worker-b",
	});

	assert.deepEqual(result.settled, [requestId]);
	assert.deepEqual(result.skipped, { cancelled: 0, failed: 0 });
	assert.deepEqual(Object.keys(result), ["settled", "skipped"]);
	assert.deepEqual(output, []);
});

/**
 * Claim block (unit-006):
 *   claim id: mailbox-ext-EXT-3/EXT-3a
 *   claim: worker settles without replying — never a false DONE (EXT-3a)
 *   scenario: Given a dispatched request whose worker session settles without
 *     calling agent_reply
 *     When A waits for the outcome
 *     Then the wait resolves with an explicit "stopped without a result"
 *     And the outcome status is not DONE
 */
test("EXT-3/EXT-3a: worker settle without reply resolves the pending wait with 'stopped without a result', never DONE", async () => {
	const { mailboxDir, requestId } = await setup();

	// The worker pane's session ends without agent_reply; its extension sweeps
	// the mailbox on session_shutdown.
	const { settled } = await settlePendingOnShutdown({
		mailboxDir,
		workerPane: "worker-b",
	});
	assert.deepEqual(settled, [requestId]);

	// A waits afterwards: the outcome is persisted, explicit, and not DONE.
	const result = await waitForOutcome({
		mailboxDir,
		requestId,
		requesterIdentity: "sess-requester-a",
		timeoutMs: 5_000,
	});
	assert.equal(result.status, "outcome");
	assert.equal(result.reply.status, "FAILED");
	assert.notEqual(result.reply.status, "DONE");
	assert.match(result.reply.report, /stopped without a result/);
});

test("EXT-3/EXT-3a: a wait already blocked when the worker settles resolves on the settle sweep", async () => {
	const { mailboxDir, requestId } = await setup();

	// A is blocked in the watcher when B's session shuts down mid-wait.
	const waitPromise = waitForOutcome({
		mailboxDir,
		requestId,
		requesterIdentity: "sess-requester-a",
		timeoutMs: 5_000,
		blockUntilReplyImpl: async () => {
			await settlePendingOnShutdown({ mailboxDir, workerPane: "worker-b" });
			return { code: 0, stdout: "", stderr: "" };
		},
	});
	const result = await waitPromise;
	assert.equal(result.status, "outcome");
	assert.equal(result.reply.status, "FAILED");
	assert.match(result.reply.report, /stopped without a result/);
});

test("EXT-3/EXT-3a: a queued follow-up delivery surfaces the stopped-without-result outcome", async () => {
	const { mailboxDir, requestId } = await setup();
	await settlePendingOnShutdown({ mailboxDir, workerPane: "worker-b" });

	const sent = [];
	const { delivered } = await probeDeliveries({
		mailboxDir,
		requesterIdentity: "sess-requester-a",
		sendMessage: (message) => sent.push(message),
	});
	assert.equal(delivered.length, 1);
	assert.equal(delivered[0].requestId, requestId);
	assert.equal(sent.length, 1);
	assert.equal(sent[0].customType, "agent-mailbox-delivery");
	assert.match(sent[0].content, /stopped without a result/);
	assert.match(sent[0].content, /FAILED/);
});

test("settle sweep touches only this worker's unreplied requests and is idempotent", async () => {
	const { mailboxDir, requestId } = await setup();

	// A second request, already replied DONE by the same worker.
	const { requestId: repliedId } = await dispatchRequest({
		mailboxDir,
		worker: "worker-b",
		instruction: "already handled",
		requesterIdentity: "sess-requester-a",
	});
	await replyOutcome({
		mailboxDir,
		requestId: repliedId,
		status: "DONE",
		report: "done earlier",
		workerIdentity: "sess-worker-b",
	});

	// A third request owned by a different worker session.
	await bindPane({
		mailboxDir,
		paneName: "worker-c",
		sessionId: "sess-worker-c",
	});
	const { requestId: otherId } = await dispatchRequest({
		mailboxDir,
		worker: "worker-c",
		instruction: "not mine",
		requesterIdentity: "sess-requester-a",
	});

	const { settled } = await settlePendingOnShutdown({
		mailboxDir,
		workerPane: "worker-b",
	});
	assert.deepEqual(settled, [requestId]);

	// Replied request keeps its DONE outcome; other worker's request untouched.
	const shownReplied = JSON.parse(
		(await runMailbox({ mailboxDir, args: ["show", "--id", repliedId] }))
			.stdout,
	);
	assert.equal(shownReplied.reply.status, "DONE");
	const shownOther = JSON.parse(
		(await runMailbox({ mailboxDir, args: ["show", "--id", otherId] })).stdout,
	);
	assert.equal(shownOther.reply, null);

	// Idempotent: a second sweep settles nothing new; the first outcome stands.
	const second = await settlePendingOnShutdown({
		mailboxDir,
		workerPane: "worker-b",
	});
	assert.deepEqual(second.settled, []);
	const shown = JSON.parse(
		(await runMailbox({ mailboxDir, args: ["show", "--id", requestId] }))
			.stdout,
	);
	assert.equal(shown.reply.report, STOPPED_REPORT);
});

test("settle sweep with no bound identity or empty mailbox settles nothing", async () => {
	const mailboxDir = await mkdtemp(
		join(tmpdir(), "agent-mailbox-settle-empty-"),
	);
	const none = await settlePendingOnShutdown({
		mailboxDir,
		workerPane: "nobody",
	});
	assert.deepEqual(none.settled, []);
	const noDir = await settlePendingOnShutdown({
		mailboxDir: "",
		workerPane: "worker-b",
	});
	assert.deepEqual(noDir.settled, []);
});

/**
 * Regression test (R1.F1): a cancelled record must not abort the settle
 * sweep. Cancel is terminal (decision 014) — it binds no outcome, so the
 * sweep skips it without attempting a reply and continues settling the
 * remaining unreplied requests owned by this worker.
 */
test("R1.F1: settle sweep skips cancelled records and still settles later unreplied requests", async () => {
	const { mailboxDir, requestId } = await setup();

	// A second owned request that gets cancelled before the sweep.
	const { requestId: cancelledId } = await dispatchRequest({
		mailboxDir,
		worker: "worker-b",
		instruction: "cancelled before shutdown",
		requesterIdentity: "sess-requester-a",
	});
	const cancel = await runMailbox({
		mailboxDir,
		args: ["cancel", "--id", cancelledId],
	});
	assert.equal(cancel.code, 0, `cancel should succeed: ${cancel.stderr}`);

	const { settled, skipped } = await settlePendingOnShutdown({
		mailboxDir,
		workerPane: "worker-b",
	});

	// The sweep did not abort: the later unreplied request is settled and the
	// cancelled record is reported as skipped.
	assert.deepEqual(settled, [requestId]);
	assert.deepEqual(skipped, { cancelled: 1, failed: 0 });

	// The cancelled record stays terminal: no reply was forced onto it.
	const shown = JSON.parse(
		(await runMailbox({ mailboxDir, args: ["show", "--id", cancelledId] }))
			.stdout,
	);
	assert.equal(shown.state, "cancelled");
	assert.equal(shown.reply, null);

	// The non-cancelled request got the stopped-without-result outcome.
	const settledShown = JSON.parse(
		(await runMailbox({ mailboxDir, args: ["show", "--id", requestId] }))
			.stdout,
	);
	assert.equal(settledShown.reply.status, "FAILED");
	assert.match(settledShown.reply.report, /stopped without a result/);
});
