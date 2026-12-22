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
script_test="$(cd "$(dirname "$0")" && pwd)/$(basename "$0")"
chmod +x "$script"

pass=0 fail=0
ok() { pass=$((pass+1)); }
bad() { fail=$((fail+1)); echo "FAIL: $*" >&2; }

scratch=$(mktemp -d /tmp/rw-test-XXXXXX)
created=()
cleanup() {
  local wt
  for wt in ${created[@]:-}; do
    if [ -n "$wt" ] && [ -d "$wt" ]; then
      "$script" remove "$repo" "$wt" >/dev/null 2>&1 || true
    fi
  done
  rm -rf "$scratch" "${foreign:-}" "${foreign2:-}"
}
trap cleanup EXIT
repo="$scratch/repo"
mkdir "$repo" && git -C "$repo" init -q && git -C "$repo" config user.email t@t && git -C "$repo" config user.name t
echo x >"$repo/f" && git -C "$repo" add f && git -C "$repo" commit -qm first
echo y >>"$repo/f" && git -C "$repo" commit -qam second
first_rev=$(git -C "$repo" rev-parse HEAD~1)

# Early-exit hook for the issue-137 mid-exit regression (scenario at end of
# this script): create the foreign fixtures and a worktree, print the paths,
# and exit before the scenarios run. Setup failures exit 90 — distinct from
# the intentional mid-exit status 1 — so a failed setup can never satisfy
# the mid-exit claim.
if [ "${RW_EARLY_EXIT:-0}" = 1 ]; then
	setup_failed() { echo "early-setup failure: $*" >&2; exit 90; }
	foreign=$(mktemp -d) || setup_failed "foreign mktemp"
	foreign2=$(mktemp -d) || setup_failed "foreign2 mktemp"
	wt_ee=$("$script" create "$repo" prEarlyExit "$first_rev" 2>/dev/null) || setup_failed "early worktree create"
	created+=("$wt_ee")
	printf '%s\n%s\n%s\n%s\n' "$scratch" "$foreign" "$foreign2" "$wt_ee"
	exit 1
fi

# claim: review-worktree-SC-1/create/1_detached_at_requested_commit
# claim text: create detaches the worktree at the requested commit, not merely in a detached state
# scenario: Scenario: detached at the requested commit —
#   Given a fixture repo with two commits
#   When create requests the first commit
#   Then the worktree HEAD resolves to that first commit
foreign=$(mktemp -d)
cd "$foreign"
out=$("$script" create "$repo" pr144 "$first_rev" 2>/dev/null) && st=0 || st=$?
created+=("$out")
cd - >/dev/null
head_rev=$(git -C "$out" rev-parse HEAD 2>/dev/null)
if [ $st -eq 0 ] && [ -d "$out" ] && [ -z "$(git -C "$out" symbolic-ref -q HEAD 2>/dev/null)" ] \
   && [ "$head_rev" = "$first_rev" ]; then
	ok
else
	bad "detached-at-requested-commit: expected HEAD=$first_rev, got st=$st head=${head_rev:-none} out=$out"
fi

# claim: review-worktree-SC-3/foreign-cwd/1_create_from_foreign_cwd
# claim text: issue #118 — create works from a foreign cwd with an absolute repo path; the created worktree is detached at the requested commit
# scenario: Scenario: foreign cwd — When create runs from a temp dir Then it prints a worktree path
foreign2=$(mktemp -d)
cd "$foreign2"
out2=$("$script" create "$repo" pr144 "$first_rev" 2>/dev/null) && st2=0 || st2=$?
created+=("$out2")
cd - >/dev/null
head_rev2=$(git -C "$out2" rev-parse HEAD 2>/dev/null)
if [ $st2 -eq 0 ] && [ -d "$out2" ] && [ "$(basename "$out2")" != "$out2" ] \
   && [ -z "$(git -C "$out2" symbolic-ref -q HEAD 2>/dev/null)" ] \
   && [ "$head_rev2" = "$first_rev" ]; then
	ok
	wt="$out2"
else
	bad "foreign-cwd: expected a worktree detached at $first_rev, got st=$st2 out=$out2 head=${head_rev2:-none}"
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

# claim: review-worktree-issue-137-SC-1/exit-cleanup/1_fixtures_removed_on_mid_exit
# claim text: issue #137 — cleanup removes the scratch dir, both foreign fixture dirs, and the created worktree even when the test exits mid-run
# scenario: Scenario: mid-test exit — Given the fixtures and a created worktree exist When a child run exits before the scenarios complete Then the scratch dir, both foreign dirs, and the created worktree are all absent
child_out=$(RW_EARLY_EXIT=1 bash "$script_test" 2>/dev/null); child_st=$?
midexit_ok=1
[ $child_st -eq 1 ] || midexit_ok=0
ee_paths=0
while IFS= read -r p; do
	if [ -n "$p" ]; then
		ee_paths=$((ee_paths+1))
		[ ! -e "$p" ] || midexit_ok=0
	else
		midexit_ok=0
	fi
done <<<"$child_out"
[ "$ee_paths" -eq 4 ] || midexit_ok=0
if [ $midexit_ok -eq 1 ]; then ok; else bad "mid-exit: expected exit 1, exactly 4 fixture paths, all absent, got st=$child_st paths=$ee_paths out=$child_out"; fi

# claim: review-worktree-issue-137-SC-1/exit-cleanup/2_setup_failure_cannot_green
# claim text: issue #137 — a failure of the early-exit setup cannot satisfy the mid-exit cleanup claim: when the early worktree creation fails, the child exits with the setup-failure status and prints fewer than the four required fixture paths, so the mid-exit check fails
# scenario: Scenario: setup failure cannot green — Given a PATH mktemp wrapper that fails only the early worktree's mktemp call When the child run performs the early-exit setup Then the child exits with a status other than the intentional mid-exit status and prints fewer than four paths
ee_failwrap="$scratch/mktemp-failwrap"
mkdir "$ee_failwrap"
real_mktemp="$(command -v mktemp)"
cat >"$ee_failwrap/mktemp" <<EOF
#!/usr/bin/env bash
for a in "\$@"; do case "\$a" in *prEarlyExit*) exit 90 ;; esac; done
exec "$real_mktemp" "\$@"
EOF
chmod +x "$ee_failwrap/mktemp"
fail_out=$(PATH="$ee_failwrap:$PATH" RW_EARLY_EXIT=1 bash "$script_test" 2>/dev/null); fail_st=$?
fail_paths=0
while IFS= read -r p; do [ -n "$p" ] && fail_paths=$((fail_paths+1)); done <<<"$fail_out"
if [ "$fail_st" -ne 1 ] && [ "$fail_paths" -lt 4 ]; then
	ok
else
	bad "setup-failure: expected a non-mid-exit status and fewer than 4 paths, got st=$fail_st paths=$fail_paths out=$fail_out"
fi

echo "pass=$pass fail=$fail"
[ $fail -eq 0 ]
