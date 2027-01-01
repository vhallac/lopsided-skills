import fs from "node:fs";
import { syncBuiltinESMExports } from "node:module";
import path from "node:path";

// Test-only --import hook: pause the real store's final rename after its
// temporary file has been written and synced, without changing store code.
const gateDir = process.env.MAILBOX_TEST_RENAME_GATE_DIR;
const requestId = process.env.MAILBOX_TEST_RENAME_GATE_ID;
if (gateDir && requestId) {
	const rename = fs.promises.rename;
	fs.promises.rename = async (...args) => {
		const [from, to] = args;
		if (
			path.basename(from).startsWith(`${requestId}.json.tmp.`) &&
			path.basename(to) === `${requestId}.json`
		) {
			fs.writeFileSync(path.join(gateDir, "paused"), "ready");
			while (!fs.existsSync(path.join(gateDir, "release"))) {
				await new Promise((resolve) => setTimeout(resolve, 10));
			}
		}
		return rename(...args);
	};
	// Keep the named node:fs/promises export used by re-registration archiving
	// aligned with the patched fs.promises method.
	syncBuiltinESMExports();
}
