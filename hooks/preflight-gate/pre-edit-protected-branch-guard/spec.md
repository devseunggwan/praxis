# PreToolUse Pre-Edit Protected-Branch Guard

Supported hosts: all

`hooks/preflight-gate/pre-edit-protected-branch-guard/impl.py` fires on every PreToolUse event
for `Edit`, `Write`, and `NotebookEdit` tools. It has two independent deny
paths on protected branches:

1. **Dirty-tree path** — working tree is dirty and the edit target is not
   yet part of the dirty diff (no associated issue-driven worktree).
2. **PR-workflow path** (issue #231) — working tree is clean but recent
   commits show a `(#NNN)` PR-suffix, signaling the repo uses a PR workflow.
   Direct edits on protected branches violate that workflow.

### Why this exists

The *Issue-Driven Worktree Workflow* rule ([`ETHOS.md` → Rules praxis carries](../../../ETHOS.md#rules-praxis-carries))
requires every code change to live in a dedicated issue + branch + worktree.
Existing hooks (e.g. `block-pr-without-caller-evidence`) catch violations at
PR creation time — but the window between "first file edit" and "PR creation"
was unguarded. Work could start directly on `main` / `dev` / `prod`, only
getting caught after the diff was already committed (requiring a stash →
issue → worktree → stash-pop → commit → PR recovery cycle).

This hook closes the timing gap by firing **at the moment a file is first
opened for editing**, before any character is written.

A block means: open the issue and the worktree. Making the same change where
the guard does not watch (an installed plugin copy, a generated or
materialized file, a non-git copy of a repository file) is the same
violation. Find the source repository first (symlink target, package
metadata, the README's install command) and change it there.

### Relationship to existing hooks (dual-gate)

| Hook                               | Gate timing        | Signal                                   |
| ---------------------------------- | ------------------ | ---------------------------------------- |
| `pre-edit-protected-branch-guard`  | Before first write | Dirty branch + new target file           |
| `block-pr-without-caller-evidence` | At `gh pr create`  | Missing caller-chain evidence in PR body |

The two gates are complementary, not redundant. This hook prevents the
mistake from starting; the PR gate is a backstop for cases this hook doesn't
cover (e.g. starting work on an unprotected branch then renaming it to main).

### Two tiers in one hook (deliberate — issue #1159)

The worktree check (`worktree_check.py`, folded in from the
`worktree-edit-gate` hook in #1685 — the 2026-12 sunset re-audit's `merge`
verdict) enforces the same Issue-Driven Worktree rule but ships
**opt-in** (inert without `PRAXIS_WORKTREE_ENFORCED_REPOS`), while the
protected-branch paths ship **default-on**. That asymmetry is a recorded
design decision, not drift. The #1159 attested-convention principle demotes
convention gates to advisory on shipped defaults; the protected-branch paths
are the principle's one deliberate exception because their trigger is not a
repo-local convention: editing
directly on `main`/`master`/`dev`/`prod` is a hazard in most repositories,
the deny fires only when an independent workflow signal corroborates it
(dirty tree or recent `(#NNN)` PR-suffix commits, last 3 inspected — a
solo repo with no PR history and a clean tree passes silently), and `PRAXIS_PBGUARD_SKIP=1` /
`PRAXIS_PROTECTED_BRANCHES` remain the documented escapes. The two tiers:

| Tier                     | Part of this hook          | Default    | Scope                                                                |
| ------------------------ | -------------------------- | ---------- | -------------------------------------------------------------------- |
| Generic safety net       | protected-branch paths     | **on**     | any repo, protected branches only, corroborated by a workflow signal |
| Strict worktree workflow | worktree check             | **opt-in** | enrolled repos only, branch state alone, extension-filtered          |

The worktree check runs first and its block settles the call. Each tier keeps
its own bypass: `PRAXIS_PBGUARD_SKIP=1` skips the protected-branch paths only,
and `PRAXIS_HOOK_BYPASS_WORKTREE_GATE` skips the worktree check only. The
worktree check reads `Edit` and `Write` only, as `worktree-edit-gate` did
(its matcher never covered `NotebookEdit`). Both share this hook's 10 s
timeout; a standalone run publishes that as a shared deadline for the
budget-aware git calls. See [Check: worktree](#check-worktree-worktree_checkpy).

### What is blocked

| Scenario                                                                         | Action                                                                  |
| -------------------------------------------------------------------------------- | ----------------------------------------------------------------------- |
| Protected branch + dirty tree + NEW file target                                  | `permissionDecision: "deny"` (dirty-tree path)                          |
| Protected branch + clean tree + recent commits show `(#NNN)` PR-suffix           | `permissionDecision: "deny"` (PR-workflow path, issue #231)             |
| Protected branch + dirty tree + file ALREADY in diff (in-flight)                 | silent pass-through                                                     |
| Protected branch + clean tree + no PR-suffix in recent commits                   | silent pass-through                                                     |
| Non-protected branch (`feature/…`, `issue-N-…`) + dirty tree                     | silent pass-through                                                     |
| Non-protected branch + PR-suffix in log                                          | silent pass-through (guard limited to protected branches)               |
| Edit target in `/tmp/` (no repo root found)                                      | silent pass-through (fail-open)                                         |
| Edit target in `.omc/plans/` or `.claude/projects/` (after normalization)        | silent pass-through (planning artifact; see note below)                 |
| Edit target is gitignored (`git check-ignore` matches)                           | silent pass-through (uncommittable → worktree workflow N/A, issue #493) |
| Edit target is README/CHANGELOG/docs file (unless `PRAXIS_PBGUARD_BLOCK_DOCS=1`) | silent pass-through (docs skip)                                         |
| Edit target inside `CLAUDE_PLUGIN_ROOT` (praxis plugin self-edit)                | silent pass-through                                                     |
| `PRAXIS_PBGUARD_SKIP=1` set in environment                                       | silent pass-through                                                     |
| `PRAXIS_PBGUARD_SKIP_PR_CHECK=1` set in environment                              | dirty-tree path still active; PR-workflow path skipped                  |
| `git` not installed / subprocess timeout                                         | silent pass-through (fail-open)                                         |
| Malformed stdin JSON                                                             | silent pass-through (fail-open)                                         |
| Detached HEAD                                                                    | silent pass-through (fail-open)                                         |

**Note — the planning skip normalizes first.** The patterns carry a leading
`/`, so a repo-root-relative `.omc/plans/x` still matches on a component
boundary while `username.omc/plans/x` does not (issue #513, 결함1). The slash
is added *after* `.` and `..` collapse, so `.omc/plans/../../src/app.py` is
the source file it resolves to and does not take the exemption (issue #1375).
Shared with `protected-paths-guard` via
[`hooks/_lib/_path_scope.py`](../../_lib/_path_scope.py).

### Trigger conditions

**Dirty-tree deny path (ALL must be true):**

1. `tool_name ∈ {Edit, Write, NotebookEdit}`
2. No skip rule matches (see table above)
3. `git rev-parse --abbrev-ref HEAD` returns a protected branch name
   (detached HEAD → fail-open, no block)
4. `git status --porcelain` is non-empty (dirty working tree)
5. The edit target's repo-relative path is NOT present in the dirty-file set

**PR-workflow deny path (ALL must be true):**

1. `tool_name ∈ {Edit, Write, NotebookEdit}`
2. No skip rule matches (see table above); `PRAXIS_PBGUARD_SKIP_PR_CHECK` is not `1`
3. `git rev-parse --abbrev-ref HEAD` returns a protected branch name
   (detached HEAD → fail-open, no block)
4. `git status --porcelain` is empty (clean working tree)
5. `git log --oneline -3` has at least one line matching `\(#\d+\)\s*$`
   (zero commits or git failure → empty output → no signal → no block)

### Protected branches

Default set: `main`, `dev`, `prod`, `master`.

Override via:
- `PRAXIS_PROTECTED_BRANCHES=release,stable` (comma-separated env var)
- `.claude/hook-config.json` key `"protected_branches": ["release", "stable"]`

### Issue tracker URL

The block message includes an issue tracker URL. Configure via:
- `PRAXIS_ISSUE_TRACKER_URL=https://github.com/yourorg/yourrepo/issues/new`
- `.claude/hook-config.json` key `"issue_tracker_url": "https://…"`

Default (if not set): a placeholder string instructing the user to configure.

### `.claude/hook-config.json` example

```json
{
  "issue_tracker_url": "https://github.com/yourorg/yourrepo/issues/new",
  "protected_branches": ["main", "dev", "prod"]
}
```

### Registration in consuming project's `.claude/settings.json`

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Edit|NotebookEdit|Write",
        "hooks": [
          {
            "type": "command",
            "command": "${CLAUDE_PLUGIN_ROOT}/hooks/_dispatch.sh PreToolUse 'Edit|NotebookEdit|Write' claude",
            "timeout": 10
          }
        ]
      }
    ]
  }
}
```

The hook is also registered in the praxis plugin's own `hooks/manifest.json` and
fires automatically when the plugin is loaded.

### Response (deny)

```json
{
  "hookSpecificOutput": {
    "hookEventName": "PreToolUse",
    "permissionDecision": "deny",
    "permissionDecisionReason": "[pre-edit:protected-branch-guard] Edit blocked: you are on protected branch 'main' with a dirty working tree..."
  }
}
```

### Parsing guarantees

- `tool_input.file_path` (Edit/Write) or `tool_input.notebook_path` (NotebookEdit)
  is read as-is — no shell tokenization. Paths with spaces are handled
  correctly because Python's `os.path` functions operate on raw strings.
- Git commands are run via `subprocess.run` with `cwd` derived from the edit
  target's directory. The hook never touches a shell; no injection risk.
- All `subprocess.run` calls use `timeout=5`. A slow git (network mount, cold
  index) will time out and fail-open rather than block Claude Code.
- Rename entries in `git status --porcelain` (`new -> old` and `\t`-separated
  forms) are parsed: both old and new paths are added to the dirty-file set.

### Test overrides (for CI / unit tests without a real repo)

| Env var                                   | Effect                                                                                                           |
| ----------------------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| `PRAXIS_PBGUARD_TEST_REPO_ROOT=<path>`    | Override `get_repo_root`. Use `"NONE"` to simulate not-in-a-repo.                                                |
| `PRAXIS_PBGUARD_TEST_BRANCH=<name>`       | Override current branch. Use `"HEAD"` to simulate detached HEAD.                                                 |
| `PRAXIS_PBGUARD_TEST_STATUS=<porcelain>`  | Override `git status --porcelain` output. Empty string = clean tree.                                             |
| `PRAXIS_PBGUARD_TEST_LOG=<oneline>`       | Override `git log --oneline -3` output. Empty string = no commits / no PR signal.                                |
| `PRAXIS_PBGUARD_TEST_IGNORED=<rel,paths>` | Override `git check-ignore`. Comma-separated repo-relative paths treated as gitignored. Not set = call real git. |

### Tests

```bash
bash tests/hooks/preflight-gate/test_pre_edit_protected_branch_guard.sh
```

Covers:
- **DENY paths (dirty-tree)**: dirty + protected + new target (Edit/Write/NotebookEdit),
  all four default protected branches, docs target with `PRAXIS_PBGUARD_BLOCK_DOCS=1`,
  custom protected branch list via `PRAXIS_PROTECTED_BRANCHES`.
- **DENY paths (PR-workflow, issue #231)**: clean + protected + `(#NNN)` suffix
  in all three log lines, only one of three lines matches, Write tool on clean tree,
  docs target with `PRAXIS_PBGUARD_BLOCK_DOCS=1`.
- **PASS paths**: clean tree + no PR signal, log without any `(#NNN)` suffix,
  non-protected branch (even with PR signal), `PRAXIS_PBGUARD_SKIP_PR_CHECK=1`
  (PR check only), `PRAXIS_PBGUARD_SKIP=1` with PR signal, README.md on clean
  tree with PR signal (docs skip wins), edit target already in dirty diff
  (in-flight continuation), untracked file in status (counts as in-flight),
  `/tmp/` target (fail-open: not in repo), `.omc/plans/` artifact,
  `.claude/projects/` memory file, gitignored target on both dirty-tree and
  PR-workflow paths + non-ignored target still denies when an unrelated path is
  ignored (issue #493), README.md / CHANGELOG.md / `docs/` directory
  (docs skip), `PRAXIS_PBGUARD_SKIP=1`, non-scoped tool (Bash, Read),
  `PRAXIS_PBGUARD_TEST_REPO_ROOT=NONE` (not a git repo), detached HEAD,
  malformed stdin, empty `file_path`.

## Check: worktree (`worktree_check.py`)

`hooks/preflight-gate/pre-edit-protected-branch-guard/worktree_check.py` (run
first by this hook's `impl.py` since #1685; before that the standalone
`worktree-edit-gate` hook in the `Edit|Write` dispatch group) reads every
PreToolUse event for `Edit` and `Write` tools. It blocks edits to source files when the target repo's HEAD is
on a configured base branch, enforcing the Issue-Driven Worktree Workflow.

### Ambiguity resolution (issue #437)

The original issue listed a 4th condition: "cwd is not registered in
`git worktree list`". However, the Acceptance Criteria state: "Does NOT block:
edits inside a registered worktree on any branch."

The 4th condition and the Acceptance Criteria contradict: a primary checkout
sitting on a base branch IS present in `git worktree list`, and under the
4th-condition reading, would pass the gate (it is registered).

**Resolution chosen: block based on HEAD branch, not worktree-list registration.**

A feature-branch worktree never has HEAD ∈ base-branches, so it passes the
gate naturally — no worktree-list lookup is needed. The gate's real signal is
"editing a source file while the repo is on a base branch" regardless of whether
that checkout is the primary or a named worktree.

This reading matches the stated intent: "Does NOT block: edits inside a
registered worktree on any branch" is naturally satisfied because any correctly
created feature worktree will have HEAD pointing at the feature branch, not
main/dev/prod.

### Why this exists

The *Issue-Driven Worktree Workflow* rule ([`ETHOS.md` → Rules praxis carries](../../../ETHOS.md#rules-praxis-carries))
requires every code change to live in a dedicated issue + branch + worktree.
Existing hooks (`pre-edit-protected-branch-guard`) guard against dirty-tree
or PR-workflow signal situations. This check adds a complementary gate:
**opt-in, repo-scoped, extension-filtered** blocking to enforce that no source
file in a configured repo is edited while the repo sits on a base branch.

The key difference from the protected-branch paths of this hook:

- This check is **opt-in** (default no-op; requires `PRAXIS_WORKTREE_ENFORCED_REPOS`)
- This check is **extension-aware** (only blocks source files, not markdown/JSON)
- This check fires on **branch state alone**, without requiring a dirty tree

The opposite defaults are a deliberate **two-tier design** (issue #1159):
the guard is the default-on generic safety net (protected branches only,
deny corroborated by a workflow signal), and this gate is the opt-in strict
tier for repos that explicitly enroll in the full worktree workflow. Firing
on branch state alone is exactly why this gate must stay opt-in under
the issue-#1159 attested-convention principle — without enrollment it
would deny
ordinary on-branch edits in repos that never adopted the convention. See
the matching "Two-tier defaults" section in
`pre-edit-protected-branch-guard/spec.md`.

### Default behavior (no-op)

When `PRAXIS_WORKTREE_ENFORCED_REPOS` is unset or empty, the hook exits 0
immediately and blocks nothing. This is opt-in by design — the hook must not
interfere with projects that have not been explicitly enrolled.

### Block conditions (ALL must be true)

1. `PRAXIS_WORKTREE_ENFORCED_REPOS` is non-empty AND the target file's git
   repo root matches one of the configured identifiers.
2. The file's extension (or compound extension) is in the source extension set.
3. `git rev-parse --abbrev-ref HEAD` returns a branch in the base-branch set.

### What is blocked / passed

| Scenario | Action |
| ---------- | -------- |
| Source file, enforced repo, HEAD on `main` | exit 2 (block) |
| Source file, enforced repo, HEAD on `dev` | exit 2 (block) |
| Source file, enforced repo, HEAD on `prod` | exit 2 (block) |
| Source file, enforced repo, HEAD on feature branch | pass |
| Non-source file (`.md`, `.json`, `.yaml`), enforced repo, base branch | pass |
| Source file, repo NOT in enforced list | pass |
| `PRAXIS_WORKTREE_ENFORCED_REPOS` empty or unset | pass (no-op) |
| `PRAXIS_HOOK_BYPASS_WORKTREE_GATE` set (any value) | pass |
| File not inside a git repo | pass (fail-open) |
| Detached HEAD | pass (fail-open) |
| `git` not installed / subprocess timeout | pass (fail-open) |
| Malformed stdin JSON | pass (fail-open) |
| NotebookEdit tool | pass (not in scope) |
| Bash / Read tools | pass (not in scope) |

### Env vars

| Variable | Default | Description |
| ---------- | --------- | ------------- |
| `PRAXIS_WORKTREE_ENFORCED_REPOS` | *(empty — no-op)* | Comma-separated repo identifiers. Match by basename (`praxis`) or `org/repo` (`myorg/praxis`). |
| `PRAXIS_WORKTREE_BASE_BRANCHES` | `main,dev,prod` | Comma-separated branch names that trigger the block. |
| `PRAXIS_WORKTREE_SOURCE_EXTENSIONS` | `py,ts,tsx,go,sql` | Comma-separated extensions without leading dot. Compound extensions like `j2.sql` are supported. |
| `PRAXIS_HOOK_BYPASS_WORKTREE_GATE` | *(unset)* | Set to any non-empty value to bypass for this session. |

### Repo identifier matching

Identifiers in `PRAXIS_WORKTREE_ENFORCED_REPOS` are matched against the
resolved git repo root path:

- **Basename form** (`praxis`) — matches when `os.path.basename(repo_root) == "praxis"`.
- **org/repo form** (`myorg/praxis`) — matches when the last two path
  components of `repo_root` are `myorg/praxis`.

Case-sensitive. Symlinks in the target file path are resolved before lookup.

### Extension matching

Extensions in `PRAXIS_WORKTREE_SOURCE_EXTENSIONS` are matched against the
target file's basename (no leading dot):

- `file.py` → extension `py`
- `file.j2.sql` → first tries compound `j2.sql`, then falls back to `sql`
- `Makefile` (no dot) → not a source file → pass

### Response (block)

Block is signaled via stderr (using the standard `block_message.py` helper)
and exit code 2. Example output:

```text
⚠️ WORKTREE-EDIT-GATE blocked

Why: editing a source file on base branch 'main' in 'praxis' — the Issue-Driven Worktree Workflow requires a dedicated issue + branch + worktree before writing code on base branches
Correct path: create a GitHub issue, then create a feature branch + worktree: `git worktree add <path> -b issue-N-description` and work there
Bypass (if truly needed): PRAXIS_HOOK_BYPASS_WORKTREE_GATE=1 with a one-line reason comment explaining why
Reference: CLAUDE.md → Issue-Driven Worktree Workflow (MANDATORY); docs/hook/INDEX.md → pre-edit-protected-branch-guard

Blocked file: /path/to/repo/src/module.py
Repo: /path/to/repo
```

### Tests

```bash
bash tests/hooks/preflight-gate/test_pre_edit_protected_branch_guard_worktree.sh
python3 -m pytest tests/hooks/preflight-gate/test_pre_edit_protected_branch_guard_fold.py
```

Uses a real temp git repo (init, commit, branch) to exercise genuine branch
detection — no mocking of git output. Covers all enumerated surface variants:

- Default no config → pass (no-op)
- Source file, enforced repo, `main` branch → block (Edit)
- Source file, enforced repo, `main` branch → block (Write)
- Source file, enforced repo, `dev` branch → block
- Source file, enforced repo, `prod` branch → block
- Non-source file (`.md`) on base branch → pass
- Non-source file (`.json`) on base branch → pass
- Source file on feature branch → pass
- Repo not in enforced list → pass
- Bypass env set → pass
- File not in any git repo → pass (fail-open)
- Detached HEAD → pass (fail-open)
- Edit tool → block; Write tool → block (both covered)
- Custom extensions via `PRAXIS_WORKTREE_SOURCE_EXTENSIONS` → block only configured ext
- Custom base branches via `PRAXIS_WORKTREE_BASE_BRANCHES` → block custom, pass default
- File path with spaces → block (handled correctly via Python string ops)
- Malformed JSON stdin → pass (fail-open)
- `org/repo` form identifier matching → block
