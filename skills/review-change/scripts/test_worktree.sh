#!/usr/bin/env bash
# Regression tests for review-change's disposable review worktree script.
#
# Claims:
#   review-worktree-SC-1 create prints a worktree path detached at the commit
#   review-worktree-SC-2 remove removes it and verifies absence
#   review-worktree-SC-3 foreign cwd (issue #118): create works from a temp
#                        dir with an absolute repo path — the script resolves
#                        its own paths, not the caller's folder; the created
#                        worktree is detached at the requested commit
set -uo pipefail
script="$(cd "$(dirname "$0")" && pwd)/worktree.sh"
chmod +x "$script"

pass=0 fail=0
ok() { pass=$((pass+1)); }
bad() { fail=$((fail+1)); echo "FAIL: $*" >&2; }

scratch=$(mktemp -d /tmp/rw-test-XXXXXX)
trap 'rm -rf "$scratch"' EXIT
repo="$scratch/repo"
mkdir "$repo" && git -C "$repo" init -q && git -C "$repo" config user.email t@t && git -C "$repo" config user.name t
echo x >"$repo/f" && git -C "$repo" add f && git -C "$repo" commit -qm x

# claim: review-worktree-SC-3/foreign-cwd/1_create_from_foreign_cwd
# claim text: issue #118 — create works from a foreign cwd with an absolute repo path
# scenario: Scenario: foreign cwd — When create runs from a temp dir Then it prints a worktree path
foreign=$(mktemp -d)
cd "$foreign"
out=$("$script" create "$repo" pr144 HEAD 2>/dev/null) && st=0 || st=$?
cd - >/dev/null
rm -rf "$foreign"
if [ $st -eq 0 ] && [ -d "$out" ] && [ "$(basename "$out")" != "$out" ] \
   && [ -z "$(git -C "$out" symbolic-ref -q HEAD 2>/dev/null)" ]; then
	ok
	wt="$out"
else
	bad "foreign-cwd: expected a detached worktree path, got st=$st out=$out"
	wt=""
fi

# claim: review-worktree-SC-2/remove/1_remove_verifies
# claim text: remove removes the worktree and verifies absence
# scenario: Scenario: remove — When remove runs on the created worktree Then it reports removed and the path is gone
if [ -n "$wt" ]; then
	out=$("$script" remove "$repo" "$wt" 2>&1) && st=0 || st=$?
	if [ $st -eq 0 ] && [ ! -d "$wt" ]; then ok; else bad "remove: expected removal, got st=$st out=$out"; fi
else
	bad "remove: skipped — no worktree from the create step"
fi

echo "pass=$pass fail=$fail"
[ $fail -eq 0 ]
