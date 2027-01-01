// Read-only, unlocked enumeration of live mailbox records (issue #150).
// Callers supply the resolved store directory and adapt results and warnings.

import fs from "node:fs";
import path from "node:path";

import { isPending, StoreError } from "./store.mjs";

export async function list(dir, { pendingOnly = false } = {}) {
	let names;
	try {
		names = await fs.promises.readdir(dir);
	} catch (err) {
		if (err.code === "ENOENT") return { records: [], warnings: [] };
		// Directory-level enumeration failures (EACCES on the store dir, …) are
		// rejected-class store failures (R3.F3): a clean one-line message within
		// the exit vocabulary, never a raw stack — decision 012 holds here too.
		throw new StoreError(`cannot read store directory: ${err.message}`, {
			exit: 3,
		});
	}
	const records = [];
	const damaged = [];
	for (const name of names) {
		// Only exact <name>.json record files participate in discovery;
		// archived superseded records (<id>.cancelled.<ts>.json, R3.F4), lock
		// files, and tmp files are not live expectations.
		if (!/^[A-Za-z0-9._-]+\.json$/.test(name) || name.includes(".cancelled."))
			continue;
		let record;
		try {
			const filePath = path.join(dir, name);
			const stats = await fs.promises.lstat(filePath);
			// Never open a non-regular entry: reading a FIFO can block forever.
			if (!stats.isFile()) {
				damaged.push(name);
				continue;
			}
			record = JSON.parse(await fs.promises.readFile(filePath, "utf8"));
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
	const warnings = damaged.length
		? [{ code: "unparseable-store-file", files: damaged }]
		: [];
	records.sort((a, b) => a.requestId.localeCompare(b.requestId));
	return { records, warnings };
}
