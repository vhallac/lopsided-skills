import { list as sharedList } from "../../mailbox/lib/list.mjs";

/** Production bound for one extension list enumeration. */
export const LIST_TIMEOUT_MS = 30_000;

/**
 * Bound one shared-list call without changing its structured result.
 * The operation and bound are injectable for deterministic consumer tests.
 * A-1: this bounds the caller's wait; it does not cancel stuck kernel I/O.
 */
export async function list(
	dir,
	{
		pendingOnly = false,
		operation = sharedList,
		timeoutMs = LIST_TIMEOUT_MS,
	} = {},
) {
	let timer;
	const timeout = new Promise((_, reject) => {
		timer = setTimeout(() => {
			const err = new Error(
				`mailbox list enumeration timed out after ${timeoutMs}ms`,
			);
			err.timedOut = true;
			reject(err);
		}, timeoutMs);
	});
	try {
		return await Promise.race([operation(dir, { pendingOnly }), timeout]);
	} finally {
		if (timer) clearTimeout(timer);
	}
}
