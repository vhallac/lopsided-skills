import fs from "node:fs";
import { syncBuiltinESMExports } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";

// Test-only --import hook: record any filesystem operation whose first path
// argument is the configured store directory or one of its descendants.
const storeDir = process.env.MAILBOX_TEST_STORE_DIR;
const marker = process.env.MAILBOX_TEST_ACCESS_MARKER;
if (storeDir && marker) {
	const root = path.resolve(storeDir);
	const writeMarker = fs.writeFileSync.bind(fs);
	const isStorePath = (value) => {
		let candidate;
		try {
			if (value instanceof URL) candidate = fileURLToPath(value);
			else if (typeof value === "string" || Buffer.isBuffer(value))
				candidate = path.resolve(value.toString());
			else return false;
		} catch {
			return false;
		}
		const relative = path.relative(root, candidate);
		return (
			relative === "" ||
			(relative !== ".." &&
				!relative.startsWith(`..${path.sep}`) &&
				!path.isAbsolute(relative))
		);
	};
	const mark = (method) => writeMarker(marker, `${method}\n`, { flag: "a" });
	const wrap = (object, method) => {
		const original = object[method];
		if (typeof original !== "function") return;
		object[method] = function (...args) {
			if (isStorePath(args[0])) mark(method);
			return original.apply(this, args);
		};
	};
	for (const method of Object.keys(fs.promises)) wrap(fs.promises, method);
	for (const method of Object.keys(fs)) wrap(fs, method);
	syncBuiltinESMExports();
}
