// Session identity module unit tests (scaffold contract, unit-001).
import assert from "node:assert/strict";
import { mkdtemp, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { probeDeliveries } from "../agent-mailbox/delivery.mjs";
import { LockBusyError, withStateLock } from "../agent-mailbox/extlock.mjs";
import {
	bindingsPath,
	bindPane,
	loadBindings,
	resolvePane,
	resolvePaneName,
} from "../agent-mailbox/identity.mjs";
import agentMailboxExtension from "../agent-mailbox/index.mjs";
import {
	latestReplacement,
	rebindRequester,
	recordReplacement,
} from "../agent-mailbox/rebind.mjs";
import { replyOutcome } from "../agent-mailbox/reply.mjs";
import { dispatchRequest, runMailbox } from "../agent-mailbox/request.mjs";
import { withinExternalGuard } from "./external-guard.mjs";

test("bindings live under <mailboxDir>/ext, not in the store root", async () => {
	const dir = await mkdtemp(join(tmpdir(), "agent-mailbox-"));
	await bindPane({ mailboxDir: dir, paneName: "p1", sessionId: "s1" });
	const p = bindingsPath(dir);
	assert.match(p, /ext[\\/]session-identities\.json$/);
	const { readdir } = await import("node:fs/promises");
	const entries = await readdir(dir);
	assert.deepEqual(entries, ["ext"]); // store root untouched
});

test("bind then resolve returns the same session identity", async () => {
	const dir = await mkdtemp(join(tmpdir(), "agent-mailbox-"));
	const stored = await bindPane({
		mailboxDir: dir,
		paneName: "driver",
		sessionId: "abc",
	});
	assert.equal(stored.sessionId, "abc");
	assert.ok(stored.boundAt);
	assert.deepEqual(
		await resolvePane({ mailboxDir: dir, paneName: "driver" }),
		stored,
	);
});

test("unbound pane resolves to null; empty dir loads empty table", async () => {
	const dir = await mkdtemp(join(tmpdir(), "agent-mailbox-"));
	assert.deepEqual(await loadBindings(dir), {});
	assert.equal(await resolvePane({ mailboxDir: dir, paneName: "nope" }), null);
});

test("rebinding a pane replaces the session identity (base binding semantics)", async () => {
	const dir = await mkdtemp(join(tmpdir(), "agent-mailbox-"));
	await bindPane({
		mailboxDir: dir,
		paneName: "w",
		sessionId: "old",
		now: "2026-01-01T00:00:00Z",
	});
	await bindPane({
		mailboxDir: dir,
		paneName: "w",
		sessionId: "new",
		now: "2026-01-02T00:00:00Z",
	});
	assert.deepEqual(await resolvePane({ mailboxDir: dir, paneName: "w" }), {
		sessionId: "new",
		boundAt: "2026-01-02T00:00:00Z",
	});
});

test("bindPane rejects empty pane name or session id", async () => {
	const dir = await mkdtemp(join(tmpdir(), "agent-mailbox-"));
	await assert.rejects(() =>
		bindPane({ mailboxDir: dir, paneName: "", sessionId: "s" }),
	);
	await assert.rejects(() =>
		bindPane({ mailboxDir: dir, paneName: "p", sessionId: "" }),
	);
});

test("resolvePaneName reads AGENT_PANE from env", () => {
	assert.equal(
		resolvePaneName({ env: { AGENT_PANE: "worker-2" } }),
		"worker-2",
	);
	assert.equal(resolvePaneName({ env: {} }), null);
});

// #67: herdr panes do not set AGENT_PANE; the documented inherited
// environment sets HERDR_PANE_ID. AGENT_PANE keeps precedence when a pane
// manager does provide it.
/**
 * Claim block (issue#43 / PR #66 review R1.F4):
 *   claim id: driver-prompts-C1/pane-identity-fallback
 *   claim: pane identity binds from HERDR_PANE_ID when AGENT_PANE is absent,
 *     so correlated requests (C1) can address a worker in a real herdr pane
 *   scenario: Given a worker agent in a real herdr pane (HERDR_PANE_ID set,
 *     AGENT_PANE absent)
 *     Then resolvePaneName returns the pane id
 *     And agent_request can register against that pane's bound identity
 */
test("resolvePaneName falls back to HERDR_PANE_ID when AGENT_PANE is absent", () => {
	assert.equal(
		resolvePaneName({ env: { HERDR_PANE_ID: "pane-abc" } }),
		"pane-abc",
	);
	assert.equal(
		resolvePaneName({
			env: { AGENT_PANE: "override", HERDR_PANE_ID: "pane-abc" },
		}),
		"override",
	);
	assert.equal(resolvePaneName({ env: { HERDR_PANE_ID: "" } }), null);
});

// #77: the herdr-app / hc desktop client sets HC_TERMINAL_ID per pane
// instead of AGENT_PANE/HERDR_PANE_ID. It is the last rung of the
// precedence chain, so the explicit manager variables keep winning.
/**
 * Claim block (issue#77):
 *   claim id: agent-mailbox-77/HC-terminal
 *   claim: pane identity falls back to HC_TERMINAL_ID when AGENT_PANE and
 *     HERDR_PANE_ID are absent, so a root pane in the herdr-app desktop
 *     client can bind its own identity
 *   scenario: Given a root pane in the herdr-app desktop client
 *     (HC_TERMINAL_ID set, AGENT_PANE and HERDR_PANE_ID absent)
 *     Then resolvePaneName returns the per-pane terminal id
 *     And two distinct terminal ids resolve to distinct pane names
 */
test("resolvePaneName falls back to HC_TERMINAL_ID when AGENT_PANE and HERDR_PANE_ID are absent", () => {
	assert.equal(resolvePaneName({ env: { HC_TERMINAL_ID: "t1c" } }), "t1c");
	assert.equal(
		resolvePaneName({
			env: { HERDR_PANE_ID: "pane-abc", HC_TERMINAL_ID: "t1c" },
		}),
		"pane-abc",
	);
	assert.equal(
		resolvePaneName({
			env: {
				AGENT_PANE: "override",
				HERDR_PANE_ID: "pane-abc",
				HC_TERMINAL_ID: "t1c",
			},
		}),
		"override",
	);
	assert.equal(resolvePaneName({ env: { HC_TERMINAL_ID: "" } }), null);
	assert.notEqual(
		resolvePaneName({ env: { HC_TERMINAL_ID: "t1c" } }),
		resolvePaneName({ env: { HC_TERMINAL_ID: "t2d" } }),
	);
});

// ---- unit-007: session identity, pane-name reuse, and explicit rebind ----

function fakePi() {
	const registered = [];
	const handlers = {};
	return {
		registered,
		handlers,
		registerTool(tool) {
			registered.push(tool);
		},
		on(event, handler) {
			handlers[event] = handler;
		},
		sendMessage() {},
	};
}

async function replacedPaneSetup() {
	// Pane "driver-a" ran as sess-1, dispatched a request, and the worker
	// replied; then the pane's session ended and a NEW session (sess-2)
	// reused the pane name.
	const mailboxDir = await mkdtemp(join(tmpdir(), "agent-mailbox-rebind-"));
	await bindPane({ mailboxDir, paneName: "driver-a", sessionId: "sess-1" });
	await bindPane({
		mailboxDir,
		paneName: "worker-b",
		sessionId: "sess-worker-b",
	});
	const { requestId } = await dispatchRequest({
		mailboxDir,
		worker: "worker-b",
		instruction: "do the thing",
		requesterIdentity: "sess-1",
	});
	await replyOutcome({
		mailboxDir,
		requestId,
		status: "DONE",
		report: "all checks green",
		workerPane: "worker-b",
	});
	return { mailboxDir, requestId };
}

/**
 * Claim block (unit-007):
 *   claim id: mailbox-ext-EXT-4/EXT-4d
 *   claim: pane name reuse never delivers old replies to the new session (EXT-4d)
 *   scenario: Given a session with pending replies ended and a new session
 *     reused the same pane name
 *     Then old replies are never delivered to the new session
 *     And delivery requires an explicit rebind
 */
test("EXT-4/EXT-4d: new session reusing a pane name never receives the old session's replies", async () => {
	const { mailboxDir, requestId } = await replacedPaneSetup();

	// The replacement session starts: session_start records the replacement
	// and rebinds the pane to sess-2 (bookkeeping only — no request rebind).
	const pi = fakePi();
	agentMailboxExtension(pi, {
		mailboxDir,
		paneName: "driver-a",
		sessionId: "sess-2",
	});
	await pi.handlers.session_start({}, {});

	// The replacement's identity resolves to sess-2; the pending reply is
	// addressed to sess-1, so the delivery probe delivers NOTHING.
	const probe = await probeDeliveries({
		mailboxDir,
		requesterIdentity: "sess-2",
	});
	assert.deepEqual(probe.delivered, []);

	// A consume attempt under the replacement identity is refused by the
	// mailbox itself: identity change requires an explicit rebind.
	const consumed = await runMailbox({
		mailboxDir,
		args: ["consume", "--id", requestId, "--requester", "sess-2"],
	});
	assert.notEqual(consumed.code, 0);
	assert.match(consumed.stderr, /explicit rebind required/);

	// Even agent_wait under the replacement identity cannot take the reply.
	const { waitForOutcome, WaitError } = await import(
		"../agent-mailbox/wait.mjs"
	);
	await assert.rejects(
		() =>
			waitForOutcome({
				mailboxDir,
				requestId,
				requesterIdentity: "sess-2",
				timeoutMs: 1_000,
			}),
		(err) =>
			err instanceof WaitError && /explicit rebind required/.test(err.message),
	);

	// The replacement was recorded for the pane (bookkeeping present, delivery
	// still blocked).
	const replacement = await latestReplacement(mailboxDir, "driver-a");
	assert.ok(replacement);
	assert.equal(replacement.from, "sess-1");
	assert.equal(replacement.to, "sess-2");
});

/**
 * Claim block (unit-007):
 *   claim id: mailbox-ext-RC-4/RC-4
 *   claim: explicit rebind delivers pending replies to the replacement (RC-4)
 *   scenario: When the operator rebinds a request's requester identity to
 *     the replacement session
 *     Then pending replies deliver to the replacement
 */
test("RC-4/RC-4: agent_rebind delivers pending replies to the replacement session", async () => {
	const { mailboxDir, requestId } = await replacedPaneSetup();

	// Replacement session starts (records the replacement, binds sess-2).
	// The polling timer is disabled (probeMs: 0, issue#135): a live timer
	// would consume the rebound replies on its own 2s tick before the
	// explicit probeDeliveries read below, nondeterministically emptying
	// the assertion under load. The awaited session_start probe still
	// fires and is awaited via lastProbe.
	const pi = fakePi();
	const ext = agentMailboxExtension(pi, {
		mailboxDir,
		paneName: "driver-a",
		sessionId: "sess-2",
		probeMs: 0,
	});
	await pi.handlers.session_start({}, {});
	await ext?.lastProbe;

	// The operator (or the replacement session) calls agent_rebind explicitly.
	const tool = pi.registered.find((t) => t.name === "agent_rebind");
	const result = await tool.execute("tc-rebind", { pane: "driver-a" });
	assert.equal(result.details.error, undefined);
	assert.deepEqual(result.details.rebound, [requestId]);

	// Now the pending reply delivers to the replacement — exactly once.
	const sent = [];
	const probe = await probeDeliveries({
		mailboxDir,
		requesterIdentity: "sess-2",
		sendMessage: (message, opts) => sent.push({ message, opts }),
	});
	assert.deepEqual(
		probe.delivered.map((d) => d.requestId),
		[requestId],
	);
	assert.equal(sent.length, 1);
	assert.equal(sent[0].opts.triggerTurn, true);
	assert.match(sent[0].message.content, /worker sess-worker-b/);

	// A second probe is a no-op (exactly-once preserved after rebind).
	const again = await probeDeliveries({
		mailboxDir,
		requesterIdentity: "sess-2",
	});
	assert.deepEqual(again.delivered, []);
});

test("agent_rebind without a recorded replacement reports nothing to rebind", async () => {
	const mailboxDir = await mkdtemp(join(tmpdir(), "agent-mailbox-rebind-"));
	const pi = fakePi();
	agentMailboxExtension(pi, {
		mailboxDir,
		paneName: "solo",
		sessionId: "sess-1",
	});
	await pi.handlers.session_start({}, {});
	const tool = pi.registered.find((t) => t.name === "agent_rebind");
	const result = await tool.execute("tc-1", {});
	assert.equal(result.details.error, undefined);
	assert.match(result.content[0].text, /no session replacement recorded/);
});

test("rebindRequester rebinds every undelivered request of the old identity and leaves delivered ones alone", async () => {
	const mailboxDir = await mkdtemp(join(tmpdir(), "agent-mailbox-rebind-"));
	await bindPane({ mailboxDir, paneName: "w", sessionId: "sess-w" });
	const { requestId: r1 } = await dispatchRequest({
		mailboxDir,
		worker: "w",
		instruction: "a",
		requesterIdentity: "old",
	});
	const { requestId: r2 } = await dispatchRequest({
		mailboxDir,
		worker: "w",
		instruction: "b",
		requesterIdentity: "old",
	});
	const { requestId: other } = await dispatchRequest({
		mailboxDir,
		worker: "w",
		instruction: "c",
		requesterIdentity: "someone-else",
	});
	await replyOutcome({
		mailboxDir,
		requestId: r1,
		status: "DONE",
		report: "x",
		workerPane: "w",
	});
	// Deliver r1 exactly once under the old identity, so it is no longer pending.
	await runMailbox({
		mailboxDir,
		args: ["consume", "--id", r1, "--requester", "old"],
	});

	const { rebound } = await rebindRequester({
		mailboxDir,
		fromIdentity: "old",
		toIdentity: "new",
	});
	assert.deepEqual(rebound.sort(), [r2].sort());
	assert.deepEqual(
		(
			await rebindRequester({
				mailboxDir,
				fromIdentity: "old",
				toIdentity: "new",
			})
		).rebound,
		[],
	);

	// The untouched request keeps its own requester.
	const shown = await runMailbox({ mailboxDir, args: ["show", "--id", other] });
	assert.equal(JSON.parse(shown.stdout).requester, "someone-else");
});

/**
 * claim: issue-150-EXT-4/E4a-rebind/rebind-enumeration-error-is-surfaced
 * claim text: rebind preserves surfaced enumeration errors
 * scenario: Scenario: Rebind preserves surfaced enumeration failure behavior
 *   Given rebind receives an enumeration failure
 *   When rebind runs
 *   Then its existing surfaced error behavior is preserved
 */
test("rebind enumeration failure remains surfaced", async () => {
	const root = await mkdtemp(join(tmpdir(), "agent-mailbox-rebind-"));
	const mailboxDir = join(root, "not-a-directory");
	await writeFile(mailboxDir, "not a directory");

	await assert.rejects(
		rebindRequester({ mailboxDir, fromIdentity: "old", toIdentity: "new" }),
		(err) =>
			/cannot read store directory/.test(err.message) &&
			/ENOTDIR/.test(err.message),
	);
});

// claim: pr-151-review-r1-EXT-1/PR151:R1.F2/r1_f2_rebind_surfaces_enumeration_timeout
// claim text: rebind surfaces an enumeration timeout and sends no rebind command when enumeration exceeds its bound
// scenario: Scenario: R1.F2: rebind surfaces an enumeration timeout
//   Given a caller-supplied enumeration that never completes
//   And a short injected enumeration bound with a longer external test guard
//   When rebind enumerates request records
//   Then rebind surfaces a timeout error within the external guard
//   And no rebind command is sent
test("R1.F2: rebind surfaces an enumeration timeout", async () => {
	const mailboxDir = await mkdtemp(
		join(tmpdir(), "agent-mailbox-rebind-timeout-"),
	);
	const commands = [];
	const error = await withinExternalGuard(
		rebindRequester({
			mailboxDir,
			fromIdentity: "old",
			toIdentity: "new",
			listOperation: () => new Promise(() => {}),
			listTimeoutMs: 25,
			runMailbox: async ({ args }) => {
				commands.push(args);
				return { code: 1, stdout: "", stderr: "unexpected" };
			},
		}).then(
			() => null,
			(err) => err,
		),
		"rebind enumeration",
	);
	assert.match(error?.message ?? "", /enumeration timed out/);
	assert.deepEqual(commands, []);
});

// claim: pr-151-review-r1-SC-1/PR151:R1.F1/r1_f1_rebind_delegates_to_shared_list
// claim text: rebind consumes the sentinel structured record through the caller-supplied shared operation without a list subprocess
// scenario: Scenario: R1.F1: rebind delegates enumeration to the shared list operation
//   Given a caller-supplied shared operation returns a structured sentinel record
//   And the mailbox runner records every command
//   When rebind enumerates request records
//   Then rebind consumes the sentinel structured record
//   And the shared operation receives the resolved directory and pendingOnly false
//   And the runner log contains no list command
test("R1.F1: rebind delegates enumeration to the shared list operation", async () => {
	const mailboxDir = await mkdtemp(join(tmpdir(), "agent-mailbox-rebind-f1-"));
	const requestId = "sentinel-rebind";
	const listCalls = [];
	const commands = [];
	const record = {
		requestId,
		requester: "old",
		worker: "other",
		state: "dispatched",
		reply: null,
		delivered: false,
	};

	const { rebound } = await rebindRequester({
		mailboxDir,
		fromIdentity: "old",
		toIdentity: "new",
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
			if (args[0] === "rebind") {
				return {
					code: 0,
					stdout: `rebound ${requestId} to requester "new"`,
					stderr: "",
				};
			}
			throw new Error(`unexpected mailbox command: ${args.join(" ")}`);
		},
	});

	assert.deepEqual(listCalls, [
		{ dir: mailboxDir, options: { pendingOnly: false } },
	]);
	assert.deepEqual(rebound, [requestId]);
	assert.ok(commands.some((args) => args[0] === "show"));
	assert.ok(commands.some((args) => args[0] === "rebind"));
	assert.equal(
		commands.some((args) => args[0] === "list"),
		false,
	);
});

/**
 * claim: issue-150-EXT-2b/E2b-rebind/rebind-damaged-file-warning-is-not-surfaced
 * claim text: a successful rebind enumeration ignores damaged-file warnings
 * scenario: Scenario: Rebind success path does not surface damaged-file warnings
 *   Given a successful rebind list result contains damaged-file warnings
 *   When rebind completes
 *   Then the warnings are not surfaced as tool errors or success-path output
 */
test("rebind does not surface damaged-file warnings", async (t) => {
	const { mailboxDir, requestId } = await replacedPaneSetup();
	await writeFile(join(mailboxDir, "bad.json"), "garbage{");
	const output = [];
	t.mock.method(console, "error", (...args) => output.push(args.join(" ")));
	t.mock.method(console, "warn", (...args) => output.push(args.join(" ")));

	const { rebound } = await rebindRequester({
		mailboxDir,
		fromIdentity: "sess-1",
		toIdentity: "sess-2",
	});

	assert.deepEqual(rebound, [requestId]);
	assert.deepEqual(output, []);
	const shown = JSON.parse(
		(await runMailbox({ mailboxDir, args: ["show", "--id", requestId] }))
			.stdout,
	);
	assert.equal(shown.requester, "sess-2");
});

test("recordReplacement appends and latestReplacement returns the newest entry per pane", async () => {
	const mailboxDir = await mkdtemp(join(tmpdir(), "agent-mailbox-rebind-"));
	await recordReplacement({
		mailboxDir,
		paneName: "p",
		fromSessionId: "s1",
		toSessionId: "s2",
		now: "t1",
	});
	await recordReplacement({
		mailboxDir,
		paneName: "q",
		fromSessionId: "s3",
		toSessionId: "s4",
		now: "t2",
	});
	await recordReplacement({
		mailboxDir,
		paneName: "p",
		fromSessionId: "s2",
		toSessionId: "s5",
		now: "t3",
	});
	assert.equal((await latestReplacement(mailboxDir, "p")).to, "s5");
	assert.equal((await latestReplacement(mailboxDir, "q")).from, "s3");
	assert.equal(await latestReplacement(mailboxDir, "nope"), null);
});

// R1.F6 regression: after two rapid restarts (S1 → S2 → S3), a single
// agent_rebind must make requests registered by BOTH S1 and S2 deliverable
// to S3 — the rebind walks the full replacement chain, not just the latest
// replacement.
test("agent_rebind after double restart rebinds the full replacement chain (S1 and S2 requests)", async () => {
	const mailboxDir = await mkdtemp(join(tmpdir(), "agent-mailbox-rebind-"));
	await bindPane({ mailboxDir, paneName: "driver-a", sessionId: "sess-1" });
	await bindPane({
		mailboxDir,
		paneName: "worker-b",
		sessionId: "sess-worker-b",
	});
	// S1 registers a request; the worker replies before any restart.
	const { requestId: r1 } = await dispatchRequest({
		mailboxDir,
		worker: "worker-b",
		instruction: "first",
		requesterIdentity: "sess-1",
	});
	await replyOutcome({
		mailboxDir,
		requestId: r1,
		status: "DONE",
		report: "from S1 era",
		workerPane: "worker-b",
	});

	// Two rapid restarts: S2 takes over the pane, registers its own request
	// and gets a reply; then S3 takes over again. Each session_start fires a
	// background delivery probe; await it (issue#102) so the explicit
	// probeDeliveries calls below never race the fire-and-forget probe.
	// The polling timer is disabled (probeMs: 0, issue#135): a live timer
	// would consume settled replies under a resolved identity on its own
	// 2s tick — racing both the rebound list (an S2-era timer can consume
	// r2 before the rebind) and the final explicit probe (an S3-era timer
	// can consume r1/r2 in the window after the rebind). Under load this
	// made the assertions flaky; with the timer off, only the awaited
	// session_start probes and the explicit probes below run.
	let pi = fakePi();
	let ext = agentMailboxExtension(pi, {
		mailboxDir,
		paneName: "driver-a",
		sessionId: "sess-2",
		probeMs: 0,
	});
	await pi.handlers.session_start({}, {});
	await ext?.lastProbe;
	const { requestId: r2 } = await dispatchRequest({
		mailboxDir,
		worker: "worker-b",
		instruction: "second",
		requesterIdentity: "sess-2",
	});
	await replyOutcome({
		mailboxDir,
		requestId: r2,
		status: "DONE",
		report: "from S2 era",
		workerPane: "worker-b",
	});

	pi = fakePi();
	ext = agentMailboxExtension(pi, {
		mailboxDir,
		paneName: "driver-a",
		sessionId: "sess-3",
		probeMs: 0,
	});
	await pi.handlers.session_start({}, {});
	await ext?.lastProbe;

	// Before the rebind, neither era's reply is deliverable to sess-3.
	let probe = await probeDeliveries({
		mailboxDir,
		requesterIdentity: "sess-3",
	});
	assert.deepEqual(probe.delivered, []);

	// One explicit rebind under the replacement (sess-3) walks the whole chain.
	const tool = pi.registered.find((t) => t.name === "agent_rebind");
	const result = await tool.execute("tc-chain", { pane: "driver-a" });
	assert.equal(result.details.error, undefined);
	assert.deepEqual(result.details.rebound.sort(), [r1, r2].sort());

	// Both eras' pending replies are now deliverable to sess-3.
	const sent = [];
	probe = await probeDeliveries({
		mailboxDir,
		requesterIdentity: "sess-3",
		sendMessage: (message, opts) => sent.push({ message, opts }),
	});
	assert.deepEqual(
		probe.delivered.map((d) => d.requestId).sort(),
		[r1, r2].sort(),
	);
	assert.equal(sent.length, 2);
});

// issue#161: a restarted WORKER pane was stuck forever — agent_rebind only
// walked requester identities, and the mailbox rebind command only rebound
// record.requester. Now the worker role is rebound too: the replacement
// session can settle its pre-restart requests.
/**
 * Claim block (issue#161):
 *   claim id: mailbox-ext-RC-4/worker-role
 *   claim: agent_rebind rebinds the worker identity of a replaced pane (issue#161)
 *   scenario: When a dispatched worker pane's session is replaced and the
 *     operator (or replacement session) calls agent_rebind for the pane
 *     Then the pending request's worker identity is rebound to the replacement
 *     And the replacement session's late reply is accepted and deliverable
 */
test("issue#161: agent_rebind on a replaced worker pane rebinds the worker identity so the late reply is accepted", async () => {
	const mailboxDir = await mkdtemp(join(tmpdir(), "agent-mailbox-rebind-"));
	await bindPane({ mailboxDir, paneName: "worker-w", sessionId: "sess-w1" });
	const { requestId } = await dispatchRequest({
		mailboxDir,
		worker: "worker-w",
		instruction: "do the thing",
		requesterIdentity: "sess-driver",
	});

	// The worker pane restarts: journal records sess-w1 -> sess-w2 and the new
	// session binds the pane.
	await recordReplacement({
		mailboxDir,
		paneName: "worker-w",
		fromSessionId: "sess-w1",
		toSessionId: "sess-w2",
	});
	await bindPane({ mailboxDir, paneName: "worker-w", sessionId: "sess-w2" });

	// Before the rebind the replacement cannot reply (worker identity mismatch).
	let rejected = false;
	try {
		await replyOutcome({
			mailboxDir,
			requestId,
			status: "DONE",
			report: "late",
			workerPane: "worker-w",
		});
	} catch {
		rejected = true;
	}
	assert.ok(rejected, "expected the pre-rebind reply to be rejected");

	// The exact recovery call from the issue: agent_rebind(pane="worker-w").
	const pi = fakePi();
	agentMailboxExtension(pi, {
		mailboxDir,
		paneName: "worker-w",
		sessionId: "sess-w2",
	});
	const tool = pi.registered.find((t) => t.name === "agent_rebind");
	const result = await tool.execute("tc-161", { pane: "worker-w" });
	assert.equal(result.details.error, undefined);
	assert.deepEqual(result.details.rebound, [requestId]);

	// The late reply from the replacement session is now accepted and deliverable.
	await replyOutcome({
		mailboxDir,
		requestId,
		status: "DONE",
		report: "late",
		workerPane: "worker-w",
	});
	const shown = JSON.parse(
		(await runMailbox({ mailboxDir, args: ["show", "--id", requestId] }))
			.stdout,
	);
	assert.equal(shown.reply.status, "DONE");
	assert.equal(shown.worker, "sess-w2");
});

// issue#161 + R1.F2 regression: one rebindPaneRequests call rebinds BOTH
// roles, and a request the pane both sent and replies on must appear in the
// rebound list exactly once — never duplicated across the role passes.
/**
 * Claim block (issue#161):
 *   claim id: mailbox-ext-RC-4/both-roles-rebound
 *   claim: one rebindPaneRequests call rebinds requester and worker roles and reports each requestId once (issue#161, R1.F2)
 *   scenario: When a pane is both the requester and the worker of a pending
 *     request and its session is replaced
 *     Then a single agent_rebind rebinds the request for both roles
 *     And the reported rebound list contains the requestId exactly once
 */
test("issue#161: rebindPaneRequests rebinds both roles of a self-requesting pane without duplicating the rebound id", async () => {
	const mailboxDir = await mkdtemp(join(tmpdir(), "agent-mailbox-rebind-"));
	await bindPane({ mailboxDir, paneName: "solo", sessionId: "sess-1" });
	// The pane requests from itself: requester and worker identity are equal
	// (the CLI permits this), so one rebind must settle both roles.
	const { requestId } = await dispatchRequest({
		mailboxDir,
		worker: "solo",
		instruction: "self work",
		requesterIdentity: "sess-1",
	});

	await recordReplacement({
		mailboxDir,
		paneName: "solo",
		fromSessionId: "sess-1",
		toSessionId: "sess-2",
	});
	await bindPane({ mailboxDir, paneName: "solo", sessionId: "sess-2" });

	const pi = fakePi();
	agentMailboxExtension(pi, {
		mailboxDir,
		paneName: "solo",
		sessionId: "sess-2",
	});
	const tool = pi.registered.find((t) => t.name === "agent_rebind");
	const result = await tool.execute("tc-161-dedupe", { pane: "solo" });
	assert.equal(result.details.error, undefined);
	// Exactly once: the worker-role pass must not duplicate the requester-role hit.
	assert.deepEqual(result.details.rebound, [requestId]);

	// Both identities really moved: the replacement can settle the request.
	await replyOutcome({
		mailboxDir,
		requestId,
		status: "DONE",
		report: "late",
		workerPane: "solo",
	});
	const shown = JSON.parse(
		(await runMailbox({ mailboxDir, args: ["show", "--id", requestId] }))
			.stdout,
	);
	assert.equal(shown.reply.status, "DONE");
	assert.equal(shown.worker, "sess-2");
	// The requester role really moved too (R2.F1: make the "both roles" claim
	// falsifiable — assert the requesting identity was rebound as well).
	assert.equal(shown.requester, "sess-2");
});

// R1.F4 regression: two concurrent bindPane calls (real child processes) must
// not lose each other's write. Sequential tests cannot exercise the
// interleaving (decision 013: verify concurrency only with real concurrent
// processes).
test("concurrent bindPane processes both survive (no lost write)", async () => {
	const mailboxDir = await mkdtemp(join(tmpdir(), "agent-mailbox-lock-"));
	const mod = new URL("../agent-mailbox/identity.mjs", import.meta.url)
		.pathname;
	const script = (pane, session) => `
    import { bindPane } from ${JSON.stringify(mod)};
    await bindPane({ mailboxDir: ${JSON.stringify(mailboxDir)}, paneName: ${JSON.stringify(pane)}, sessionId: ${JSON.stringify(session)} });
  `;
	const { spawn } = await import("node:child_process");
	const { promisify } = await import("node:util");
	const run = (code) => {
		const child = spawn(process.execPath, ["-e", code]);
		let err = "";
		child.stderr.on("data", (d) => (err += d));
		return promisify((cb) => child.on("exit", (c) => cb(null, c)))().then(
			(c) => {
				if (c !== 0) throw new Error(`child exited ${c}: ${err}`);
			},
		);
	};
	// 20 concurrent binders across distinct panes, all racing on one file.
	await Promise.all(
		Array.from({ length: 20 }, (_, i) =>
			run(script(`pane-${i}`, `session-${i}`)),
		),
	);
	const bindings = await loadBindings(mailboxDir);
	for (let i = 0; i < 20; i++) {
		assert.equal(
			bindings[`pane-${i}`]?.sessionId,
			`session-${i}`,
			`pane-${i} binding lost`,
		);
	}
	assert.equal(Object.keys(bindings).length, 20);
});

// R1.F4 regression: concurrent recordReplacement processes must append every
// journal entry — no lost appends, no clobbered file.
test("concurrent recordReplacement processes all append (no lost entry)", async () => {
	const mailboxDir = await mkdtemp(join(tmpdir(), "agent-mailbox-rlock-"));
	const mod = new URL("../agent-mailbox/rebind.mjs", import.meta.url).pathname;
	const { spawn } = await import("node:child_process");
	const { promisify } = await import("node:util");
	const run = (i) => {
		const child = spawn(process.execPath, [
			"-e",
			`
      import { recordReplacement } from ${JSON.stringify(mod)};
      await recordReplacement({ mailboxDir: ${JSON.stringify(mailboxDir)}, paneName: "p", fromSessionId: "s${i}", toSessionId: "t${i}" });
    `,
		]);
		let err = "";
		child.stderr.on("data", (d) => (err += d));
		return promisify((cb) => child.on("exit", (c) => cb(null, c)))().then(
			(c) => {
				if (c !== 0) throw new Error(`child exited ${c}: ${err}`);
			},
		);
	};
	await Promise.all(Array.from({ length: 20 }, (_, i) => run(i)));
	const { loadReplacements } = await import("../agent-mailbox/rebind.mjs");
	const entries = await loadReplacements(mailboxDir);
	const froms = new Set(entries.map((e) => e.from));
	for (let i = 0; i < 20; i++)
		assert.ok(froms.has(`s${i}`), `replacement s${i} lost`);
	assert.equal(entries.length, 20);
});

// R4.F1 regression for the ext/ adapter (decision 013): a SIGKILLed holder
// must never wedge contenders. First a live holder causes a busy rejection
// with the contender body never executed; then the holder is SIGKILLed —
// the kernel releases its flock, so two concurrent bindPane processes must
// both succeed and neither binding may be lost. Under the previous
// pathname-based stale-steal algorithm the killed holder's leftover lock
// file made fresh contenders (open "wx") time out instead of acquiring.
test("SIGKILLed ext state lock holder does not wedge concurrent bindPane processes", async () => {
	const mailboxDir = await mkdtemp(join(tmpdir(), "agent-mailbox-killlock-"));
	const stateFile = bindingsPath(mailboxDir);
	const lockMod = new URL("../agent-mailbox/extlock.mjs", import.meta.url)
		.pathname;
	const identityMod = new URL("../agent-mailbox/identity.mjs", import.meta.url)
		.pathname;
	const { spawn } = await import("node:child_process");

	// Live holder: acquires the lock, signals readiness, then sleeps.
	const holder = spawn(process.execPath, [
		"-e",
		`
    import { withStateLock } from ${JSON.stringify(lockMod)};
    await withStateLock(${JSON.stringify(stateFile)}, async () => {
      console.log("LOCKED");
      await new Promise((r) => setTimeout(r, 30000));
    });
  `,
	]);
	let holderErr = "";
	holder.stderr.on("data", (d) => (holderErr += d));
	await new Promise((resolve, reject) => {
		holder.stdout.on("data", function onData(chunk) {
			if (String(chunk).includes("LOCKED")) {
				holder.stdout.off("data", onData);
				resolve();
			}
		});
		holder.on("error", reject);
		holder.on("exit", (c) =>
			reject(new Error(`holder exited early (${c}): ${holderErr}`)),
		);
	});

	// A contender under a live holder must reject busy, without running its body.
	let bodyRan = false;
	await assert.rejects(
		() =>
			withStateLock(stateFile, async () => {
				bodyRan = true;
			}),
		LockBusyError,
	);
	assert.equal(
		bodyRan,
		false,
		"contender body must not run while the lock is held",
	);

	// SIGKILL the holder: the kernel releases the lock; the leftover lock
	// file must not stop fresh contenders (the stale-steal failure mode).
	holder.kill("SIGKILL");
	await new Promise((resolve) => holder.on("exit", resolve));

	const run = (pane, session) => {
		const child = spawn(process.execPath, [
			"-e",
			`
      import { bindPane } from ${JSON.stringify(identityMod)};
      await bindPane({ mailboxDir: ${JSON.stringify(mailboxDir)}, paneName: ${JSON.stringify(pane)}, sessionId: ${JSON.stringify(session)} });
    `,
		]);
		let err = "";
		child.stderr.on("data", (d) => (err += d));
		return new Promise((resolve, reject) => {
			child.on("exit", (code) =>
				code === 0
					? resolve()
					: reject(new Error(`child exited ${code}: ${err}`)),
			);
		});
	};
	await Promise.all([run("kill-a", "sess-a"), run("kill-b", "sess-b")]);
	const bindings = await loadBindings(mailboxDir);
	assert.equal(bindings["kill-a"]?.sessionId, "sess-a", "kill-a binding lost");
	assert.equal(bindings["kill-b"]?.sessionId, "sess-b", "kill-b binding lost");
});
