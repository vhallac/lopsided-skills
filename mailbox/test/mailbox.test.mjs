// Behavioral tests for mailbox unit-001 (pending discoverability),
// unit-002 (duplicate/worker-identity), and unit-003 (exactly-once
// consumption, unreachable redelivery, pause hold, requester-identity
// rebind guard). Claim-to-test tracing is by scenario title in the test
// name, per issue #49; numeric prefixes were dropped because they drifted
// as scenarios were added or removed.

import assert from "node:assert/strict";
import { execFile, execFileSync, spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { test } from "node:test";

const CLI = new URL("../mailbox.mjs", import.meta.url).pathname;

import { promisify } from "node:util";
import { list as sharedList } from "../lib/list.mjs";
import { load, save } from "../lib/store.mjs";
import { main, watchRecord } from "../mailbox.mjs";

const execFileP = promisify(execFile);

function run(dir, ...args) {
	return execFileSync(process.execPath, [CLI, ...args], {
		env: { ...process.env, MAILBOX_DIR: dir },
		encoding: "utf8",
	});
}

// Spawn several CLI invocations as real concurrent child processes (R2.F1's
// interleavings cannot be exercised with sequential calls).
async function runConcurrent(dir, ...cmds) {
	return Promise.all(
		cmds.map((args) =>
			execFileP(process.execPath, [CLI, ...args], {
				env: { ...process.env, MAILBOX_DIR: dir },
				encoding: "utf8",
				maxBuffer: 1024 * 1024,
			})
				.then(({ stdout }) => ({ code: 0, stdout }))
				.catch((err) => ({
					code: err.code ?? 1,
					stdout: err.stdout ?? "",
					stderr: err.stderr ?? "",
				})),
		),
	);
}

function assertWithinVocabulary(code, context) {
	assert.ok(
		[0, 2, 3, 4].includes(code),
		`${context}: exit ${code} outside 0/2/3/4`,
	);
}

test("R3.F1 regression: dispatch on a cancelled record is an explicit no-op, never a resurrection", () => {
	// variant 1 (the review's probe): reply → cancel → dispatch → consume delivers?
	const dir = makeDir();
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"i",
	);
	run(dir, "dispatch", "--id", "r1");
	run(
		dir,
		"reply",
		"--id",
		"r1",
		"--worker",
		"w1",
		"--status",
		"DONE",
		"--report",
		"x",
	);
	run(dir, "cancel", "--id", "r1");

	const out = run(dir, "dispatch", "--id", "r1");
	assert.match(out, /ignored: request is cancelled \(no-op\)/);
	let record = JSON.parse(run(dir, "show", "--id", "r1"));
	assert.equal(record.state, "cancelled");

	// the reply cannot deliver past the cancel
	const err = runExpectFailure(
		dir,
		"consume",
		"--id",
		"r1",
		"--requester",
		"q1",
	);
	assert.match(err.stderr, /is cancelled; no delivery/);
	assert.equal(JSON.parse(run(dir, "show", "--id", "r1")).delivered, false);

	// variant 2: cancel → dispatch → reply — a fresh outcome must not bind
	const dir2 = makeDir();
	run(
		dir2,
		"register",
		"--id",
		"r2",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"i",
	);
	run(dir2, "cancel", "--id", "r2");
	assert.match(
		run(dir2, "dispatch", "--id", "r2"),
		/ignored: request is cancelled/,
	);
	const err2 = runExpectFailure(
		dir2,
		"reply",
		"--id",
		"r2",
		"--worker",
		"w1",
		"--status",
		"DONE",
	);
	assert.match(err2.stderr, /the request is cancelled; no outcome can bind/);
	record = JSON.parse(run(dir2, "show", "--id", "r2"));
	assert.equal(record.state, "cancelled");
	assert.equal(record.reply, null);
});

test("R3.F2 regression: unknown option names are usage rejections; values still verbatim", () => {
	const dir = makeDir();
	// typo'd option name: usage exit 2, nothing persisted
	const err = runExpectFailure(
		dir,
		"register",
		"--id",
		"c2",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"i",
		"--reqestor",
		"typo",
	);
	assert.match(err.stderr, /unknown option --reqestor for command "register"/);
	assert.equal(err.status, 2);
	assert.equal(run(dir, "list"), ""); // nothing persisted

	// --opt=value form with an unknown name: same rejection
	const err2 = runExpectFailure(
		dir,
		"reply",
		"--id",
		"ghost",
		"--worker=w1",
		"--status=DONE",
		"--bogus=x",
	);
	assert.match(err2.stderr, /unknown option --bogus for command "reply"/);
	assert.equal(err2.status, 2);

	// R1.F4 contract intact: values beginning with -- are consumed verbatim
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"--weird flag-like text",
	);
	assert.equal(
		JSON.parse(run(dir, "show", "--id", "r1")).instruction,
		"--weird flag-like text",
	);
});

test("R3.F3 regression: unreadable store directory exits within the vocabulary", () => {
	if (process.getuid() === 0) return; // chmod 000 cannot block root
	const dir = makeDir();
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"i",
	);
	fs.chmodSync(dir, 0o000);
	let err;
	try {
		run(dir, "list");
		err = null;
	} catch (e) {
		err = e;
	}
	fs.chmodSync(dir, 0o700);
	assert.ok(err, "expected list to fail on an unreadable store dir");
	assert.equal(err.status, 3);
	assert.match(err.stderr, /cannot read store directory/);
	assert.ok(!/\n {4}at /.test(err.stderr), "raw stack trace leaked");
	// recovery: readable again, everything works
	assert.match(run(dir, "list"), /^r1\t/);
});

function runExpectFailure(dir, ...args) {
	try {
		run(dir, ...args);
		assert.fail(`expected non-zero exit for: ${args.join(" ")}`);
	} catch (err) {
		assert.ok(err.status > 0, `non-zero exit expected, got ${err.status}`);
		return err;
	}
}

function makeDir() {
	return fs.mkdtempSync(path.join(os.tmpdir(), "mailbox-test-"));
}

function writeRecord(dir, name, record) {
	fs.writeFileSync(path.join(dir, name), JSON.stringify(record));
}

function setupWatch(dir) {
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"i",
	);
	run(dir, "dispatch", "--id", "r1");
}

function startWatch(dir, id = "r1", timeoutMs = 5000, extraEnv = {}) {
	const child = spawn(
		process.execPath,
		[CLI, "watch", "--id", id, "--timeout", String(timeoutMs)],
		{
			env: { ...process.env, MAILBOX_DIR: dir, ...extraEnv },
			stdio: ["ignore", "pipe", "pipe"],
		},
	);
	let stdout = "";
	let stderr = "";
	child.stdout.setEncoding("utf8");
	child.stderr.setEncoding("utf8");
	child.stdout.on("data", (chunk) => {
		stdout += chunk;
	});
	child.stderr.on("data", (chunk) => {
		stderr += chunk;
	});
	const closed = new Promise((resolve, reject) => {
		child.on("error", reject);
		child.on("close", (code, signal) =>
			resolve({ code, signal, stdout, stderr }),
		);
	});
	return { child, closed, stdout: () => stdout, stderr: () => stderr };
}

async function stopWatch(watch) {
	if (watch.child.exitCode === null && watch.child.signalCode === null) {
		watch.child.kill("SIGKILL");
	}
	await watch.closed.catch(() => {});
}

async function closedWithin(watch, timeoutMs = 5000) {
	let timer;
	try {
		return await Promise.race([
			watch.closed,
			new Promise((_, reject) => {
				timer = setTimeout(
					() =>
						reject(
							new Error(
								`watch did not exit within ${timeoutMs}ms: ${watch.stderr()}`,
							),
						),
					timeoutMs,
				);
			}),
		]);
	} finally {
		clearTimeout(timer);
	}
}

function assertWatchRunning(watch, context) {
	assert.equal(watch.child.exitCode, null, `${context}: ${watch.stderr()}`);
	assert.equal(watch.child.signalCode, null, `${context}: ${watch.stderr()}`);
}

function sleep(ms) {
	return new Promise((resolve) => setTimeout(resolve, ms));
}

async function runListProcess(dir, { shared = false } = {}) {
	const args = shared
		? [
				"--input-type=module",
				"-e",
				`
          import { list } from ${JSON.stringify(new URL("../lib/list.mjs", import.meta.url).href)};
          const result = await list(process.env.MAILBOX_DIR);
          process.stdout.write(JSON.stringify(result));
        `,
			]
		: [CLI, "list"];
	try {
		const { stdout, stderr } = await execFileP(process.execPath, args, {
			env: { ...process.env, MAILBOX_DIR: dir },
			encoding: "utf8",
			timeout: 5000,
		});
		return { code: 0, stdout, stderr };
	} catch (err) {
		return {
			code: typeof err.code === "number" ? err.code : 1,
			stdout: err.stdout ?? "",
			stderr: err.stderr ?? "",
		};
	}
}

async function withRenameGate(dir, requestId, args, scenario) {
	const gateDir = makeDir();
	const child = spawn(
		process.execPath,
		[
			"--import",
			new URL("./rename-gate.mjs", import.meta.url).pathname,
			CLI,
			...args,
		],
		{
			env: {
				...process.env,
				MAILBOX_DIR: dir,
				MAILBOX_TEST_RENAME_GATE_DIR: gateDir,
				MAILBOX_TEST_RENAME_GATE_ID: requestId,
			},
			stdio: ["ignore", "pipe", "pipe"],
		},
	);
	let stdout = "";
	let stderr = "";
	child.stdout.setEncoding("utf8");
	child.stderr.setEncoding("utf8");
	child.stdout.on("data", (chunk) => {
		stdout += chunk;
	});
	child.stderr.on("data", (chunk) => {
		stderr += chunk;
	});
	const closed = new Promise((resolve) => {
		child.on("error", (error) =>
			resolve({
				code: 1,
				signal: null,
				stdout,
				stderr: `${stderr}\n${error.message}`,
			}),
		);
		child.on("close", (code, signal) =>
			resolve({ code, signal, stdout, stderr }),
		);
	});
	const release = async () => {
		fs.writeFileSync(path.join(gateDir, "release"), "release");
		const result = await closed;
		assert.equal(result.code, 0, `writer failed: ${result.stderr}`);
	};
	try {
		const paused = path.join(gateDir, "paused");
		const deadline = Date.now() + 5000;
		while (!fs.existsSync(paused)) {
			if (child.exitCode !== null || child.signalCode !== null) {
				throw new Error(`writer exited before rename gate: ${stderr}`);
			}
			if (Date.now() >= deadline) {
				throw new Error(`writer did not reach rename gate: ${stderr}`);
			}
			await sleep(10);
		}
		await scenario(release);
	} finally {
		fs.writeFileSync(path.join(gateDir, "release"), "release");
		if (child.exitCode === null && child.signalCode === null)
			child.kill("SIGKILL");
		await closed;
		fs.rmSync(gateDir, { recursive: true, force: true });
	}
}

// --- R2.F1: concurrency (real concurrent processes) ---
// Standing coverage requirement (issue #50, decision 013): any future
// store-level or locking change extends this real-concurrent-process
// section instead of regressing to sequential-only tests. The lock
// wait-timeout (busy) path is covered by the R3.F2 test at the end of
// this section; the crashed-holder path is covered by the R4.F1 tests
// (the flock redesign removed the stale-steal mechanism the original
// R3.F2 stale test exercised, added after the round-3 review found the
// earlier "included" wording outran the actual suite).

async function concurrencyProbes(_dir) {
	const results = {};
	for (const [name, setup, cmds] of [
		[
			"consume-vs-reply",
			(d) => {
				run(
					d,
					"register",
					"--id",
					"r1",
					"--requester",
					"q1",
					"--worker",
					"w1",
					"--instruction",
					"i",
				);
				run(d, "dispatch", "--id", "r1");
			},
			() => [
				["consume", "--id", "r1", "--requester", "q1"],
				[
					"reply",
					"--id",
					"r1",
					"--worker",
					"w1",
					"--status",
					"DONE",
					"--report",
					"x",
				],
				["consume", "--id", "r1", "--requester", "q1"],
				["consume", "--id", "r1", "--requester", "q1"],
			],
		],
		[
			"consume-race",
			(d) => {
				run(
					d,
					"register",
					"--id",
					"r1",
					"--requester",
					"q1",
					"--worker",
					"w1",
					"--instruction",
					"i",
				);
				run(d, "dispatch", "--id", "r1");
				run(d, "reply", "--id", "r1", "--worker", "w1", "--status", "DONE");
			},
			() => [
				["consume", "--id", "r1", "--requester", "q1"],
				["consume", "--id", "r1", "--requester", "q1"],
				["consume", "--id", "r1", "--requester", "q1"],
				["consume", "--id", "r1", "--requester", "q1"],
			],
		],
		[
			"register-race",
			() => {},
			() => [
				[
					"register",
					"--id",
					"r1",
					"--requester",
					"q1",
					"--worker",
					"w1",
					"--instruction",
					"one",
				],
				[
					"register",
					"--id",
					"r1",
					"--requester",
					"q2",
					"--worker",
					"w2",
					"--instruction",
					"two",
				],
				[
					"register",
					"--id",
					"r1",
					"--requester",
					"q3",
					"--worker",
					"w3",
					"--instruction",
					"three",
				],
			],
		],
		[
			"reply-vs-cancel",
			(d) => {
				run(
					d,
					"register",
					"--id",
					"r1",
					"--requester",
					"q1",
					"--worker",
					"w1",
					"--instruction",
					"i",
				);
				run(d, "dispatch", "--id", "r1");
			},
			() => [
				["reply", "--id", "r1", "--worker", "w1", "--status", "DONE"],
				["cancel", "--id", "r1"],
			],
		],
	]) {
		const d = makeDir();
		setup(d);
		results[name] = { outcomes: await runConcurrent(d, ...cmds()), dir: d };
	}
	return results;
}

test("R2.F1 regression: concurrent consume polling cannot erase a reply", async () => {
	const { outcomes, dir } = (await concurrencyProbes(makeDir()))[
		"consume-vs-reply"
	];
	for (const o of outcomes) assertWithinVocabulary(o.code, "consume-vs-reply");
	// the reply, if acknowledged, is never erased — and survives in the store
	const record = JSON.parse(run(dir, "show", "--id", "r1"));
	const acknowledged = outcomes.some((o) => /reply recorded/.test(o.stdout));
	assert.ok(
		record.reply !== null || !acknowledged,
		"an acknowledged reply was erased",
	);
	// record reflects a serialized state, not a partial overwrite
	assert.ok(record.reply === null || record.reply.status === "DONE");
});

test("R2.F1 regression: concurrent consumes — at most one delivery acknowledged", async () => {
	const { outcomes, dir } = (await concurrencyProbes(makeDir()))[
		"consume-race"
	];
	for (const o of outcomes) assertWithinVocabulary(o.code, "consume-race");
	const delivered = outcomes.filter((o) =>
		/delivered reply for r1/.test(o.stdout),
	).length;
	assert.ok(delivered >= 1, "the settled reply was never delivered");
	const record = JSON.parse(run(dir, "show", "--id", "r1"));
	assert.equal(record.delivered, true);
	assert.equal(record.reply.status, "DONE");
	// the delivered mark is set exactly once in the persisted attempt log
	assert.equal(
		record.deliveryAttempts.filter((a) => a.result === "delivered").length,
		1,
	);
});

test("R2.F1 regression: concurrent registrations — at most one live expectation", async () => {
	const { outcomes, dir } = (await concurrencyProbes(makeDir()))[
		"register-race"
	];
	for (const o of outcomes) assertWithinVocabulary(o.code, "register-race");
	const registered = outcomes.filter((o) => /registered r1/.test(o.stdout));
	assert.ok(
		registered.length <= 1,
		`expected at most one successful registration, got ${registered.length}`,
	);
	const record = JSON.parse(run(dir, "show", "--id", "r1"));
	// the stored record matches exactly one of the attempted registrations
	assert.ok(["q1", "q2", "q3"].includes(record.requester));
	assert.equal(registered.length, 1); // someone must win; none silently overwritten
});

test("R2.F1 regression: concurrent reply and cancel — no acknowledged effect lost", async () => {
	const { outcomes, dir } = (await concurrencyProbes(makeDir()))[
		"reply-vs-cancel"
	];
	for (const o of outcomes) assertWithinVocabulary(o.code, "reply-vs-cancel");
	const record = JSON.parse(run(dir, "show", "--id", "r1"));
	// each acknowledged command's effect is present in the store
	if (outcomes.some((o) => /reply recorded/.test(o.stdout))) {
		assert.ok(record.reply !== null, "an acknowledged reply vanished");
	}
	if (outcomes.some((o) => /cancelled r1/.test(o.stdout))) {
		assert.equal(record.state, "cancelled");
	}
});

/**
 * claim: pr-145-review-r3-SC-1/PR145:R3.F2/test_r3_f2_busy_lock_wait_timeout_rejects_a_concurrent_contender_with_exit_3
 * claim text: a contender whose lock wait exceeds the five-second deadline is rejected with a clean busy exit 3 and the record is unchanged
 * scenario: Scenario: Lock wait timeout rejects a concurrent contender
 *   Given a dispatched request with a persisted reply
 *   And one real process holds the request's per-request lock
 *   When another real mailbox process attempts to consume before the lock is released
 *   And the lock wait exceeds five seconds
 *   Then the contender exits 3 with a clean busy rejection and no stack trace
 *   And the record remains undelivered and unchanged
 */
test("R3.F2 busy: lock wait timeout rejects a concurrent contender with exit 3", async () => {
	const dir = makeDir();
	setupWatch(dir);
	run(
		dir,
		"reply",
		"--id",
		"r1",
		"--worker",
		"w1",
		"--status",
		"DONE",
		"--report",
		"x",
	);
	const before = JSON.parse(run(dir, "show", "--id", "r1"));
	// a real process holds the per-request lock past the contender's deadline;
	// the "LOCKED" line printed from inside the lock body is the held-the-lock
	// handshake — polling for the lock file's existence is not enough under
	// flock, where the file is created at open, before the lock is acquired
	const storeUrl = new URL("../lib/store.mjs", import.meta.url).pathname;
	const holder = spawn(
		process.execPath,
		[
			"-e",
			`import(${JSON.stringify(storeUrl)}).then(m => m.withLock(${JSON.stringify(dir)}, "r1", () => { console.log("LOCKED"); return new Promise((r) => setTimeout(r, 9000)); }))`,
		],
		{ stdio: ["ignore", "pipe", "ignore"] },
	);
	try {
		let locked = "";
		holder.stdout.on("data", (d) => {
			locked += d;
		});
		for (let i = 0; i < 100 && !locked.includes("LOCKED"); i++) {
			await new Promise((r) => setTimeout(r, 25));
		}
		assert.ok(locked.includes("LOCKED"), "holder never acquired the lock");
		const [contender] = await runConcurrent(dir, [
			"consume",
			"--id",
			"r1",
			"--requester",
			"q1",
		]);
		assert.equal(contender.code, 3, contender.stderr);
		assert.match(contender.stderr, /is busy \(lock held\); retry later/);
		assert.doesNotMatch(contender.stderr, /\n\s+at /, "raw stack trace leaked");
		// the record remains undelivered and unchanged
		assert.deepEqual(JSON.parse(run(dir, "show", "--id", "r1")), before);
	} finally {
		holder.kill("SIGKILL");
	}
});

/**
 * claim: pr-145-review-r4-SC-1/PR145:R4.F1/test_r4_f1_a_crashed_holders_leftover_lock_file_blocks_nothing_and_contenders_deliver_exactly_once
 * claim text: after a crashed holder leaves its lock file behind (the flock is kernel-released on process death, the file stays), two real contenders race; both finish inside the exit vocabulary, delivery is exactly once, and a fresh contender acquires the lock immediately (no staleness wait)
 * scenario: Scenario: Contenders proceed past a crashed holder's leftover lock
 *   Given a dispatched request with a persisted reply
 *   And a crashed holder left its lock file behind, unlocked by the kernel
 *   When two real mailbox consume processes contend for the request
 *   Then both contenders complete within the documented exit vocabulary
 *   And the reply is delivered exactly once
 *   And the lock is released (a fresh contender acquires immediately)
 */
test("R4.F1: a crashed holder's leftover lock file blocks nothing; contenders deliver exactly once", async () => {
	const dir = makeDir();
	setupWatch(dir);
	run(
		dir,
		"reply",
		"--id",
		"r1",
		"--worker",
		"w1",
		"--status",
		"DONE",
		"--report",
		"x",
	);
	// a crashed holder leaves its lock file behind — the flock is released by
	// the kernel on process death, so the leftover file is simply unlocked
	// (the flock design has no file-age notion; backdating is meaningless)
	fs.writeFileSync(path.join(dir, "r1.json.lock"), "");
	const outcomes = await runConcurrent(
		dir,
		["consume", "--id", "r1", "--requester", "q1"],
		["consume", "--id", "r1", "--requester", "q1"],
	);
	for (const o of outcomes) assertWithinVocabulary(o.code, "r4f1-leftover");
	const delivered = outcomes.filter((o) =>
		/delivered reply for r1/.test(o.stdout),
	).length;
	assert.equal(delivered, 1, `expected exactly one delivery, got ${delivered}`);
	const record = JSON.parse(run(dir, "show", "--id", "r1"));
	assert.equal(record.delivered, true);
	assert.equal(
		record.deliveryAttempts.filter((a) => a.result === "delivered").length,
		1,
	);
	// the lock is released: a fresh contender acquires immediately — if the
	// leftover file still held the lock this would reject with busy (exit 3)
	// after the full wait timeout instead of returning
	const store = await import(
		new URL("../lib/store.mjs", import.meta.url).pathname
	);
	const t0 = Date.now();
	await store.withLock(dir, "r1", () => {});
	assert.ok(Date.now() - t0 < 2000, "leftover lock file still held the lock");
});

/**
 * claim: pr-145-review-r4-SC-2/PR145:R4.F1/test_r4_f1_a_sigkilled_holder_releases_the_lock_and_concurrent_contenders_deliver_exactly_once_on_every_repetition
 * claim text: repeated real regression — a holder SIGKILLed while holding the per-request lock loses it by process death; two real concurrent contenders then deliver exactly once, on every repetition
 * scenario: Scenario: A SIGKILLed holder never blocks or duplicates delivery
 *   Given a dispatched request with a persisted reply
 *   And a real holder process holds the per-request lock
 *   When the holder is SIGKILLed while holding the lock
 *   And two real mailbox consume processes contend for the request
 *   Then both contenders complete within the documented exit vocabulary
 *   And the reply is delivered exactly once
 *   And this holds on every repetition of the loop
 */
test("R4.F1 regression: a SIGKILLed holder releases the lock; concurrent contenders deliver exactly once, every rep", async () => {
	const storeUrl = new URL("../lib/store.mjs", import.meta.url).pathname;
	const reps = 20;
	for (let i = 0; i < reps; i++) {
		const id = `r${i}`;
		const dir = makeDir();
		// per-rep fresh request: register, dispatch, reply — each rep gets its
		// own undelivered settled request so exactly-once is asserted every time
		run(
			dir,
			"register",
			"--id",
			id,
			"--requester",
			"q1",
			"--worker",
			"w1",
			"--instruction",
			"i",
		);
		run(dir, "dispatch", "--id", id);
		run(
			dir,
			"reply",
			"--id",
			id,
			"--worker",
			"w1",
			"--status",
			"DONE",
			"--report",
			"x",
		);
		// a real holder acquires the lock and parks inside the lock body; the
		// "LOCKED" line printed from inside the body is the held-the-lock
		// handshake (it cannot appear before the flock is actually held). The
		// body's timer keeps the holder's event loop alive — a promise with no
		// pending work would let the holder exit on its own before the kill
		const holder = spawn(
			process.execPath,
			[
				"-e",
				`import(${JSON.stringify(storeUrl)}).then(m => m.withLock(${JSON.stringify(dir)}, ${JSON.stringify(id)}, () => { console.log("LOCKED"); return new Promise((r) => setTimeout(r, 60000)); }))`,
			],
			{ stdio: ["ignore", "pipe", "ignore"] },
		);
		const holderExited = new Promise((r) => holder.once("exit", r));
		let locked = "";
		holder.stdout.on("data", (d) => {
			locked += d;
		});
		for (let j = 0; j < 100 && !locked.includes("LOCKED"); j++) {
			await sleep(25);
		}
		assert.ok(
			locked.includes("LOCKED"),
			`rep ${i}: holder never acquired the lock`,
		);
		holder.kill("SIGKILL");
		// the kernel releases the flock on process death — wait out the exit so
		// contenders never race a live holder
		await holderExited;
		const outcomes = await runConcurrent(
			dir,
			["consume", "--id", id, "--requester", "q1"],
			["consume", "--id", id, "--requester", "q1"],
		);
		for (const o of outcomes) assertWithinVocabulary(o.code, `r4f1-rep-${i}`);
		const delivered = outcomes.filter((o) =>
			new RegExp(`delivered reply for ${id}`).test(o.stdout),
		).length;
		assert.equal(
			delivered,
			1,
			`rep ${i}: expected exactly one delivery, got ${delivered}`,
		);
	}
});

test("register creates a reply expectation before exposure", () => {
	const dir = makeDir();
	const out = run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"do the thing",
	);
	assert.match(out, /registered r1 \(pending\)/);

	// discoverable as pending, no outcome
	const list = run(dir, "list", "--pending");
	assert.match(list, /^r1\t/);
	const record = JSON.parse(run(dir, "show", "--id", "r1"));
	assert.equal(record.state, "pending");
	assert.equal(record.reply, null);
	assert.equal(record.delivered, false);
	assert.equal(record.requester, "q1");
	assert.equal(record.worker, "w1");
	assert.equal(record.instruction, "do the thing");
});

test("re-registration with a live expectation is rejected, original unchanged", () => {
	const dir = makeDir();
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"first instruction",
	);

	const err = runExpectFailure(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q2",
		"--worker",
		"w2",
		"--instruction",
		"second instruction",
	);
	assert.match(err.stderr, /already has a live expectation/);

	// original unchanged — no silent overwrite
	const record = JSON.parse(run(dir, "show", "--id", "r1"));
	assert.equal(record.instruction, "first instruction");
	assert.equal(record.requester, "q1");
});

test("reply is persisted against the original request", () => {
	const dir = makeDir();
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"i",
	);
	run(dir, "dispatch", "--id", "r1");
	const out = run(
		dir,
		"reply",
		"--id",
		"r1",
		"--worker",
		"w1",
		"--status",
		"DONE",
		"--report",
		"all done",
	);
	assert.match(out, /reply recorded for r1 \(DONE\)/);

	const record = JSON.parse(run(dir, "show", "--id", "r1"));
	assert.equal(record.reply.status, "DONE");
	assert.equal(record.reply.report, "all done");
	assert.equal(record.reply.worker, "w1");
	assert.ok(record.reply.submittedAt);
	// no longer pending
	assert.equal(run(dir, "list", "--pending"), "");
});

test("duplicate reply keeps the first — one logical delivery", () => {
	const dir = makeDir();
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"i",
	);
	run(dir, "dispatch", "--id", "r1");
	run(
		dir,
		"reply",
		"--id",
		"r1",
		"--worker",
		"w1",
		"--status",
		"DONE",
		"--report",
		"first",
	);
	const out = run(
		dir,
		"reply",
		"--id",
		"r1",
		"--worker",
		"w1",
		"--status",
		"FAILED",
		"--report",
		"second",
	);
	assert.match(out, /ignored: first reply \(DONE\) already persisted/);

	const record = JSON.parse(run(dir, "show", "--id", "r1"));
	assert.equal(record.reply.status, "DONE");
	assert.equal(record.reply.report, "first");
});

test("replaced worker identity cannot bind a reply; attempt stays inspectable", () => {
	const dir = makeDir();
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"i",
	);
	run(dir, "dispatch", "--id", "r1");
	const err = runExpectFailure(
		dir,
		"reply",
		"--id",
		"r1",
		"--worker",
		"w2",
		"--status",
		"DONE",
		"--report",
		"from impostor",
	);
	assert.match(
		err.stderr,
		/does not match the dispatched worker identity "w1"/,
	);

	const record = JSON.parse(run(dir, "show", "--id", "r1"));
	// no outcome bound to the new session; rejected reply inspectable
	assert.equal(record.reply, null);
	assert.equal(record.rejectedReplies.length, 1);
	assert.equal(record.rejectedReplies[0].worker, "w2");
	assert.equal(record.rejectedReplies[0].status, "DONE");
	assert.equal(record.rejectedReplies[0].report, "from impostor");
	assert.ok(record.rejectedReplies[0].rejectedAt);
});

test("R1.F2 regression: reply to a cancelled request is rejected, attempt inspectable", () => {
	const dir = makeDir();
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"i",
	);
	run(dir, "cancel", "--id", "r1");

	const err = runExpectFailure(
		dir,
		"reply",
		"--id",
		"r1",
		"--worker",
		"w1",
		"--status",
		"DONE",
		"--report",
		"late reply",
	);
	assert.match(err.stderr, /the request is cancelled; no outcome can bind/);

	const record = JSON.parse(run(dir, "show", "--id", "r1"));
	// no outcome bound on the cancelled expectation; attempt stays inspectable
	assert.equal(record.reply, null);
	assert.equal(record.rejectedReplies.length, 1);
	assert.equal(record.rejectedReplies[0].worker, "w1");
	assert.equal(record.rejectedReplies[0].status, "DONE");
	assert.equal(record.rejectedReplies[0].report, "late reply");
	assert.ok(record.rejectedReplies[0].rejectedAt);
});

test("non-vocabulary status is rejected", () => {
	const dir = makeDir();
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"i",
	);
	run(dir, "dispatch", "--id", "r1");
	for (const status of ["PENDING", "done", "OK"]) {
		const err = runExpectFailure(
			dir,
			"reply",
			"--id",
			"r1",
			"--worker",
			"w1",
			"--status",
			status,
		);
		assert.match(err.stderr, /outside the vocabulary/);
	}
	// nothing bound
	const record = JSON.parse(run(dir, "show", "--id", "r1"));
	assert.equal(record.reply, null);
});

// --- unit-003: delivery ---

test("exactly-once consumption — late re-delivery is a no-op", () => {
	const dir = makeDir();
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"i",
	);
	run(dir, "dispatch", "--id", "r1");
	run(
		dir,
		"reply",
		"--id",
		"r1",
		"--worker",
		"w1",
		"--status",
		"DONE",
		"--report",
		"all done",
	);

	const out = run(dir, "consume", "--id", "r1", "--requester", "q1");
	assert.match(out, /delivered reply for r1: DONE — all done/);

	const record = JSON.parse(run(dir, "show", "--id", "r1"));
	assert.equal(record.delivered, true);
	assert.ok(record.deliveredAt);

	// late re-delivery attempt after consumption is a no-op
	const again = run(dir, "consume", "--id", "r1", "--requester", "q1");
	assert.match(again, /already delivered; re-delivery is a no-op/);
	const after = JSON.parse(run(dir, "show", "--id", "r1"));
	assert.equal(after.deliveredAt, record.deliveredAt);
});

test("reply survives an unreachable requester — redelivered later", () => {
	const dir = makeDir();
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"i",
	);
	run(dir, "dispatch", "--id", "r1");
	run(
		dir,
		"reply",
		"--id",
		"r1",
		"--worker",
		"w1",
		"--status",
		"NEEDS_INPUT",
		"--report",
		"question",
	);

	// requester unreachable: no consume happens; the reply stays persisted
	let record = JSON.parse(run(dir, "show", "--id", "r1"));
	assert.equal(record.reply.status, "NEEDS_INPUT");
	assert.equal(record.delivered, false);

	// later re-attempt delivers; nothing was lost
	const out = run(dir, "consume", "--id", "r1", "--requester", "q1");
	assert.match(out, /delivered reply for r1: NEEDS_INPUT/);
	record = JSON.parse(run(dir, "show", "--id", "r1"));
	assert.equal(record.delivered, true);
});

test("paused requester holds the reply as inspectable state", () => {
	const dir = makeDir();
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"i",
	);
	run(dir, "dispatch", "--id", "r1");
	run(dir, "reply", "--id", "r1", "--worker", "w1", "--status", "DONE");

	const paused = run(dir, "pause", "--id", "r1");
	assert.match(paused, /paused r1/);

	const held = run(dir, "consume", "--id", "r1", "--requester", "q1");
	assert.match(held, /held: requester is paused/);
	const record = JSON.parse(run(dir, "show", "--id", "r1"));
	// no delivery while paused; reply remains held and inspectable
	assert.equal(record.delivered, false);
	assert.equal(record.reply.status, "DONE");
	assert.equal(record.paused, true);

	// resume, then delivery proceeds
	run(dir, "resume", "--id", "r1");
	assert.match(
		run(dir, "consume", "--id", "r1", "--requester", "q1"),
		/delivered reply for r1: DONE/,
	);
});

test("requester identity change refuses delivery until explicit rebind", () => {
	const dir = makeDir();
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"i",
	);
	run(dir, "dispatch", "--id", "r1");
	run(dir, "reply", "--id", "r1", "--worker", "w1", "--status", "DONE");

	// requester session restarted under a new identity
	const err = runExpectFailure(
		dir,
		"consume",
		"--id",
		"r1",
		"--requester",
		"q2",
	);
	assert.match(
		err.stderr,
		/does not match the registered requester "q1"; explicit rebind required/,
	);
	let record = JSON.parse(run(dir, "show", "--id", "r1"));
	assert.equal(record.delivered, false);
	assert.equal(
		record.deliveryAttempts.at(-1).result,
		"refused-identity-change",
	);

	// explicit rebind, then delivery proceeds
	assert.match(
		run(dir, "rebind", "--id", "r1", "--requester", "q2"),
		/rebound r1 to requester "q2"/,
	);
	assert.match(
		run(dir, "consume", "--id", "r1", "--requester", "q2"),
		/delivered reply for r1: DONE/,
	);
	record = JSON.parse(run(dir, "show", "--id", "r1"));
	assert.equal(record.requester, "q2");
	assert.equal(record.delivered, true);
	assert.equal(record.rebinds.length, 1);
	assert.equal(record.rebinds[0].from, "q1");
});

test("issue#161: a replaced worker rebinds its worker identity and its late reply is accepted", () => {
	const dir = makeDir();
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"i",
	);
	run(dir, "dispatch", "--id", "r1");

	// worker pane restarted: the replacement identity cannot bind a reply
	const err = runExpectFailure(
		dir,
		"reply",
		"--id",
		"r1",
		"--worker",
		"w2",
		"--status",
		"DONE",
		"--report",
		"late",
	);
	assert.match(
		err.stderr,
		/does not match the dispatched worker identity "w1"/,
	);
	assert.equal(JSON.parse(run(dir, "show", "--id", "r1")).reply, null);

	// explicit worker-role rebind — the only path back for the replacement session
	assert.match(
		run(dir, "rebind", "--id", "r1", "--worker", "w2"),
		/rebound r1 to worker "w2"/,
	);
	assert.match(
		run(
			dir,
			"reply",
			"--id",
			"r1",
			"--worker",
			"w2",
			"--status",
			"DONE",
			"--report",
			"late",
		),
		/reply recorded for r1 \(DONE\)/,
	);
	const record = JSON.parse(run(dir, "show", "--id", "r1"));
	assert.equal(record.worker, "w2");
	assert.equal(record.reply.status, "DONE");
	assert.equal(record.rebinds.length, 1);
	assert.equal(record.rebinds[0].role, "worker");
	assert.equal(record.rebinds[0].from, "w1");
	assert.equal(record.rebinds[0].to, "w2");
	// requester delivery unaffected
	assert.match(
		run(dir, "consume", "--id", "r1", "--requester", "q1"),
		/delivered reply for r1: DONE/,
	);
});

test("issue#161: rebind requires exactly one of --requester or --worker", () => {
	const dir = makeDir();
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"i",
	);
	const neither = runExpectFailure(dir, "rebind", "--id", "r1");
	assert.equal(neither.status, 2);
	assert.match(neither.stderr, /exactly one of --requester or --worker/);
	const both = runExpectFailure(
		dir,
		"rebind",
		"--id",
		"r1",
		"--requester",
		"q2",
		"--worker",
		"w2",
	);
	assert.equal(both.status, 2);
	assert.match(both.stderr, /exactly one of --requester or --worker/);
	// same-identity worker rebind is a no-op like the requester one
	assert.match(
		run(dir, "rebind", "--id", "r1", "--worker", "w1"),
		/already bound to worker "w1"/,
	);
});

test("R1.F1 regression: registration after cancel supersedes the cancelled record", () => {
	const dir = makeDir();
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"first",
	);
	run(dir, "cancel", "--id", "r1");

	// re-registration after cancel succeeds with the new parameters
	const out = run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q2",
		"--worker",
		"w2",
		"--instruction",
		"second",
	);
	assert.match(out, /registered r1 \(pending\)/);

	const record = JSON.parse(run(dir, "show", "--id", "r1"));
	assert.equal(record.requester, "q2");
	assert.equal(record.worker, "w2");
	assert.equal(record.instruction, "second");
	assert.equal(record.state, "pending");
	assert.equal(record.reply, null);
	// fresh record: cancelled history does not leak into the new expectation
	assert.equal(record.paused, false);
	assert.equal(record.delivered, false);

	// a live (non-cancelled) expectation is still rejected, original unchanged
	const err = runExpectFailure(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q3",
		"--worker",
		"w3",
		"--instruction",
		"third",
	);
	assert.match(err.stderr, /already has a live expectation/);
	assert.equal(
		JSON.parse(run(dir, "show", "--id", "r1")).instruction,
		"second",
	);
});

test("R3.F4 regression: re-registration archives the cancelled record with its history", () => {
	const dir = makeDir();
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"i",
	);
	run(dir, "cancel", "--id", "r1");
	// a late reply is rejected and recorded on the cancelled record
	runExpectFailure(
		dir,
		"reply",
		"--id",
		"r1",
		"--worker",
		"w1",
		"--status",
		"DONE",
		"--report",
		"late",
	);

	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q2",
		"--worker",
		"w2",
		"--instruction",
		"fresh",
	);

	// fresh record has no inherited history
	const record = JSON.parse(run(dir, "show", "--id", "r1"));
	assert.equal(record.rejectedReplies.length, 0);
	assert.equal(record.state, "pending");

	// the superseded cancelled record is archived, inspectable, history intact
	const archives = fs
		.readdirSync(dir)
		.filter((n) => /^r1\.cancelled\..+\.json$/.test(n));
	assert.equal(archives.length, 1);
	const archived = JSON.parse(
		fs.readFileSync(path.join(dir, archives[0]), "utf8"),
	);
	assert.equal(archived.state, "cancelled");
	assert.equal(archived.rejectedReplies.length, 1);
	assert.equal(archived.rejectedReplies[0].report, "late");

	// archives are not live expectations: not listed, not showable by id
	assert.equal(JSON.parse(run(dir, "show", "--id", "r1")).requestId, "r1");
	assert.equal(run(dir, "list").split("\n").filter(Boolean).length, 1);
});

test("cancel stops delivery and removes the request from pending", () => {
	const dir = makeDir();
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"i",
	);
	assert.match(run(dir, "cancel", "--id", "r1"), /cancelled r1/);
	assert.equal(run(dir, "list", "--pending"), "");
	const err = runExpectFailure(
		dir,
		"consume",
		"--id",
		"r1",
		"--requester",
		"q1",
	);
	assert.match(err.stderr, /cancelled; no delivery/);
});

test("pause is settable by any client and is idempotent", () => {
	const dir = makeDir();
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"i",
	);
	// no identity check: any client may pause
	assert.match(run(dir, "pause", "--id", "r1"), /paused r1/);
	assert.match(run(dir, "pause", "--id", "r1"), /already paused \(no-op\)/);
});

test("consume before a reply settles is not an error and does not write the record", () => {
	const dir = makeDir();
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"i",
	);
	assert.match(
		run(dir, "consume", "--id", "r1", "--requester", "q1"),
		/no settled reply for r1/,
	);
	const record = JSON.parse(run(dir, "show", "--id", "r1"));
	// R2.F1: this path no longer persists the attempt — the write that made the
	// erase race possible; the outcome is reported on stdout only.
	assert.equal(record.deliveryAttempts.length, 0);
	assert.equal(record.delivered, false);
	assert.equal(record.reply, null);
});

test("rebind to the same identity is a no-op; consume of unknown id is not-found", () => {
	const dir = makeDir();
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"i",
	);
	assert.match(
		run(dir, "rebind", "--id", "r1", "--requester", "q1"),
		/already bound/,
	);
	const err = runExpectFailure(
		dir,
		"consume",
		"--id",
		"ghost",
		"--requester",
		"q1",
	);
	assert.match(err.stderr, /no request "ghost"/);
});

// --- store-level pending semantics ---

test("reply to an unknown requestId is not correlated (original requestId only)", () => {
	const dir = makeDir();
	const err = runExpectFailure(
		dir,
		"reply",
		"--id",
		"ghost",
		"--worker",
		"w1",
		"--status",
		"DONE",
	);
	assert.match(err.stderr, /no request "ghost"/);
});

test("dispatch marks the request dispatched; it remains discoverable as pending until a reply", () => {
	const dir = makeDir();
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"i",
	);
	run(dir, "dispatch", "--id", "r1");
	const record = JSON.parse(run(dir, "show", "--id", "r1"));
	assert.equal(record.state, "dispatched");
	assert.ok(record.dispatchedAt);
	// no reply bound → still pending per the feature file
	const list = run(dir, "list", "--pending");
	assert.match(list, /^r1\t/);
});

test("dispatch of an unknown request fails with not-found", () => {
	const dir = makeDir();
	const err = runExpectFailure(dir, "dispatch", "--id", "missing");
	assert.match(err.stderr, /no request "missing"/);
});

test("R1.F4 regression: option values may start with --; missing value still usage", () => {
	const dir = makeDir();
	// space-separated form consumes the next token positionally, even if it
	// starts with '--'
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"--weird flag-like text",
	);
	let record = JSON.parse(run(dir, "show", "--id", "r1"));
	assert.equal(record.instruction, "--weird flag-like text");

	// --opt=value form as the unambiguous alternative
	run(
		dir,
		"register",
		"--id=r2",
		"--requester=q1",
		"--worker=w1",
		"--instruction=--second --text",
	);
	record = JSON.parse(run(dir, "show", "--id", "r2"));
	assert.equal(record.instruction, "--second --text");

	// a bare flag at the end of argv is still a usage error (exit 2)
	const err = runExpectFailure(
		dir,
		"register",
		"--id",
		"r3",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
	);
	assert.match(err.stderr, /--instruction requires a value/);
	assert.equal(err.status, 2);
});

test("R2.F3 regression: consume acknowledges the reply before marking delivered", () => {
	const dir = makeDir();
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"i",
	);
	run(dir, "dispatch", "--id", "r1");
	run(
		dir,
		"reply",
		"--id",
		"r1",
		"--worker",
		"w1",
		"--status",
		"DONE",
		"--report",
		"all done",
	);

	// Simulate the crash window between print and mark: the save that would
	// set the delivered mark fails (test hook in save(), after the print).
	process.env.MAILBOX_FAIL_SAVE = "1";
	let code = 0,
		stdout = "",
		_stderr = "";
	try {
		stdout = run(dir, "consume", "--id", "r1", "--requester", "q1");
	} catch (e) {
		code = e.status;
		stdout = e.stdout;
		_stderr = e.stderr;
	}
	delete process.env.MAILBOX_FAIL_SAVE;
	// the requester received the reply BEFORE the mark failed to land
	assert.match(stdout, /delivered reply for r1: DONE — all done/);
	assert.ok(code > 0, "expected the simulated save failure to surface");
	const record = JSON.parse(run(dir, "show", "--id", "r1"));
	assert.equal(record.delivered, false);
	// the next consume re-delivers — the reply is never lost
	assert.match(
		run(dir, "consume", "--id", "r1", "--requester", "q1"),
		/delivered reply for r1: DONE — all done/,
	);
	assert.equal(JSON.parse(run(dir, "show", "--id", "r1")).delivered, true);
});

test("R2.F2 regression: non-parse read errors stay within the exit-code vocabulary", () => {
	const dir = makeDir();
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"i",
	);
	// a directory at a record path: EISDIR on read
	fs.mkdirSync(path.join(dir, "x.json"));

	const err = runExpectFailure(dir, "show", "--id", "x");
	assert.match(err.stderr, /cannot read record "x"/);
	assert.equal(err.status, 3);
	assert.ok(!/\n {4}at /.test(err.stderr), "raw stack trace leaked");

	// unreadable file in the store dir: list warns and skips, exit 0
	const locked = path.join(dir, "locked.json");
	fs.writeFileSync(locked, '{"requestId":"locked"}');
	if (process.getuid() !== 0) fs.chmodSync(locked, 0o000);
	let code = 0,
		out = "",
		stderr = "";
	try {
		out = run(dir, "list");
	} catch (e) {
		code = e.status;
		out = e.stdout;
		stderr = e.stderr;
	}
	assert.equal(code, 0, `list exit ${code}: ${stderr}`);
	assert.match(out, /^r1\t/);
	// as root the chmod is skipped and the file is readable, so `list` prints
	// it — only assert the hiding when the chmod was actually effective
	if (process.getuid() !== 0) assert.doesNotMatch(out, /locked/);
	// list exit stays in the vocabulary even if chmod was ineffective (root)
	assert.ok([0, 2, 3, 4].includes(code));
});

test("R1.F3 regression: corrupt store file does not wedge discovery or crash the CLI", () => {
	const dir = makeDir();
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"i",
	);
	fs.writeFileSync(path.join(dir, "bad.json"), "garbage{");

	// list skips the damaged file with a warning; valid records survive
	let out,
		exit = 0;
	try {
		out = run(dir, "list");
	} catch (err) {
		exit = err.status;
		out = err.stdout;
	}
	assert.equal(exit, 0);
	assert.match(out, /^r1\t/);

	// show of the specifically addressed corrupt record: clean rejection, exit 3
	const err = runExpectFailure(dir, "show", "--id", "bad");
	assert.match(err.stderr, /corrupt \(unparseable store file\)/);
	assert.equal(err.status, 3);

	// valid records remain fully usable
	assert.equal(JSON.parse(run(dir, "show", "--id", "r1")).requestId, "r1");
});

// claim: pr-151-review-r1-EXT-2/PR151:R1.F3/r1_f3_atomic_replacement
// claim text: real CLI and shared-list processes see only complete live records during atomic replacement
// scenario: Scenario: R1.F3: real-process list during atomic replacement returns only complete live records
//   Given a real writer process paused after its temporary write and before atomic rename
//   When separate real CLI-list and shared-list processes enumerate before the writer is released
//   Then both enumeration results stay within the expected success and exit vocabulary
//   And only complete old-or-new live records are returned
//   And temporary entries are neither returned nor warned about
//   And the released writer leaves a complete final record
test("R1.F3: real-process list during atomic replacement returns only complete live records", async () => {
	const dir = makeDir();
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"i",
	);
	const before = JSON.parse(run(dir, "show", "--id", "r1"));

	await withRenameGate(
		dir,
		"r1",
		["dispatch", "--id", "r1"],
		async (release) => {
			const temporary = fs
				.readdirSync(dir)
				.find((name) => name.startsWith("r1.json.tmp."));
			assert.ok(temporary, "writer did not stage a temporary record");
			const [cli, shared] = await Promise.all([
				runListProcess(dir),
				runListProcess(dir, { shared: true }),
			]);
			assertWithinVocabulary(cli.code, "CLI list during atomic replacement");
			assertWithinVocabulary(
				shared.code,
				"shared list during atomic replacement",
			);
			assert.equal(cli.code, 0, cli.stderr);
			assert.equal(shared.code, 0, shared.stderr);
			assert.equal(cli.stdout, "r1\tpending\tno-outcome\n");
			assert.equal(cli.stderr, "");
			assert.equal(shared.stderr, "");
			// The temp file exists, but only the complete old live record is visible.
			assert.deepEqual(JSON.parse(shared.stdout), {
				records: [before],
				warnings: [],
			});

			await release();
			const final = JSON.parse(run(dir, "show", "--id", "r1"));
			assert.equal(final.requestId, "r1");
			assert.equal(final.state, "dispatched");
			assert.equal(final.instruction, "i");
			assert.equal(final.registeredAt, before.registeredAt);
			assert.equal(typeof final.dispatchedAt, "string");
			assert.deepEqual(final.reply, null);
			const after = await runListProcess(dir, { shared: true });
			assert.equal(after.code, 0, after.stderr);
			assert.deepEqual(JSON.parse(after.stdout), {
				records: [final],
				warnings: [],
			});
		},
	);
});

// claim: pr-151-review-r1-EXT-3/PR151:R1.F3/r1_f3_archiving
// claim text: real CLI and shared-list processes ignore temporary and archived entries during re-registration
// scenario: Scenario: R1.F3: real-process list during archiving ignores temporary and archived entries
//   Given a real re-registration process has archived the old record and is paused before renaming its temporary replacement
//   When separate real CLI-list and shared-list processes enumerate before the writer is released
//   Then both enumeration results stay within the expected success and exit vocabulary
//   And neither temporary nor archived entries are returned as live records or warned about
//   And the released writer leaves one complete new live record
test("R1.F3: real-process list during archiving ignores temporary and archived entries", async () => {
	const dir = makeDir();
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"old",
	);
	run(dir, "cancel", "--id", "r1");
	const before = JSON.parse(run(dir, "show", "--id", "r1"));

	await withRenameGate(
		dir,
		"r1",
		[
			"register",
			"--id",
			"r1",
			"--requester",
			"q2",
			"--worker",
			"w2",
			"--instruction",
			"new",
		],
		async (release) => {
			const names = fs.readdirSync(dir);
			const archive = names.find((name) =>
				/^r1\.cancelled\..+\.json$/.test(name),
			);
			const temporary = names.find((name) => name.startsWith("r1.json.tmp."));
			assert.ok(
				archive,
				"re-registration did not archive the cancelled record",
			);
			assert.ok(temporary, "writer did not stage a temporary replacement");
			assert.deepEqual(
				JSON.parse(fs.readFileSync(path.join(dir, archive), "utf8")),
				before,
			);

			const [cli, shared] = await Promise.all([
				runListProcess(dir),
				runListProcess(dir, { shared: true }),
			]);
			assertWithinVocabulary(cli.code, "CLI list during archiving");
			assertWithinVocabulary(shared.code, "shared list during archiving");
			assert.equal(cli.code, 0, cli.stderr);
			assert.equal(shared.code, 0, shared.stderr);
			assert.equal(cli.stdout, "");
			assert.equal(cli.stderr, "");
			assert.equal(shared.stderr, "");
			// Both the staged temp file and the cancelled archive stay invisible.
			assert.deepEqual(JSON.parse(shared.stdout), {
				records: [],
				warnings: [],
			});

			await release();
			const final = JSON.parse(run(dir, "show", "--id", "r1"));
			assert.equal(final.requestId, "r1");
			assert.equal(final.requester, "q2");
			assert.equal(final.worker, "w2");
			assert.equal(final.instruction, "new");
			assert.equal(final.state, "pending");
			assert.deepEqual(final.reply, null);
			assert.equal(final.delivered, false);
			assert.ok(Array.isArray(final.deliveryAttempts));
			const [afterCli, afterShared] = await Promise.all([
				runListProcess(dir),
				runListProcess(dir, { shared: true }),
			]);
			assert.equal(afterCli.code, 0, afterCli.stderr);
			assert.equal(afterShared.code, 0, afterShared.stderr);
			assert.equal(afterCli.stdout, "r1\tpending\tno-outcome\n");
			assert.equal(afterCli.stderr, "");
			assert.equal(afterShared.stderr, "");
			assert.deepEqual(JSON.parse(afterShared.stdout), {
				records: [final],
				warnings: [],
			});
			assert.ok(
				fs.readdirSync(dir).includes(archive),
				"archive should remain inspectable",
			);
		},
	);
});

test("store persists across CLI invocations (same store, fresh process)", () => {
	const dir = makeDir();
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"i",
	);
	// fresh process reads the same on-disk store
	const record = JSON.parse(run(dir, "show", "--id", "r1"));
	assert.equal(record.requestId, "r1");
});

test("list is empty before any registration and filters by pending", () => {
	const dir = makeDir();
	assert.equal(run(dir, "list"), "");
	assert.equal(run(dir, "list", "--pending"), "");
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"i",
	);
	assert.equal(run(dir, "list").split("\n").filter(Boolean).length, 1);
});

/**
 * claim: issue-150-SC-1/1/pending-only-shared-list
 * claim text: pendingOnly returns only live pending records
 * scenario: Scenario: Pending-only shared list returns only pending live records
 *   Given a store containing pending and settled records
 *   When the shared list operation is called with pendingOnly true
 *   Then only pending live records are returned
 */
test("Pending-only shared list returns only pending live records", async () => {
	const dir = makeDir();
	writeRecord(dir, "z.json", { requestId: "z", state: "pending", reply: null });
	writeRecord(dir, "a.json", {
		requestId: "a",
		state: "done",
		reply: { status: "DONE" },
	});
	writeRecord(dir, "c.json", {
		requestId: "c",
		state: "cancelled",
		reply: null,
	});

	const result = await sharedList(dir, { pendingOnly: true });
	assert.deepEqual(
		result.records.map((record) => record.requestId),
		["z"],
	);
	assert.deepEqual(result.warnings, []);
});

/**
 * claim: issue-150-SC-2/2/sorted-records-and-warnings
 * claim text: shared enumeration returns sorted live records and structured warnings
 * scenario: Scenario: Shared list returns sorted live records and warnings
 *   Given a store containing live records in non-sorted order and a damaged file
 *   When the shared list operation enumerates without a pending filter
 *   Then sorted live records are returned
 *   And the damaged file is reported as a warning
 */
/**
 * claim: issue-150-EXT-2b/2b/damaged-store-file
 * claim text: a damaged store file is skipped and its warning retained
 * scenario: Scenario: Damaged store file is skipped with a retained warning
 *   Given a store containing a damaged file and valid records
 *   When the shared list operation enumerates
 *   Then the valid records are returned and the damaged file warning is retained
 */
test("Shared list returns sorted live records and warnings", async () => {
	const dir = makeDir();
	writeRecord(dir, "z.json", { requestId: "z", state: "pending", reply: null });
	writeRecord(dir, "a.json", {
		requestId: "a",
		state: "done",
		reply: { status: "DONE" },
	});
	fs.writeFileSync(path.join(dir, "bad.json"), "garbage{");

	const result = await sharedList(dir);
	assert.deepEqual(
		result.records.map((record) => record.requestId),
		["a", "z"],
	);
	assert.deepEqual(result.warnings, [
		{ code: "unparseable-store-file", files: ["bad.json"] },
	]);
});

// claim: pr-151-review-r1-EXT-1/PR151:R1.F2/r1_f2_shared_list_skips_fifo
// claim text: shared enumeration returns a valid record and skips a FIFO with the existing damaged-file warning
// scenario: Scenario: R1.F2: shared list skips a FIFO record entry with a warning
//   Given a store containing a valid record and a FIFO named bad.json with no writer
//   When the shared list operation enumerates the store
//   Then the valid record is returned within the test bound
//   And the FIFO is skipped and retained in the damaged-file warning
test("R1.F2: shared list skips a FIFO record entry with a warning", async () => {
	const dir = makeDir();
	writeRecord(dir, "good.json", {
		requestId: "good",
		state: "pending",
		reply: null,
	});
	execFileSync("mkfifo", [path.join(dir, "bad.json")]);
	const moduleUrl = new URL("../lib/list.mjs", import.meta.url).href;
	const output = execFileSync(
		process.execPath,
		[
			"--input-type=module",
			"-e",
			`
        import { list } from ${JSON.stringify(moduleUrl)};
        const result = await list(${JSON.stringify(dir)});
        process.stdout.write(JSON.stringify(result));
      `,
		],
		{ encoding: "utf8", timeout: 2000 },
	);
	const result = JSON.parse(output);
	assert.deepEqual(
		result.records.map((record) => record.requestId),
		["good"],
	);
	assert.deepEqual(result.warnings, [
		{ code: "unparseable-store-file", files: ["bad.json"] },
	]);
});

/**
 * claim: issue-150-SC-3/3/cli-output-and-warning-routing
 * claim text: the CLI preserves tab-separated output and warning routing
 * scenario: Scenario: CLI preserves list output and warning routing
 *   Given a store containing valid records and a damaged file
 *   When mailbox list runs
 *   Then the existing tab-separated stdout is preserved
 *   And the existing warning line is written to stderr
 *   And the exit status is successful
 */
test("CLI preserves list output and warning routing", async () => {
	const dir = makeDir();
	writeRecord(dir, "z.json", {
		requestId: "z",
		state: "done",
		reply: { status: "DONE" },
	});
	writeRecord(dir, "a.json", { requestId: "a", state: "pending", reply: null });
	fs.writeFileSync(path.join(dir, "bad.json"), "garbage{");

	const { stdout, stderr } = await execFileP(process.execPath, [CLI, "list"], {
		env: { ...process.env, MAILBOX_DIR: dir },
		encoding: "utf8",
	});
	assert.equal(stdout, "a\tpending\tno-outcome\nz\tdone\thas-outcome\n");
	assert.equal(
		stderr,
		"mailbox: warning: skipping unparseable store file(s): bad.json\n",
	);
});

// claim: pr-151-review-r1-SC-1/PR151:R1.F1/r1_f1_cli_list_delegates_to_shared_operation
// claim text: the CLI list adapter renders the structured sentinel record using the resolved directory and pending filter
// scenario: Scenario: R1.F1: CLI list delegates to the shared operation with resolved configuration
//   Given a caller-supplied shared operation returns a structured sentinel record
//   When the CLI list adapter runs with pendingOnly true
//   Then the shared operation receives the resolved store directory and pendingOnly true
//   And the adapter renders the sentinel record through the existing output adapter
test("R1.F1: CLI list delegates to the shared operation with resolved configuration", async (t) => {
	const resolvedDir = path.join(makeDir(), "resolved-store");
	const sentinel = { requestId: "sentinel-cli", state: "pending", reply: null };
	const calls = [];
	const stdout = [];
	const stderr = [];
	t.mock.method(console, "log", (...args) => stdout.push(args.join(" ")));
	t.mock.method(console, "error", (...args) => stderr.push(args.join(" ")));

	await main(["list", "--pending"], {
		storeDir: () => resolvedDir,
		list: async (dir, options) => {
			calls.push({ dir, options });
			return {
				records: [sentinel],
				warnings: [
					{ code: "unparseable-store-file", files: ["sentinel-cli-bad.json"] },
				],
			};
		},
	});

	assert.deepEqual(calls, [
		{ dir: resolvedDir, options: { pendingOnly: true } },
	]);
	assert.deepEqual(stdout, ["sentinel-cli\tpending\tno-outcome"]);
	assert.deepEqual(stderr, [
		"mailbox: warning: skipping unparseable store file(s): sentinel-cli-bad.json",
	]);
});

/**
 * claim: issue-150-EXT-1/1a/unknown-option-before-store-access
 * claim text: an unknown list option is usage exit 2 before store access
 * scenario: Scenario: Unknown list option is rejected before store access
 *   Given a storeDir that does not exist
 *   When mailbox list receives an unknown option
 *   Then usage exit 2 is returned
 *   And the store directory is not created or accessed
 */
test("Unknown list option is rejected before store access", () => {
	const root = makeDir();
	const dir = path.join(root, "missing");
	const marker = path.join(root, "unknown-option-access");
	let err;
	try {
		execFileSync(
			process.execPath,
			[
				"--import",
				new URL("./access-trap.mjs", import.meta.url).pathname,
				CLI,
				"list",
				"--bogus",
				"value",
			],
			{
				env: {
					...process.env,
					MAILBOX_DIR: dir,
					MAILBOX_TEST_STORE_DIR: dir,
					MAILBOX_TEST_ACCESS_MARKER: marker,
				},
				encoding: "utf8",
			},
		);
	} catch (error) {
		err = error;
	}
	assert.ok(err, "expected unknown option to fail");
	assert.equal(err.status, 2);
	assert.match(err.stderr, /unknown option --bogus for command "list"/);
	assert.equal(fs.existsSync(dir), false);
	assert.equal(
		fs.existsSync(marker),
		false,
		`store access marker exists: ${marker}`,
	);
});

/**
 * claim: issue-150-EXT-2a/2a/missing-store-directory
 * claim text: a missing store directory returns an empty successful result
 * scenario: Scenario: Missing store directory returns empty success
 *   Given a storeDir that does not exist
 *   When the shared list operation is called
 *   Then an empty successful result is returned
 */
test("Missing store directory returns an empty shared result", async () => {
	const dir = path.join(makeDir(), "missing");
	assert.deepEqual(await sharedList(dir), { records: [], warnings: [] });
	assert.equal(fs.existsSync(dir), false);
});

/**
 * claim: issue-150-EXT-2c/2c/other-enumeration-failure
 * claim text: another enumeration failure returns a rejected-class error
 * scenario: Scenario: Other enumeration failures are rejected class
 *   Given a storeDir that exists but cannot be enumerated
 *   When the shared list operation is called
 *   Then a rejected-class error is returned
 */
test("Other enumeration failures are rejected class", async () => {
	const file = path.join(makeDir(), "not-a-directory");
	fs.writeFileSync(file, "not a directory");
	await assert.rejects(sharedList(file), (err) => {
		assert.equal(err.exit, 3);
		assert.match(err.message, /cannot read store directory/);
		return true;
	});
});

/**
 * claim: issue-144-SC-2/2/test_issue_144_watch_returns_an_already_persisted_outcome_immediately
 * claim text: checks whether the outcome is already persisted; the outcome is returned
 * scenario: Scenario: Already persisted outcome returns without blocking
 *   Given a request whose outcome is already persisted
 *   When a wait starts for that request
 *   Then the outcome is returned immediately without blocking
 */
/**
 * claim: issue-144-EXT-2/E2/test_issue_144_watch_returns_an_already_persisted_outcome_immediately
 * claim text: outcome predates wait and returns immediately
 * scenario: Scenario: Already persisted outcome returns without blocking
 *   Given a request whose outcome is already persisted
 *   When a wait starts for that request
 *   Then the outcome is returned immediately without blocking
 */
test("issue-144 watch returns an already-persisted outcome immediately", () => {
	const dir = makeDir();
	setupWatch(dir);
	run(
		dir,
		"reply",
		"--id",
		"r1",
		"--worker",
		"w1",
		"--status",
		"DONE",
		"--report",
		"done",
	);
	const before = JSON.parse(run(dir, "show", "--id", "r1"));

	const record = JSON.parse(
		run(dir, "watch", "--id", "r1", "--timeout", "1000"),
	);
	assert.equal(record.reply.status, "DONE");
	assert.equal(record.delivered, false);
	assert.deepEqual(JSON.parse(run(dir, "show", "--id", "r1")), before);
});

/**
 * claim: issue-144-EXT-1/E1/test_issue_144_watch_on_an_unknown_id_returns_not_found_exit_4
 * claim text: unknown requestId surfaces not-found/exit 4
 * scenario: Scenario: Unknown request surfaces not-found
 *   Given no request exists with the requested id
 *   When a wait starts for that id
 *   Then the caller receives not-found with exit 4
 */
test("issue-144 watch on an unknown id returns not-found exit 4", () => {
	const dir = makeDir();
	const err = runExpectFailure(
		dir,
		"watch",
		"--id",
		"ghost",
		"--timeout",
		"100",
	);
	assert.equal(err.status, 4);
	assert.match(err.stderr, /no request "ghost"/);
	assert.equal(err.stdout, "");
});

/**
 * claim: issue-144-SC-3/3/test_issue_144_watch_deadline_returns_exit_5_without_consume
 * claim text: blocks until the reply is persisted, at approximately zero recurring CPU cost
 * scenario: Scenario: Deadline returns timeout without consume
 *   Given a wait is blocked and no outcome is persisted
 *   When the deadline passes before a reply persists
 *   Then the caller receives timeout with exit 5 and status "timeout"
 *   And the request remains pending without being consumed
 */
/**
 * claim: issue-144-EXT-3/E3/test_issue_144_watch_deadline_returns_exit_5_without_consume
 * claim text: deadline returns timeout exit 5 without consume
 * scenario: Scenario: Deadline returns timeout without consume
 *   Given a wait is blocked and no outcome is persisted
 *   When the deadline passes before a reply persists
 *   Then the caller receives timeout with exit 5 and status "timeout"
 *   And the request remains pending without being consumed
 */
test("issue-144 watch deadline returns exit 5 without consume", () => {
	const dir = makeDir();
	setupWatch(dir);
	const before = JSON.parse(run(dir, "show", "--id", "r1"));

	const err = runExpectFailure(dir, "watch", "--id", "r1", "--timeout", "150");
	assert.equal(err.status, 5);
	assert.match(err.stderr, /timed out/);
	assert.equal(err.stdout, "");
	assert.deepEqual(JSON.parse(run(dir, "show", "--id", "r1")), before);
});

/**
 * claim: issue-144-SC-3/3/test_issue_144_watch_returns_a_reply_persisted_during_blocking
 * claim text: blocks until the reply is persisted, at approximately zero recurring CPU cost
 * scenario: Scenario: Reply during a blocked wait is returned
 *   Given a dispatched request with no outcome persisted
 *   When the wait is blocked and a reply persists before the deadline
 *   Then the wait returns that outcome
 */
/**
 * claim: issue-144-SC-4/4/test_issue_144_watch_returns_a_reply_persisted_during_blocking
 * claim text: reply persists; system consumes it and returns the outcome
 * scenario: Scenario: Reply during a blocked wait is consumed exactly once
 *   Given a dispatched request with no outcome persisted
 *   When a reply persists during the blocked wait and the wait consumes it
 *   Then exactly one delivered attempt is recorded for that blocked-wait path
 *   And repeated consumption does not create another delivered attempt
 */
test("issue-144 watch returns a reply persisted during blocking", async () => {
	const dir = makeDir();
	setupWatch(dir);
	const watch = startWatch(dir, "r1", 5000);
	try {
		await sleep(200);
		assertWatchRunning(watch, "reply arrival");
		run(
			dir,
			"reply",
			"--id",
			"r1",
			"--worker",
			"w1",
			"--status",
			"DONE",
			"--report",
			"arrived",
		);

		const result = await closedWithin(watch, 1500);
		assert.equal(result.code, 0, result.stderr);
		const record = JSON.parse(result.stdout);
		assert.equal(record.reply.status, "DONE");
		assert.equal(record.delivered, false);
		assert.deepEqual(
			JSON.parse(run(dir, "show", "--id", "r1")).deliveryAttempts,
			[],
		);

		assert.match(
			run(dir, "consume", "--id", "r1", "--requester", "q1"),
			/delivered reply/,
		);
		assert.match(
			run(dir, "consume", "--id", "r1", "--requester", "q1"),
			/already delivered/,
		);
		const after = JSON.parse(run(dir, "show", "--id", "r1"));
		assert.equal(
			after.deliveryAttempts.filter((attempt) => attempt.result === "delivered")
				.length,
			1,
		);
	} finally {
		await stopWatch(watch);
	}
});

/**
 * claim: issue-144-SC-3/3/test_issue_144_watch_empty_fallback_and_unrelated_files_stay_blocked_until_reply
 * claim text: an empty reload leaves the watch blocked and no outcome is consumed
 * scenario: Scenario: Empty reload does not end a blocked wait
 *   Given a wait is blocked and no outcome is persisted
 *   When a reload finds no reply
 *   Then the wait remains blocked
 *   And no outcome is consumed
 */
test("issue-144 watch empty fallback and unrelated files stay blocked until reply", async () => {
	const dir = makeDir();
	setupWatch(dir);
	const watch = startWatch(dir, "r1", 7000);
	try {
		await sleep(200);
		fs.writeFileSync(
			path.join(dir, "other.json"),
			JSON.stringify({ requestId: "other", reply: { status: "DONE" } }),
		);
		fs.writeFileSync(path.join(dir, "r1.json.lock"), "held");
		fs.writeFileSync(path.join(dir, "r1.json.tmp.test"), "temporary");

		// Cross the two-second fallback with no reply persisted.
		await sleep(2500);
		assertWatchRunning(watch, "empty fallback");
		const pending = JSON.parse(run(dir, "show", "--id", "r1"));
		assert.equal(pending.reply, null);
		assert.equal(pending.delivered, false);
		assert.deepEqual(pending.deliveryAttempts, []);

		fs.rmSync(path.join(dir, "r1.json.lock"), { force: true });
		fs.rmSync(path.join(dir, "r1.json.tmp.test"), { force: true });
		run(dir, "reply", "--id", "r1", "--worker", "w1", "--status", "DONE");
		const result = await closedWithin(watch, 1500);
		assert.equal(result.code, 0, result.stderr);
		assert.equal(JSON.parse(result.stdout).reply.status, "DONE");
	} finally {
		await stopWatch(watch);
	}
});

/**
 * claim: issue-144-SC-3/3/test_issue_144_watch_recovers_a_missed_filesystem_event_through_reload
 * claim text: a missed filesystem event is recovered by the reload fallback
 * scenario: Scenario: Missed filesystem event is recovered in under 3000 ms
 *   Given a wait is blocked and the reply's filesystem event is not delivered
 *   When the reply persists
 *   Then the outcome is returned in under 3000 ms without another filesystem event
 */
test("issue-144 watch recovers a missed filesystem event through reload", async () => {
	const dir = makeDir();
	setupWatch(dir);
	const watch = startWatch(dir, "r1", 5000, {
		MAILBOX_WATCH_TEST_NO_FS_EVENTS: "1",
	});
	try {
		await sleep(200);
		assertWatchRunning(watch, "missed event");
		const started = Date.now();
		run(dir, "reply", "--id", "r1", "--worker", "w1", "--status", "DONE");
		const result = await closedWithin(watch, 3000);
		const elapsed = Date.now() - started;
		assert.equal(result.code, 0, result.stderr);
		assert.equal(JSON.parse(result.stdout).reply.status, "DONE");
		assert.ok(elapsed >= 1000, `expected fallback recovery, got ${elapsed}ms`);
		assert.ok(elapsed < 3000, `fallback recovery took ${elapsed}ms`);
		assert.equal(JSON.parse(run(dir, "show", "--id", "r1")).delivered, false);
	} finally {
		await stopWatch(watch);
	}
});

/**
 * claim: issue-144-EXT-5/E5/test_issue_144_watch_detects_a_normal_filesystem_event_reply_within_250_ms
 * claim text: a reply persisted during a blocked wait is detected through its normal filesystem event within 250 ms measured from the reply-persistence commit itself (the persistence-based measurement keeps the bound falsifiable)
 * scenario: Scenario: Normal filesystem-event reply detection stays within 250 ms of persistence (issue-144-EXT-5/E5)
 *   Given a watch is blocked on a pending request
 *   When a reply is committed through the real persistence seam and its normal filesystem event is delivered
 *   Then the outcome is resolved within 250 ms of the persistence commit
 *   And no consume has happened
 */
test("issue-144 watch detects a normal filesystem-event reply within 250 ms", async () => {
	// Detection-delay seam (falsifier hook): the injected watcher defers every
	// filesystem event by this many milliseconds. 0 = truthful timing; a value
	// just past 250 makes the bound observable (R6.F2 delayed-detection).
	const delayMs = Number(process.env.MAILBOX_WATCH_TEST_EVENT_DELAY_MS ?? "0");
	const dir = makeDir();
	setupWatch(dir);
	let watcherReady = false;
	const settled = watchRecord(dir, "r1", 5000, {
		watchImpl: (d, opts, onEvent) => {
			watcherReady = true;
			return fs.watch(d, opts, (...args) => {
				setTimeout(() => onEvent(...args), delayMs);
			});
		},
	});
	// Established means the real watcher is registered; only then is persistence
	// meaningful (an event before registration would be a missed-event fallback,
	// not the normal-event path under test).
	while (!watcherReady) await new Promise((r) => setImmediate(r));

	// Persist the reply through the real persistence seam — the same save() the
	// reply command commits through, atomic rename included. The clock is read
	// synchronously immediately after the commit, before yielding to the event
	// loop, so detection cannot precede the stamp.
	const record = await load(dir, "r1");
	record.reply = {
		status: "DONE",
		report: "in-time",
		worker: "w1",
		submittedAt: new Date().toISOString(),
	};
	await save(dir, record);
	const persistedAt = Date.now();

	const result = await settled;
	const detectedAt = Date.now();
	assert.equal(result.reply.status, "DONE");
	assert.deepEqual(result.deliveryAttempts, []); // watch never consumes
	assert.ok(
		detectedAt - persistedAt <= 250,
		`normal filesystem-event reply detected ${detectedAt - persistedAt}ms after persistence (bound 250ms)`,
	);
	assert.equal(JSON.parse(run(dir, "show", "--id", "r1")).delivered, false);
});

/**
 * claim: pr-145-review-r1-SC-1/PR145:R1.F3/test_mailbox_watch_accepts_maximum_timeout
 * claim text: a timeout of 2147483647 ms is accepted without Node timer overflow
 * scenario: Scenario: Supported timeout boundary is explicit
 *   Given a pending request and an injectable clock/timer seam
 *   When the requested timeout is 2147483647
 *   Then the observed result is accepted without Node timer overflow
 *   And no real multi-day wait is required
 */
test("issue-144 watch accepts the maximum injectable timeout boundary", async () => {
	const dir = makeDir();
	setupWatch(dir);
	let observedTimeout;
	const fakeWatcher = { on() {}, close() {} };

	await assert.rejects(
		watchRecord(dir, "r1", 2147483647, {
			watchImpl: () => fakeWatcher,
			setIntervalImpl: () => null,
			setTimeoutImpl: (callback, timeoutMs) => {
				observedTimeout = timeoutMs;
				queueMicrotask(callback);
				return null;
			},
		}),
		(err) => err.code === 5 && /timed out/.test(err.message),
	);
	assert.equal(observedTimeout, 2147483647);
});

/**
 * claim: pr-145-review-r1-SC-1/PR145:R1.F3/test_mailbox_watch_rejects_above_maximum_timeout
 * claim text: a timeout of 2147483648 ms is rejected as usage exit 2 before a watcher starts
 * scenario: Scenario: Supported timeout boundary is explicit
 *   Given a pending request and an injectable clock/timer seam
 *   When the requested timeout is 2147483648
 *   Then the observed result is usage rejection before a watcher starts
 *   And no real multi-day wait is required
 */
test("issue-144 watch rejects a timeout above the maximum before watcher start", () => {
	const dir = makeDir();
	setupWatch(dir);
	const before = JSON.parse(run(dir, "show", "--id", "r1"));
	const err = runExpectFailure(
		dir,
		"watch",
		"--id",
		"r1",
		"--timeout",
		"2147483648",
	);

	assert.equal(err.status, 2);
	assert.match(err.stderr, /2147483647/);
	assert.equal(err.stdout, "");
	assert.doesNotMatch(err.stderr, /TimeoutOverflowWarning|timed out/);
	assert.deepEqual(JSON.parse(run(dir, "show", "--id", "r1")), before);
});

// --- R6.F3: reply/deadline collision arbitration (deterministic seams) ---
// The deadline's arbitration pass is the observation quantum: a reply visible
// to that read wins over the overdue deadline, whatever the elapsed time
// since the nominal deadline. The injectable timer/watcher seams make the
// collision deterministic — the deadline fires only when the test invokes it.

async function collisionWatch(dir, { realWatch = false } = {}) {
	let deadlineCb = null;
	let resolveArmed;
	const armed = new Promise((resolve) => {
		resolveArmed = resolve;
	});
	const p = watchRecord(dir, "r1", 5000, {
		// A fake watcher keeps the deadline arbitration the only observer; the
		// real watch leaves the fs-event path live so both can observe together.
		watchImpl: realWatch ? fs.watch : () => ({ on() {}, close() {} }),
		setIntervalImpl: () => null,
		setTimeoutImpl: (callback) => {
			deadlineCb = callback; // captured, never scheduled: the test fires it
			resolveArmed();
			return null;
		},
	});
	await armed;
	return { p, fireDeadline: () => deadlineCb() };
}

/**
 * claim: pr-145-review-r6-SC-1/PR145:R6.F3/test_r6_f3_a_reply_observed_together_with_the_due_deadline_wins_over_timeout
 * claim text: when a persisted reply and the due deadline are both observable in the same wait-arbitration quantum, the reply wins — the wait returns the reply rather than timeout, and nothing is consumed
 * scenario: Scenario: Reply observed together with the due deadline wins
 *   Given a blocked watch whose deadline is due
 *   When a reply is persisted and the deadline arbitration runs in the same quantum
 *   Then the wait returns the reply rather than timeout
 *   And no consume has happened
 */
test("R6.F3: a reply observed together with the due deadline wins over timeout", async () => {
	const dir = makeDir();
	setupWatch(dir);
	const { p, fireDeadline } = await collisionWatch(dir, { realWatch: true });

	run(
		dir,
		"reply",
		"--id",
		"r1",
		"--worker",
		"w1",
		"--status",
		"DONE",
		"--report",
		"in-time",
	);
	fireDeadline(); // the deadline is due in the same quantum as the reply event

	const record = await p;
	assert.equal(record.reply.status, "DONE");
	assert.deepEqual(record.deliveryAttempts, []); // watch never consumes
});

/**
 * claim: pr-145-review-r6-SC-2/PR145:R6.F3/test_r6_f3_a_reply_observable_at_the_overdue_deadline_arbitration_wins_regardless_of_elapsed_time
 * claim text: when the reply is persisted after the nominal deadline elapsed but is observable in the deadline arbitration's read, the reply wins; elapsed time since the nominal deadline is immaterial
 * scenario: Scenario: Reply observable at the overdue deadline's arbitration wins regardless of elapsed time
 *   Given a blocked watch whose deadline elapsed long before the arbitration
 *   When a reply is persisted before the overdue arbitration reads the store
 *   Then the wait returns the reply rather than timeout
 */
test("R6.F3: a reply observable at the overdue deadline's arbitration wins regardless of elapsed time", async () => {
	const dir = makeDir();
	setupWatch(dir);
	const { p, fireDeadline } = await collisionWatch(dir);

	// The injected clock never auto-fires: by construction the nominal deadline
	// elapsed long before this arbitration runs. The reply lands first; the
	// observation rule, not elapsed time, decides the outcome.
	run(
		dir,
		"reply",
		"--id",
		"r1",
		"--worker",
		"w1",
		"--status",
		"DONE",
		"--report",
		"late",
	);
	fireDeadline();

	const record = await p;
	assert.equal(record.reply.status, "DONE");
	assert.deepEqual(record.deliveryAttempts, []);
});

/**
 * claim: pr-145-review-r6-SC-3/PR145:R6.F3/test_r6_f3_an_arbitration_observing_only_the_deadline_returns_timeout_exit_5
 * claim text: when the deadline arbitration observes no persisted reply, the wait returns timeout exit 5 and consumes nothing
 * scenario: Scenario: Arbitration observing only the deadline returns timeout
 *   Given a blocked watch with no reply persisted
 *   When the deadline arbitration runs
 *   Then the wait returns timeout exit 5 without consuming
 */
test("R6.F3: an arbitration observing only the deadline returns timeout exit 5", async () => {
	const dir = makeDir();
	setupWatch(dir);
	const before = JSON.parse(run(dir, "show", "--id", "r1"));
	const { p, fireDeadline } = await collisionWatch(dir);

	fireDeadline(); // only the deadline is observable: no reply was persisted

	await assert.rejects(
		p,
		(err) => err.code === 5 && /timed out/.test(err.message),
	);
	assert.deepEqual(JSON.parse(run(dir, "show", "--id", "r1")), before);
});

/**
 * claim: pr-145-review-r6-SC-4/PR145:R6.F3/test_r6_f3_after_a_returned_timeout_the_later_reply_remains_for_a_subsequent_wait
 * claim text: once timeout has been returned that result is final — a later reply stays persisted and pending, and a subsequent wait returns it for exactly-once consumption
 * scenario: Scenario: A returned timeout is final; the later reply remains for a subsequent wait
 *   Given a wait that already returned timeout
 *   When a reply is persisted afterwards
 *   Then the record stays pending and unconsumed
 *   And a subsequent wait returns the reply, delivered exactly once on consume
 */
test("R6.F3: after a returned timeout the later reply remains for a subsequent wait", () => {
	const dir = makeDir();
	setupWatch(dir);

	const err = runExpectFailure(dir, "watch", "--id", "r1", "--timeout", "150");
	assert.equal(err.status, 5);
	const afterTimeout = JSON.parse(run(dir, "show", "--id", "r1"));
	assert.equal(afterTimeout.reply, null); // pending, unconsumed

	run(
		dir,
		"reply",
		"--id",
		"r1",
		"--worker",
		"w1",
		"--status",
		"DONE",
		"--report",
		"late",
	);
	const record = JSON.parse(
		run(dir, "watch", "--id", "r1", "--timeout", "5000"),
	);
	assert.equal(record.reply.status, "DONE");
	assert.match(
		run(dir, "consume", "--id", "r1", "--requester", "q1"),
		/delivered reply/,
	);
	const delivered = JSON.parse(
		run(dir, "show", "--id", "r1"),
	).deliveryAttempts.filter((attempt) => attempt.result === "delivered").length;
	assert.equal(delivered, 1);
});

// --- R6.F1: preflight access-error classification ---

/**
 * claim: pr-145-review-r6-SC-5/PR145:R6.F1/test_r6_f1_a_preflight_access_failure_is_rejected_class_exit_3_never_not_found
 * claim text: a preflight access failure on an existing record is a rejected-class store failure (clean exit 3), never misreported as not-found exit 4; the record stays fully operable once access is restored
 * scenario: Scenario: Inaccessible record is not not-found
 *   Given a store directory that denies search to the caller
 *   And a record that exists inside it
 *   When two real concurrent CLI processes resolve the request
 *   Then both commands exit 3 with a clean one-line message
 *   And neither failure is ever reported as "no request"
 */
test("R6.F1: a preflight access failure is rejected-class exit 3, never not-found", async () => {
	if (process.getuid() === 0) return; // chmod 000 cannot block root
	const dir = makeDir();
	run(
		dir,
		"register",
		"--id",
		"r1",
		"--requester",
		"q1",
		"--worker",
		"w1",
		"--instruction",
		"i",
	);
	fs.chmodSync(dir, 0o000);
	// R7.F2: two real concurrent CLI processes must both see the rejected
	// vocabulary — no interleaved contender may observe not-found or a raw
	// stack trace from the shared unsearchable directory.
	const [a, b] = await runConcurrent(
		dir,
		["dispatch", "--id", "r1"],
		["dispatch", "--id", "r1"],
	);
	fs.chmodSync(dir, 0o700);
	for (const [i, r] of [a, b].entries()) {
		assert.equal(r.code, 3, `contender ${i}: expected rejected-class exit 3`);
		assert.doesNotMatch(r.stderr, /no request "r1"/);
		assert.match(r.stderr, /^mailbox: /);
		assert.ok(
			!/\n {4}at /.test(r.stderr),
			`contender ${i}: raw stack trace leaked`,
		);
	}
	// the record existed all along: access restored, everything works
	assert.match(run(dir, "dispatch", "--id", "r1"), /dispatched r1/);
});

/**
 * claim: pr-145-review-r1-SC-2/PR145:R1.F5/test_issue_144_watch_translates_watcher_creation_failure_to_rejected_class_exit_3
 * claim text: watcher creation failure is rejected-class exit 3 with clean stderr and no raw stack trace
 * scenario: Scenario: Watcher failure uses the documented rejected-class vocabulary
 *   Given a pending watch whose filesystem watcher fails after startup
 *   When watcher creation or its error event reports the failure
 *   Then the CLI exits 3 with clean stderr and no raw stack trace
 *   And existing timeout, not-found, and consume behavior is unchanged
 */
test("issue-144 watch translates watcher creation failure to rejected-class exit 3", async () => {
	const dir = makeDir();
	setupWatch(dir);
	const before = JSON.parse(run(dir, "show", "--id", "r1"));
	const watch = startWatch(dir, "r1", 5000, {
		MAILBOX_WATCH_TEST_WATCHER_FAILURE: "create",
	});
	try {
		const result = await closedWithin(watch, 1000);
		assert.equal(result.code, 3, result.stderr);
		assert.equal(result.stdout, "");
		assert.match(
			result.stderr,
			/cannot watch request "r1": injected watcher creation failure/,
		);
		assert.doesNotMatch(result.stderr, /\n\s+at /);
		assert.deepEqual(JSON.parse(run(dir, "show", "--id", "r1")), before);
	} finally {
		await stopWatch(watch);
	}
});

function guarSystemctl(...args) {
	return execFileSync("systemctl", ["--user", ...args], {
		encoding: "utf8",
	}).trim();
}

function guarShellQuote(value) {
	return `'${String(value).replaceAll("'", "'\"'\"'")}'`;
}

function guarCpuStatPath(controlGroup) {
	return path.join(
		"/sys/fs/cgroup",
		controlGroup.replace(/^\/+/, ""),
		"cpu.stat",
	);
}

function startGuarScope(unit, script, dir) {
	let stderr = "";
	let spawnError = null;
	const child = spawn(
		"systemd-run",
		[
			"--user",
			"--scope",
			"--quiet",
			"--unit",
			unit,
			"--setenv",
			`MAILBOX_DIR=${dir}`,
			"--",
			"/bin/sh",
			"-c",
			script,
		],
		{ stdio: ["ignore", "ignore", "pipe"] },
	);
	child.stderr.setEncoding("utf8");
	child.stderr.on("data", (chunk) => {
		stderr += chunk;
	});
	const closed = new Promise((resolve) => {
		child.on("error", (error) => {
			spawnError = error;
			resolve({ error });
		});
		child.on("close", (code, signal) => resolve({ code, signal }));
	});
	return {
		child,
		unit,
		closed,
		error: () => spawnError,
		stderr: () => stderr,
	};
}

function guarScopeScript(n, ids, watcherEnabled) {
	const commands = [];
	for (let i = 0; i < n; i++) {
		const command = watcherEnabled
			? `${guarShellQuote(process.execPath)} ${guarShellQuote(CLI)} watch --id ${guarShellQuote(ids[i])} --timeout 90000`
			: "sleep 90";
		commands.push(`${command} & pids="$pids $!"`);
	}
	return `pids=""\n${commands.join("\n")}\nstatus=0\nfor pid in $pids; do wait "$pid" || status=$?; done\nexit "$status"`;
}

async function waitForGuarScope(scope) {
	const deadline = Date.now() + 5000;
	let detail = "scope was not observed";
	while (Date.now() < deadline) {
		if (
			scope.error() ||
			scope.child.exitCode !== null ||
			scope.child.signalCode !== null
		) {
			throw new Error(
				`GUAR scope ${scope.unit} launcher exited: ${scope.stderr() || scope.error()?.message || "unknown"}`,
			);
		}
		try {
			const state = guarSystemctl(
				"show",
				scope.unit,
				"-p",
				"ActiveState",
				"--value",
			);
			const controlGroup = guarSystemctl(
				"show",
				scope.unit,
				"-p",
				"ControlGroup",
				"--value",
			);
			detail = `state=${state || "<empty>"} controlGroup=${controlGroup || "<empty>"}`;
			if (
				state === "active" &&
				controlGroup &&
				fs.existsSync(guarCpuStatPath(controlGroup))
			)
				return;
		} catch (error) {
			detail = error.stderr?.toString() || error.message;
		}
		await sleep(50);
	}
	throw new Error(
		`GUAR scope ${scope.unit} did not become active with readable cgroup cpu.stat: ${detail}; ${scope.stderr()}`,
	);
}

async function stopGuarScope(scope) {
	if (!scope) return;
	try {
		execFileSync("systemctl", ["--user", "stop", scope.unit], {
			stdio: "ignore",
			timeout: 5000,
		});
	} catch {
		// The scope may already be inactive after a startup failure.
	}
	if (scope.child.exitCode === null && scope.child.signalCode === null) {
		scope.child.kill("SIGKILL");
	}
	await scope.closed;
}

function readGuarCpuStat(scope) {
	const state = guarSystemctl(
		"show",
		scope.unit,
		"-p",
		"ActiveState",
		"--value",
	);
	assert.equal(
		state,
		"active",
		`GUAR scope ${scope.unit} is ${state}: ${scope.stderr()}`,
	);
	const controlGroup = guarSystemctl(
		"show",
		scope.unit,
		"-p",
		"ControlGroup",
		"--value",
	);
	assert.ok(controlGroup, `GUAR scope ${scope.unit} has no ControlGroup`);
	const cpuStatPath = guarCpuStatPath(controlGroup);
	const raw = fs.readFileSync(cpuStatPath, "utf8");
	const counters = {};
	const rawCounters = [];
	for (const key of ["user_usec", "system_usec", "usage_usec"]) {
		const match = raw.match(new RegExp(`^${key} [0-9]+$`, "m"));
		assert.ok(
			match,
			`GUAR scope ${scope.unit}: missing ${key} in ${cpuStatPath}`,
		);
		rawCounters.push(match[0]);
		counters[key] = Number(match[0].split(" ")[1]);
	}
	return {
		controlGroup,
		cpuStat: cpuStatPath,
		rawCounters: rawCounters.join("\n"),
		...counters,
	};
}

function guarDeltaUsec(end, start) {
	const delta = {};
	for (const key of ["user_usec", "system_usec", "usage_usec"]) {
		assert.ok(end[key] >= start[key], `GUAR counter ${key} moved backwards`);
		delta[key] = end[key] - start[key];
	}
	return delta;
}

async function runGuarRepetition(n, repetition, runId) {
	const dir = makeDir();
	const ids = Array.from(
		{ length: n },
		(_, i) => `guar-${runId}-${n}-${repetition}-${i}`,
	);
	const disabledUnit = `mailbox-guar-${runId}-${n}-${repetition}-disabled.scope`;
	const enabledUnit = `mailbox-guar-${runId}-${n}-${repetition}-enabled.scope`;
	let disabled;
	let enabled;
	try {
		for (const id of ids) {
			run(
				dir,
				"register",
				"--id",
				id,
				"--requester",
				"guar-requester",
				"--worker",
				"guar-worker",
				"--instruction",
				"GUAR",
			);
			run(dir, "dispatch", "--id", id);
		}
		disabled = startGuarScope(
			disabledUnit,
			guarScopeScript(n, ids, false),
			dir,
		);
		enabled = startGuarScope(enabledUnit, guarScopeScript(n, ids, true), dir);
		await Promise.all([waitForGuarScope(disabled), waitForGuarScope(enabled)]);

		// Discard startup and the first settled window; measure only window two.
		await sleep(10_000);
		const disabledStart = readGuarCpuStat(disabled);
		const enabledStart = readGuarCpuStat(enabled);
		await sleep(10_000);
		const disabledEnd = readGuarCpuStat(disabled);
		const enabledEnd = readGuarCpuStat(enabled);

		const disabledDelta = guarDeltaUsec(disabledEnd, disabledStart);
		const enabledDelta = guarDeltaUsec(enabledEnd, enabledStart);
		const enabledMinusDisabledUsec = {
			user: enabledDelta.user_usec - disabledDelta.user_usec,
			system: enabledDelta.system_usec - disabledDelta.system_usec,
			total: enabledDelta.usage_usec - disabledDelta.usage_usec,
		};
		const evidence = {
			claim:
				"issue-144-GUAR/GUAR/test_issue_144_GUAR_idle_watch_CPU_stays_within_the_approved_repeated_absolute_cap",
			n,
			repetition,
			disabled: {
				start: disabledStart,
				end: disabledEnd,
				deltaUsec: disabledDelta,
			},
			enabled: {
				start: enabledStart,
				end: enabledEnd,
				deltaUsec: enabledDelta,
			},
			enabledMinusDisabled: {
				user: enabledMinusDisabledUsec.user / 1_000_000,
				system: enabledMinusDisabledUsec.system / 1_000_000,
				total: enabledMinusDisabledUsec.total / 1_000_000,
			},
			enabledMinusDisabledUsec,
		};
		console.log(JSON.stringify(evidence));
		assert.ok(
			enabledMinusDisabledUsec.total <= 500_000,
			`GUAR N=${n} repetition=${repetition}: enabled-minus-disabled total delta ${enabledMinusDisabledUsec.total / 1_000_000} CPU-s exceeds 0.500 CPU-s`,
		);
	} finally {
		await Promise.all([stopGuarScope(disabled), stopGuarScope(enabled)]);
		fs.rmSync(dir, { recursive: true, force: true });
	}
}

/**
 * claim: issue-144-GUAR/GUAR/test_issue_144_GUAR_idle_watch_CPU_stays_within_the_approved_repeated_absolute_cap
 * claim text: idle watch CPU stays within the approved repeated absolute cap
 * scenario: Scenario: Idle watch CPU stays within the repeated absolute cap
 *   Given pre-registered pending requests and paired dedicated systemd user scopes
 *   And watcher-disabled scopes run N idle sleep children while watcher-enabled scopes run N mailbox watch children
 *   When N equals 1 and N equals 4 for three repetitions each
 *   And the first 10-second window is discarded and the second settled 10-second window is measured
 *   Then every enabled-minus-disabled total CPU delta is at most 0.500 CPU-s
 *   And user, system, and total deltas are reported separately for every repetition
 */
test("issue-144 GUAR idle watch CPU stays within the approved repeated absolute cap", {
	timeout: 240_000,
}, async () => {
	assert.equal(
		guarSystemctl("is-system-running"),
		"running",
		"systemd --user must be running",
	);
	assert.ok(
		fs.existsSync("/sys/fs/cgroup/cpu.stat"),
		"cgroup v2 cpu.stat is required",
	);
	const runId = `${process.pid}-${Date.now()}`;
	for (const n of [1, 4]) {
		for (let repetition = 1; repetition <= 3; repetition++) {
			await runGuarRepetition(n, repetition, runId);
		}
	}
});

/**
 * claim: pr-145-review-r1-SC-2/PR145:R1.F5/test_issue_144_watch_translates_post_startup_watcher_error_event_to_rejected_class_exit_3
 * claim text: a post-startup watcher error event is rejected-class exit 3 with clean stderr and no raw stack trace
 * scenario: Scenario: Watcher failure uses the documented rejected-class vocabulary
 *   Given a pending watch whose filesystem watcher fails after startup
 *   When watcher creation or its error event reports the failure
 *   Then the CLI exits 3 with clean stderr and no raw stack trace
 *   And existing timeout, not-found, and consume behavior is unchanged
 */
test("issue-144 watch translates post-startup watcher error event to rejected-class exit 3", async () => {
	const dir = makeDir();
	setupWatch(dir);
	const before = JSON.parse(run(dir, "show", "--id", "r1"));
	const watch = startWatch(dir, "r1", 5000, {
		MAILBOX_WATCH_TEST_WATCHER_FAILURE: "event",
	});
	try {
		const result = await closedWithin(watch, 1000);
		assert.equal(result.code, 3, result.stderr);
		assert.equal(result.stdout, "");
		assert.match(
			result.stderr,
			/cannot watch request "r1": injected post-startup watcher error event/,
		);
		assert.doesNotMatch(result.stderr, /\n\s+at /);
		assert.deepEqual(JSON.parse(run(dir, "show", "--id", "r1")), before);
	} finally {
		await stopWatch(watch);
	}
});

/**
 * claim: pr-145-review-r5-SC-1/PR145:R5.F3/test_r5_f3_a_command_on_a_nonexistent_id_exits_4_with_the_no_request_message_and_creates_no_lock_file
 * claim text: every non-register command against a nonexistent id rejects with exit 4 and the existing 'no request' message, and no lock file is ever created for it (the lock is opened without creation; lazy creation only after confirming the record exists)
 * scenario: Scenario: A command on a missing request leaves no lock orphan
 *   Given an empty store directory
 *   When each non-register command targets a nonexistent id
 *   Then each rejects with exit 4 and the 'no request' message
 *   And no lock file was created for the missing id
 */
test("R5.F3: a command on a nonexistent id exits 4 with 'no request' and creates no lock file", async () => {
	const dir = makeDir();
	const cmds = [
		["dispatch", "--id", "ghost"],
		["reply", "--id", "ghost", "--worker", "w1", "--status", "DONE"],
		["consume", "--id", "ghost", "--requester", "q1"],
		["pause", "--id", "ghost"],
		["resume", "--id", "ghost"],
		["rebind", "--id", "ghost", "--worker", "w2"],
		["cancel", "--id", "ghost"],
	];
	for (const args of cmds) {
		const err = runExpectFailure(dir, ...args);
		assert.equal(
			err.status,
			4,
			`${args[0]}: expected exit 4, got ${err.status}`,
		);
		assert.match(err.stderr, /no request "ghost"/);
	}
	// no lock orphans for the missing id: nothing but the record (absent) —
	// an always-create regression would leave ghost.json.lock behind
	assert.deepEqual(
		fs.readdirSync(dir),
		[],
		"lock orphan(s) left for a nonexistent id",
	);
});

/**
 * claim: pr-145-review-r5-SC-2/PR145:R5.F3/test_r5_f3_a_concurrent_register_and_not_found_probe_finish_in_the_exit_vocabulary_and_never_leave_a_lock_without_its_record
 * claim text: a real-process register racing a real-process not-found probe of the same fresh id stays inside the exit vocabulary, and the store never holds a lock file whose record is absent (the probe rejects before any lock is touched)
 * scenario: Scenario: Register races a not-found probe without lock orphans
 *   Given an empty store directory and a fresh id
 *   When a real register process and a real consume process for that id run concurrently
 *   Then both processes finish within the documented exit vocabulary
 *   And every lock file in the store has its record present
 */
test("R5.F3: concurrent register and not-found probe stay in vocabulary, no lock without its record", async () => {
	for (let rep = 0; rep < 10; rep++) {
		const dir = makeDir();
		const id = `race${rep}`;
		const outcomes = await runConcurrent(
			dir,
			[
				"register",
				"--id",
				id,
				"--requester",
				"q1",
				"--worker",
				"w1",
				"--instruction",
				"i",
			],
			["consume", "--id", id, "--requester", "q1"],
		);
		for (const o of outcomes)
			assertWithinVocabulary(o.code, `r5f3-race-${rep}`);
		// invariant: a lock file may exist only while its record exists —
		// the not-found probe must reject before any lock file is touched
		for (const name of fs.readdirSync(dir)) {
			if (!name.endsWith(".lock")) continue;
			// <id>.json.lock guards the record <id>.json (the lock suffix is
			// appended to the record's full name — slice, don't replace)
			assert.ok(
				fs.existsSync(path.join(dir, name.slice(0, -".lock".length))),
				`rep ${rep}: lock orphan ${name} without its record`,
			);
		}
	}
});

/**
 * claim: pr-145-review-r5-SC-3/PR145:R5.F3/test_r5_f3_a_legacy_record_without_a_lock_file_still_operates_and_is_serialized_with_the_lock_created_lazily
 * claim text: a legacy record written directly to the store (no lock file, as older versions left behind) remains fully operable: commands run against it succeed, the lock is created lazily only after the record was confirmed present, and concurrent consumers stay serialized with exactly-once delivery
 * scenario: Scenario: A legacy record without a lock file stays operable
 *   Given a record file written directly into the store with no lock file
 *   And a persisted reply on that record
 *   When two real mailbox consume processes contend for it
 *   Then both finish within the exit vocabulary and the reply is delivered exactly once
 *   And the lock file exists afterwards, created lazily after the record was confirmed
 */
test("R5.F3: a legacy record without a lock file still operates and is serialized (lazy lock creation)", async () => {
	const dir = makeDir();
	// legacy record: written directly, the way a pre-locking version left it
	fs.writeFileSync(
		path.join(dir, "r1.json"),
		`${JSON.stringify(
			{
				requestId: "r1",
				requester: "q1",
				worker: "w1",
				instruction: "i",
				state: "dispatched",
				registeredAt: new Date().toISOString(),
				dispatchedAt: new Date().toISOString(),
				reply: {
					status: "DONE",
					report: "x",
					worker: "w1",
					submittedAt: new Date().toISOString(),
				},
				rejectedReplies: [],
				delivered: false,
				deliveredAt: null,
				paused: false,
				deliveryAttempts: [],
			},
			null,
			2,
		)}\n`,
	);
	assert.ok(
		!fs.existsSync(path.join(dir, "r1.json.lock")),
		"no lock file expected for a legacy record",
	);

	const outcomes = await runConcurrent(
		dir,
		["consume", "--id", "r1", "--requester", "q1"],
		["consume", "--id", "r1", "--requester", "q1"],
	);
	for (const o of outcomes) assertWithinVocabulary(o.code, "r5f3-legacy");
	const delivered = outcomes.filter((o) =>
		/delivered reply for r1/.test(o.stdout),
	).length;
	assert.equal(delivered, 1, `expected exactly one delivery, got ${delivered}`);
	// lazy creation: the lock now exists, created only after the record was
	// confirmed present — never for a missing id
	assert.ok(
		fs.existsSync(path.join(dir, "r1.json.lock")),
		"legacy record gained its lock file lazily",
	);
});

// --- R6.F4: lazy-lock acquisition failure translation ---

/**
 * claim: pr-145-review-r6-SC-7/PR145:R6.F4/test_r6_f4_a_lazy_lock_acquisition_failure_is_rejected_class_exit_3_never_a_raw_lock_error
 * claim text: when the A-1 lazy lock creation itself fails to acquire (the creation target cannot be opened), the failure is translated to the rejected-class vocabulary — a clean one-line exit 3, never a raw LockAcquireError or stack trace — and the command works once the path is clear; body failures are not caught by the translation
 * scenario: Scenario: Lazy lock-acquisition failure is translated
 *   Given a legacy record that exists without a lock file
 *   And the store directory denies write, so the lazy creation cannot open the lock file
 *   When two real concurrent CLI processes resolve the request
 *   Then both commands exit 3 with a clean "cannot lock" message and no raw stack trace
 *   And neither failure is ever reported as not-found or as an unhandled lock error
 *   And once the directory is writable again the same command succeeds
 */
test("R6.F4: a lazy lock-acquisition failure is rejected-class exit 3, never a raw lock error", async () => {
	if (process.getuid() === 0) return; // chmod cannot block root
	const dir = makeDir();
	// legacy record: written directly, no lock file — the A-1 lazy creation path
	fs.writeFileSync(
		path.join(dir, "r1.json"),
		`${JSON.stringify(
			{
				requestId: "r1",
				requester: "q1",
				worker: "w1",
				instruction: "i",
				state: "dispatched",
				registeredAt: new Date().toISOString(),
				dispatchedAt: new Date().toISOString(),
				reply: null,
				rejectedReplies: [],
				delivered: false,
				deliveredAt: null,
				paused: false,
				deliveryAttempts: [],
			},
			null,
			2,
		)}\n`,
	);
	// r-x on the store directory: the no-create open sees the missing lock
	// file as ENOENT (.missing), and the A-1 lazy creation then fails its
	// create-mode open with EACCES — the R6.F4 translation path.
	const lockPath = path.join(dir, "r1.json.lock");
	fs.chmodSync(dir, 0o500);
	// R7.F2: two real concurrent CLI processes race the same lazy-lock
	// creation on the unwritable directory; every contender must receive the
	// translated rejected-class vocabulary, never not-found, a raw
	// LockAcquireError, or a stack trace.
	const [a, b] = await runConcurrent(
		dir,
		["dispatch", "--id", "r1"],
		["dispatch", "--id", "r1"],
	);
	fs.chmodSync(dir, 0o700);
	for (const [i, r] of [a, b].entries()) {
		assert.equal(r.code, 3, `contender ${i}: expected rejected-class exit 3`);
		assert.match(r.stderr, /cannot lock request "r1"/);
		assert.doesNotMatch(r.stderr, /no request "r1"/);
		assert.ok(
			!/LockAcquireError/.test(r.stderr),
			`contender ${i}: raw LockAcquireError leaked`,
		);
		assert.ok(
			!/\n {4}at /.test(r.stderr),
			`contender ${i}: raw stack trace leaked`,
		);
	}

	// recovery: the directory writable again, the command works through the
	// (now real) lazy creation
	assert.match(run(dir, "dispatch", "--id", "r1"), /dispatched r1/);
	assert.ok(fs.existsSync(lockPath), "lock file created lazily after recovery");
});
