// Behavioral tests for pi-extension unit-005 (delivery timing), mapped to
// .todo/specs/issue-42.feature. The mailbox CLI is exercised as a real
// subprocess against a temp store (decision 011 integration boundary).
// Delivery semantics: a settled reply that arrives outside agent_wait starts
// exactly one follow-up round attributed to the worker as a custom message
// (MS-4), queued at turn boundaries with no mid-run steering (EXT-4a), and
// duplicate notifications never produce a duplicate continuation (EXT-4b).

import assert from "node:assert/strict";
import { mkdtemp, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import {
	createDeliveryHooks,
	deliveryMessage,
	probeDeliveries,
} from "../agent-mailbox/delivery.mjs";

import { bindPane } from "../agent-mailbox/identity.mjs";
import { replyOutcome } from "../agent-mailbox/reply.mjs";
import { dispatchRequest, runMailbox } from "../agent-mailbox/request.mjs";
import { withinExternalGuard } from "./external-guard.mjs";

async function setup({ status = "DONE", report = "checks pass, 17/17" } = {}) {
	const mailboxDir = await mkdtemp(join(tmpdir(), "agent-mailbox-delivery-"));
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
	// B settles while A is idle: the reply is persisted but not delivered —
	// agent_wait never ran, so nothing consumed it yet.
	await replyOutcome({
		mailboxDir,
		requestId,
		status,
		report,
		workerIdentity: "sess-worker-b",
	});
	return { mailboxDir, requestId };
}

/**
 * claim: issue-150-EXT-4/E4a-delivery/delivery-enumeration-failure-is-fail-open
 * claim text: an enumeration failure returns no deliveries without surfacing a tool error
 * scenario: Scenario: Delivery preserves fail-open enumeration behavior
 *   Given a delivery probe receives an enumeration failure
 *   When the probe runs
 *   Then it returns no deliveries without surfacing a tool error
 */
test("delivery enumeration failure is fail-open", async () => {
	const root = await mkdtemp(join(tmpdir(), "agent-mailbox-delivery-"));
	const mailboxDir = join(root, "not-a-directory");
	await writeFile(mailboxDir, "not a directory");

	const sent = [];
	const result = await probeDeliveries({
		mailboxDir,
		requesterIdentity: "sess-requester-a",
		sendMessage: (message) => sent.push(message),
	});

	assert.deepEqual(result, { delivered: [] });
	assert.equal(sent.length, 0);
});

// claim: pr-151-review-r1-EXT-1/PR151:R1.F2/r1_f2_delivery_returns_no_deliveries_on_timeout
// claim text: delivery returns no deliveries and sends no follow-up when enumeration exceeds its bound
// scenario: Scenario: R1.F2: delivery returns no deliveries when enumeration exceeds its bound
//   Given a caller-supplied enumeration that never completes
//   And a short injected enumeration bound with a longer external test guard
//   When delivery enumerates request records
//   Then delivery returns no deliveries within the external guard
//   And no follow-up message is sent
test("R1.F2: delivery returns no deliveries when enumeration exceeds its bound", async () => {
	const mailboxDir = await mkdtemp(
		join(tmpdir(), "agent-mailbox-delivery-timeout-"),
	);
	const sent = [];
	const result = await withinExternalGuard(
		probeDeliveries({
			mailboxDir,
			requesterIdentity: "sess-requester-a",
			listOperation: () => new Promise(() => {}),
			listTimeoutMs: 25,
			sendMessage: (message) => sent.push(message),
		}),
		"delivery enumeration",
	);

	assert.deepEqual(result, { delivered: [] });
	assert.equal(sent.length, 0);
});

// claim: pr-151-review-r1-SC-1/PR151:R1.F1/r1_f1_delivery_delegates_to_shared_list
// claim text: delivery consumes the sentinel structured record from the caller-supplied shared operation without a list subprocess
// scenario: Scenario: R1.F1: delivery delegates enumeration to the shared list operation
//   Given a caller-supplied shared operation returns a structured sentinel record
//   And the mailbox runner records every command
//   When delivery enumerates request records
//   Then delivery consumes the sentinel structured record
//   And the shared operation receives the resolved directory and pendingOnly false
//   And the runner log contains no list command
test("R1.F1: delivery delegates enumeration to the shared list operation", async () => {
	const mailboxDir = await mkdtemp(
		join(tmpdir(), "agent-mailbox-delivery-f1-"),
	);
	const requestId = "sentinel-delivery";
	const listCalls = [];
	const commands = [];
	const sent = [];
	const record = {
		requestId,
		requester: "sess-requester-a",
		worker: "sess-worker-b",
		state: "dispatched",
		reply: { status: "DONE", report: "sentinel" },
		delivered: false,
	};

	const result = await probeDeliveries({
		mailboxDir,
		requesterIdentity: "sess-requester-a",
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
			if (args[0] === "consume") {
				return {
					code: 0,
					stdout: `delivered reply for ${requestId}: DONE — sentinel`,
					stderr: "",
				};
			}
			throw new Error(`unexpected mailbox command: ${args.join(" ")}`);
		},
		sendMessage: (message) => sent.push(message),
	});

	assert.deepEqual(listCalls, [
		{ dir: mailboxDir, options: { pendingOnly: false } },
	]);
	assert.deepEqual(
		result.delivered.map((delivery) => delivery.requestId),
		[requestId],
	);
	assert.equal(sent.length, 1);
	assert.equal(sent[0].details.requestId, requestId);
	assert.ok(commands.some((args) => args[0] === "show"));
	assert.ok(commands.some((args) => args[0] === "consume"));
	assert.equal(
		commands.some((args) => args[0] === "list"),
		false,
	);
});

/**
 * claim: issue-150-EXT-2b/E2b-delivery/delivery-damaged-file-warning-is-not-surfaced
 * claim text: a successful delivery enumeration ignores damaged-file warnings
 * scenario: Scenario: Delivery success path does not surface damaged-file warnings
 *   Given a successful delivery list result contains damaged-file warnings
 *   When the delivery probe completes
 *   Then the warnings are not surfaced as tool errors or success-path output
 */
test("delivery does not surface damaged-file warnings", async (t) => {
	const { mailboxDir } = await setup();
	await writeFile(join(mailboxDir, "bad.json"), "garbage{");
	const output = [];
	t.mock.method(console, "error", (...args) => output.push(args.join(" ")));
	t.mock.method(console, "warn", (...args) => output.push(args.join(" ")));

	const sent = [];
	const result = await probeDeliveries({
		mailboxDir,
		requesterIdentity: "sess-requester-a",
		sendMessage: (message) => sent.push(message),
	});

	assert.equal(result.delivered.length, 1);
	assert.deepEqual(Object.keys(result), ["delivered"]);
	assert.equal(sent.length, 1);
	assert.deepEqual(output, []);
});

/**
 * Claim block (unit-005):
 *   claim id: mailbox-ext-SC-4/4
 *   claim: Reply arrives while requester is idle — follow-up round attributed to B (MS-4)
 *   scenario: Given a request whose reply arrives when A is not blocked in agent_wait
 *     Then the outcome starts exactly one follow-up round in A attributed to B (custom message, never operator-typed text)
 */
test("SC-4/4: idle requester gets exactly one follow-up round attributed to the worker", async () => {
	const { mailboxDir, requestId } = await setup();

	const sent = [];
	const { delivered } = await probeDeliveries({
		mailboxDir,
		requesterIdentity: "sess-requester-a",
		sendMessage: (message, opts) => sent.push({ message, opts }),
	});

	// Exactly one follow-up, attributed to worker B, as a custom message —
	// never a user/operator-typed message.
	assert.equal(delivered.length, 1);
	assert.equal(sent.length, 1);
	const { message, opts } = sent[0];
	assert.equal(message.customType, "agent-mailbox-delivery");
	assert.match(message.content, /Outcome from worker sess-worker-b/);
	assert.match(message.content, new RegExp(`request ${requestId}`));
	assert.match(message.content, /status: DONE/);
	assert.equal(message.details.worker, "sess-worker-b");
	assert.equal(message.details.requestId, requestId);
	assert.equal(message.details.source, "agent-mailbox-delivery");
	assert.deepEqual(opts, { triggerTurn: true });

	// The mailbox marked the reply delivered for our identity.
	const show = await runMailbox({
		mailboxDir,
		args: ["show", "--id", requestId],
	});
	const record = JSON.parse(show.stdout);
	assert.equal(record.delivered, true);
	assert.equal(record.requester, "sess-requester-a");
});

/**
 * Claim block (unit-005):
 *   claim id: mailbox-ext-EXT-4/EXT-4a
 *   claim: Reply during tool rounds — queued follow-up, no mid-run steering (EXT-4a)
 *   scenario: Given A is executing tool rounds when the reply arrives
 *     Then the reply is queued as a follow-up and starts no mid-run steering
 *     And exactly one delivery occurs
 */
test("EXT-4/EXT-4a: reply during tool rounds queues one follow-up, no mid-run steering", async () => {
	const { mailboxDir, requestId } = await setup();

	// Probes run only at turn boundaries; the reply persisted "during" the run
	// is picked up by the next boundary probe and queued via sendMessage —
	// the message is enqueued for the next turn (triggerTurn), never injected
	// into the running one.
	const sent = [];
	const first = await probeDeliveries({
		mailboxDir,
		requesterIdentity: "sess-requester-a",
		sendMessage: (message, opts) => sent.push({ message, opts }),
	});
	assert.equal(first.delivered.length, 1);
	assert.equal(sent.length, 1);
	assert.deepEqual(sent[0].opts, { triggerTurn: true });

	// Exactly one delivery: a second boundary probe (same seen-set, as one
	// extension instance keeps) delivers nothing further.
	const second = await probeDeliveries({
		mailboxDir,
		requesterIdentity: "sess-requester-a",
		sendMessage: (message) => sent.push({ message }),
		seen: new Set([requestId]),
	});
	assert.equal(second.delivered.length, 0);
	assert.equal(sent.length, 1);

	// And even without a seen-set, the mailbox delivered flag suppresses it.
	const third = await probeDeliveries({
		mailboxDir,
		requesterIdentity: "sess-requester-a",
		sendMessage: (message) => sent.push({ message }),
	});
	assert.equal(third.delivered.length, 0);
	assert.equal(sent.length, 1);
});

/**
 * Claim block (unit-005):
 *   claim id: mailbox-ext-EXT-4/EXT-4b
 *   claim: Duplicate reply notification — no duplicate continuation (EXT-4b)
 *   scenario: Given a reply for a request was already delivered or queued
 *     When a duplicate reply notification arrives
 *     Then A sees no duplicate continuation
 */
test("EXT-4/EXT-4b: duplicate notification and lost-race consume produce no duplicate continuation", async () => {
	const { mailboxDir, requestId: _requestId } = await setup();

	const sent = [];
	const seen = new Set();

	// First probe delivers and records the request in the seen-set.
	await probeDeliveries({
		mailboxDir,
		requesterIdentity: "sess-requester-a",
		sendMessage: (message) => sent.push(message),
		seen,
	});
	assert.equal(sent.length, 1);

	// Duplicate notification with the same seen-set: no continuation.
	const dup = await probeDeliveries({
		mailboxDir,
		requesterIdentity: "sess-requester-a",
		sendMessage: (message) => sent.push(message),
		seen,
	});
	assert.equal(dup.delivered.length, 0);

	// Lost race: a second extension instance (fresh seen-set) probes, but the
	// mailbox's exactly-once consume means only the winning consume sends a
	// follow-up — the loser's consume output is not a delivery.
	const racer = await probeDeliveries({
		mailboxDir,
		requesterIdentity: "sess-requester-a",
		sendMessage: (message) => sent.push(message),
	});
	assert.equal(racer.delivered.length, 0);
	assert.equal(sent.length, 1);
});

test("delivery probes skip other requesters' replies and unparsable records", async () => {
	// A reply addressed to a different requester is never delivered here.
	const mailboxDir = await mkdtemp(join(tmpdir(), "agent-mailbox-delivery-"));
	await bindPane({
		mailboxDir,
		paneName: "worker-b",
		sessionId: "sess-worker-b",
	});
	const { requestId } = await dispatchRequest({
		mailboxDir,
		worker: "worker-b",
		instruction: "other request",
		requesterIdentity: "sess-someone-else",
	});
	await replyOutcome({
		mailboxDir,
		requestId,
		status: "DONE",
		report: "not yours",
		workerIdentity: "sess-worker-b",
	});
	const sent = [];
	const { delivered } = await probeDeliveries({
		mailboxDir,
		requesterIdentity: "sess-requester-a",
		sendMessage: (message) => sent.push(message),
	});
	assert.equal(delivered.length, 0);
	assert.equal(sent.length, 0);
});

test("deliveryMessage shapes the attributed custom message", () => {
	const message = deliveryMessage({
		requestId: "req-1",
		worker: "worker-b",
		reply: { status: "NEEDS_INPUT", report: "need the spec" },
	});
	assert.equal(message.customType, "agent-mailbox-delivery");
	assert.match(message.content, /worker worker-b/);
	assert.match(message.content, /status: NEEDS_INPUT/);
	assert.match(message.content, /need the spec/);
	assert.equal(message.display, true);
	assert.equal(message.details.reply.status, "NEEDS_INPUT");
});

test("createDeliveryHooks wires session lifecycle probes with an idle timer", async () => {
	const { mailboxDir, requestId } = await setup();

	const sent = [];
	const pi = {
		sendMessage: (message, opts) => sent.push({ message, opts }),
	};
	const hooks = createDeliveryHooks(pi, {
		mailboxDir,
		paneName: null,
		requesterIdentity: "sess-requester-a",
		probeMs: 10,
	});

	// Session start probe delivers the pre-persisted reply (idle case) and
	// starts the idle poll timer. Await the probe itself (issue#102) instead
	// of a fixed sleep: mailbox CLI children under a loaded suite can exceed
	// any fixed wait.
	hooks.onSessionStart(null);
	await hooks.lastProbe;
	assert.equal(sent.length, 1);
	assert.deepEqual(sent[0].opts, { triggerTurn: true });
	assert.match(sent[0].message.content, new RegExp(requestId));

	// Idle timer probes keep firing but deliver nothing new; shutdown clears.
	hooks.onSessionShutdown();
	const before = sent.length;
	await new Promise((resolve) => setTimeout(resolve, 40));
	assert.equal(sent.length, before);
});

test("createDeliveryHooks guards concurrent probes with a single seen-set", async () => {
	const { mailboxDir } = await setup();

	const sent = [];
	const pi = { sendMessage: (message) => sent.push(message) };
	const hooks = createDeliveryHooks(pi, {
		mailboxDir,
		requesterIdentity: "sess-requester-a",
		probeMs: 0, // no timer; explicit probes only
	});

	// Two overlapping turn_end probes: exactly one continuation total.
	hooks.onTurnEnd(null);
	hooks.onTurnEnd(null);
	// Poll instead of a fixed sleep: the probe runs mailbox CLI children
	// (list/show/consume), whose wall time under a loaded suite exceeds a
	// fixed wait. Deadline is generous; the exactly-once assertion is unchanged.
	const deadline = Date.now() + 5000;
	while (sent.length === 0 && Date.now() < deadline) {
		await new Promise((resolve) => setTimeout(resolve, 25));
	}
	assert.equal(sent.length, 1);
	hooks.onSessionShutdown();
});
