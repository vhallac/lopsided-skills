# 018 — Skill script references use the Agent Skills relative-path convention

**Status:** accepted

## Context

Issue #118: agents running smaller models often fail to find bundled
scripts (e.g. `large-task-slicing` halting at "plan.py cannot be
found"). The skills referred to their scripts in four different ways:
the undefined `<skill-directory>/…` placeholder, bare `scripts/x`
with the resolution rule far away, repo-relative
`skills/<skill>/scripts/…` paths that only work inside a checkout of
this repository, and one skill referencing another skill's script with
no path at all.

## Decision

- **Spec form only.** Every reference to a bundled script in any skill
  markdown is a path relative to the skill root: `scripts/plan.py`,
  `scripts/worktree.sh`. The Agent Skills convention
  (agentskills.io specification, "File references") treats the folder
  containing `SKILL.md` as the base for relative paths.
- **No placeholders.** `<skill-directory>` and similar made-up
  placeholders are never used: they do not look like relative paths, so
  a model must guess what to substitute.
- **No repo-relative paths.** `skills/<skill>/scripts/…` works only in
  a checkout of this repository; an installed copy (`npx skills add`,
  pi package install) breaks it.
- **No cross-skill script references.** A skill that needs a helper
  script ships its own copy; skills stay self-contained (AGENTS.md).
- **No agent-specific variables.** `${CLAUDE_SKILL_DIR}` and `bin`
  entries on PATH are not portable across installers (npx skills and
  pi do not put `bin` on PATH) and are out of scope.
- **Scripts self-locate.** Bundled scripts resolve their own
  package/data files from their own location (`__file__`,
  `$(dirname "$0")`), never from the current folder.
- **Resolution instruction before the first script invocation.** Each
  skill that ships scripts states, before the first command that invokes a
  bundled script: paths like `scripts/plan.py` are relative to the directory
  containing this SKILL.md; use the absolute path in every command; do not
  rely on the current directory or a shell variable. The lint enforces the
  ordering: the instruction must appear before the file's first scripts/<file>
  invocation. Shell variables are ruled out because some agents do not keep
  them between commands.
- **Lint-enforced.** A repo-level test over `skills/**/*.md` fails on
  the placeholder form, the repo-relative form, and any `scripts/<file>`
  reference whose file does not exist in that skill's own folder.

## Consequences

- All existing script references were rewritten to the spec form; the
  placeholder definition paragraphs were removed.
- `publish-review` ships its own copy of the rounds-marker script
  instead of referencing review-change's; the duplication is accepted
  for self-containment. The duplicated `test_rounds.py` files are guarded
  by the repo lint, which compares them modulo their claim-block region
  (the claim lines legitimately differ: 118-SC-6/1 vs 118-SC-6/2), so a
  drift outside that region is caught.
- Future skills with scripts follow this convention from day one; the
  lint test catches violations at commit time.
