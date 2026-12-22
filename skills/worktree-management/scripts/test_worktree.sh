#!/usr/bin/env bash
# Regression tests for the worktree-management release guard (issue 53).
#
# Claim-mapped matrix (claim ids repo-scoped to feature file test_worktree):
#   test_worktree-SC-1  release with no open plan and no open PR removes the
#                       stream worktree (the bug case: failed before the fix)
#   test_worktree-EXT-1 an open .todo/task_plan.md refuses the release and
#                       keeps the worktree
#   test_worktree-EXT-2 an open PR on the release branch refuses the release
#                       and keeps the worktree
#   test_worktree-EXT-3 a gh failure while checking PR state refuses the
#                       release (fail closed) and keeps the worktree
#   test_worktree-EXT-4 omitting <branch> still runs the PR guard: the branch
#                       is derived from the worktree HEAD, so an open PR is
#                       refused
#   test_worktree-SC-2 a clean release leaves the path absent from
#                       `git worktree list`
#
# Scaffolds a throwaway git repo with a worktree under ../<repo>-wt/<stream>,
# mirroring the skill's layout. gh is stubbed via a fake bin dir.
set -uo pipefail
cd "$(dirname "$0")"
test_self="$PWD/$(basename "$0")"
script=./worktree.sh
chmod +x "$script"

pass=0 fail=0
ok() { pass=$((pass+1)); }
bad() { fail=$((fail+1)); echo "FAIL: $*" >&2; }

fake_gh_dir=$(mktemp -d)
cat >"$fake_gh_dir/gh" <<'EOF'
#!/usr/bin/env bash
# fake gh: echoes the stub file set by tests; exits 1 when GH_FAIL is set
[ "${GH_FAIL:-0}" = 1 ] && exit 1
cat "${GH_FAKE_OUT:-/dev/null}"
EOF
chmod +x "$fake_gh_dir/gh"
export PATH="$fake_gh_dir:$PATH"

scratch=$(mktemp -d /tmp/wt-test-XXXXXX)
trap 'rm -rf "$fake_gh_dir" "$scratch" "${foreign:-}"' EXIT

# Early-exit hook for the issue-137 mid-exit regression (scenario at end of
# this script): print the fixture paths and exit before the scenarios run.
# Setup failures exit 90 — distinct from the intentional mid-exit status 1 —
# so a failed setup can never satisfy the mid-exit claim.
if [ "${WMT_EARLY_EXIT:-0}" = 1 ]; then
	setup_failed() { echo "early-setup failure: $*" >&2; exit 90; }
	foreign=$(mktemp -d) || setup_failed "foreign mktemp"
	printf '%s\n%s\n%s\n' "$fake_gh_dir" "$scratch" "$foreign"
	exit 1
fi

repo="$scratch/repo"
mkdir "$repo" && git -C "$repo" init -q && git -C "$repo" config user.email t@t && git -C "$repo" config user.name t
echo x >"$repo/f" && git -C "$repo" add f && git -C "$repo" commit -qm x
git -C "$repo" remote add origin "https://github.com/test-org/$$-repo.git"
stream=fix/foo
git -C "$repo" worktree add -q "$scratch/repo-wt/$stream" -b "$stream" 2>/dev/null
wt="$scratch/repo-wt/$stream"

pr_stub="$scratch/pr.txt"
: >"$pr_stub"
export GH_FAKE_OUT="$pr_stub"

# claim: test_worktree-SC-3/foreign-cwd/1_release_from_foreign_cwd
# claim text: issue #118 — release works from a foreign cwd; the script resolves its own paths, not the caller's folder
# scenario: Scenario: foreign cwd — When release runs from a temp dir with an absolute repo path Then the release succeeds
script_abs="$PWD/$script"
foreign=$(mktemp -d)
cd "$foreign"
out=$("$script_abs" release "$repo" "$stream" 2>&1) && st=0 || st=$?
cd -
if [ $st -eq 0 ] && [ ! -d "$wt" ]; then ok; else bad "foreign-cwd: expected success+removal from foreign cwd, got st=$st out=$out"; fi
git -C "$repo" worktree add -q "$scratch/repo-wt/$stream" "$stream" 2>/dev/null || git -C "$repo" worktree add -q "$scratch/repo-wt/$stream" -b "$stream" 2>/dev/null

# claim: test_worktree-SC-1/1/case1_clean_release_removed
# claim text: release removes the stream worktree when no plan is open and no PR is open
# scenario: Scenario: clean release — When release runs with no open plan and no open PR Then the worktree is removed
out=$("$script" release "$repo" "$stream" 2>&1) && st=0 || st=$?
if [ $st -eq 0 ] && [ ! -d "$wt" ]; then ok; else bad "case1: expected success+removal, got st=$st out=$out"; fi

git -C "$repo" worktree add -q "$scratch/repo-wt/$stream" "$stream" 2>/dev/null || git -C "$repo" worktree add -q "$scratch/repo-wt/$stream" -b "$stream" 2>/dev/null

# claim: test_worktree-EXT-1/E1/case2_plan_refuses_release
# claim text: an open .todo/task_plan.md refuses the release and keeps the worktree
# scenario: Scenario: open plan — When release runs with an open plan Then it is refused and the worktree is kept
mkdir -p "$wt/.todo" && touch "$wt/.todo/task_plan.md"
out=$("$script" release "$repo" "$stream" 2>&1) && st=0 || st=$?
if [ $st -ne 0 ] && [ -f "$wt/.todo/task_plan.md" ]; then ok; else bad "case2: expected refusal+keep, got st=$st out=$out"; fi
rm -rf "$wt/.todo"

# claim: test_worktree-EXT-2/E2/case3_open_pr_refuses_release
# claim text: an open PR on the release branch refuses the release and keeps the worktree
# scenario: Scenario: open PR — When release runs with an open PR on the branch Then it is refused and the worktree is kept
echo "https://github.com/x/y/pull/1" >"$pr_stub"
out=$("$script" release "$repo" "$stream" fix/foo 2>&1) && st=0 || st=$?
if [ $st -ne 0 ] && [ -d "$wt" ]; then ok; else bad "case3: expected PR refusal, got st=$st out=$out"; fi

# claim: test_worktree-EXT-3/E3/case4_gh_failure_fails_closed
# claim text: a gh failure while checking PR state refuses the release (fail closed) and keeps the worktree
# scenario: Scenario: gh failure — When the gh PR check fails Then the release is refused and the worktree is kept
out=$(GH_FAIL=1 "$script" release "$repo" "$stream" fix/foo 2>&1) && st=0 || st=$?
if [ $st -ne 0 ] && [ -d "$wt" ]; then ok; else bad "case4: expected gh-failure refusal, got st=$st out=$out"; fi
unset GH_FAIL

# claim: test_worktree-EXT-4/E4/case5_derived_branch_pr_guard
# claim text: omitting <branch> still runs the PR guard — the branch is derived from the worktree HEAD, so an open PR is refused
# scenario: Scenario: derived branch — When release omits <branch> and HEAD's branch has an open PR Then the release is refused
out=$("$script" release "$repo" "$stream" 2>&1) && st=0 || st=$?
if [ $st -ne 0 ] && [ -d "$wt" ]; then ok; else bad "case5: expected derived-branch PR refusal, got st=$st out=$out"; fi

# claim: test_worktree-SC-2/2/case6_clean_release_absent_from_list
# claim text: a clean release leaves the path absent from `git worktree list`
# scenario: Scenario: list-clean release — When a clean release completes Then the worktree path is absent from `git worktree list`
: >"$pr_stub"
out=$("$script" release "$repo" "$stream" fix/foo 2>&1) && st=0 || st=$?
if [ $st -eq 0 ] && ! git -C "$repo" worktree list --porcelain | grep -qF "$scratch/repo-wt/$stream"; then ok; else bad "case6: expected list-clean release, got st=$st out=$out"; fi

# claim: test_worktree-issue-137-SC-1/exit-cleanup/1_fixtures_removed_on_mid_exit
# claim text: issue #137 — the EXIT trap removes the fake gh dir, the scratch dir, and the foreign fixture dir even when the test exits mid-run
# scenario: Scenario: mid-test exit — Given the fixtures exist When a child run exits before the scenarios complete Then the fake gh dir, the scratch dir, and the foreign dir are all absent
child_out=$(WMT_EARLY_EXIT=1 bash "$test_self" 2>/dev/null); child_st=$?
midexit_ok=1
[ $child_st -eq 1 ] || midexit_ok=0
wmt_paths=0
while IFS= read -r p; do
	if [ -n "$p" ]; then
		wmt_paths=$((wmt_paths+1))
		[ ! -e "$p" ] || midexit_ok=0
	else
		midexit_ok=0
	fi
done <<<"$child_out"
[ "$wmt_paths" -eq 3 ] || midexit_ok=0
if [ $midexit_ok -eq 1 ]; then ok; else bad "mid-exit: expected exit 1, exactly 3 fixture paths, all absent, got st=$child_st paths=$wmt_paths out=$child_out"; fi

# claim: test_worktree-issue-137-SC-1/exit-cleanup/2_setup_failure_cannot_green
# claim text: issue #137 — a failure of the early-exit setup cannot satisfy the mid-exit cleanup claim: when the early foreign fixture is not created, the child exits with the setup-failure status and prints fewer than the three required fixture paths, so the mid-exit check fails
# scenario: Scenario: setup failure cannot green — Given a PATH mktemp wrapper that fails the child's third mktemp call while WMT_EARLY_EXIT=1 When the child run performs the early-exit setup Then the child exits with a status other than the intentional mid-exit status and prints fewer than three paths
wm_failwrap="$scratch/mktemp-failwrap"
mkdir "$wm_failwrap"
wm_real_mktemp="$(command -v mktemp)"
wm_count="$wm_failwrap/count"
: >"$wm_count"
cat >"$wm_failwrap/mktemp" <<EOF
#!/usr/bin/env bash
n=\$(cat "$wm_count" 2>/dev/null || echo 0)
n=\$((n+1))
echo "\$n" >"$wm_count"
if [ "\${WMT_EARLY_EXIT:-0}" = 1 ] && [ "\$n" -eq 3 ]; then exit 90; fi
exec "$wm_real_mktemp" "\$@"
EOF
chmod +x "$wm_failwrap/mktemp"
fail_out=$(PATH="$wm_failwrap:$PATH" WMT_EARLY_EXIT=1 bash "$test_self" 2>/dev/null); fail_st=$?
fail_paths=0
while IFS= read -r p; do [ -n "$p" ] && fail_paths=$((fail_paths+1)); done <<<"$fail_out"
if [ "$fail_st" -ne 1 ] && [ "$fail_paths" -lt 3 ]; then
	ok
else
	bad "setup-failure: expected a non-mid-exit status and fewer than 3 paths, got st=$fail_st paths=$fail_paths out=$fail_out"
fi

echo "pass=$pass fail=$fail"
[ $fail -eq 0 ]
