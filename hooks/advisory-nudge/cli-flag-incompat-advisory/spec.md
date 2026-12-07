# PreToolUse CLI Flag Checks

Supported hosts: all

`hooks/advisory-nudge/cli-flag-incompat-advisory/impl.py` runs two checks on
every Bash call:

- **`gh` flag check** (`gh_flags.py`) — denies a `gh <subcmd>` call that
  passes a flag outside the subcommand's accepted set. This was the
  standalone `gh-flag-verify` hook until #1685 folded it in (the 2026-12
  sunset re-audit's `merge` verdict, `docs/hook-prune-audit.md`). It runs only
  on the claude and codex hosts, the hosts `gh-flag-verify` was registered
  for, and keeps that hook's message prefix and rewrite variable. See
  [Check: gh flags](#check-gh-flags-gh_flagspy).
- **Advisory checks** (below) — nudge `<cli> <subcmd> --help` before known
  mode-incompatible flag combinations land on external CLIs whose surface
  area is too large or too version-fluid to safely hard-block.

A deny or a rewrite from the `gh` check settles the call; otherwise the
advisory checks run. The two never match the same command segment: the `gh`
check reads only `gh` segments and the advisory checks only `git` /
`kubectl` ones, and the rewrite arm fires only on a single-segment command.

### Why this exists

The `gh` check blocks unknown flags on a maintained `gh` COMPAT table.
The same friction recurs on other CLIs (`git`, `kubectl`), but:

- their subcommand surface is larger
- their flag tables shift across versions
- a hard block would have unacceptable false-positive cost

Memory entry `feedback_external_cli_verify_first` covers the "always run
`--help` before guessing flag combinations" rule and has been refreshed
for ≥1 prior incident, but the retrieval moment (command composition)
keeps failing. This hook moves a fragment of the enforcement to the Bash
boundary as a low-cost reminder (issue #248).

### What is detected

#### `git merge-tree` mode conflict

`git merge-tree` has a modern `--write-tree` mode and a deprecated
`--trivial-merge` mode. Modern flags (`--name-only`, `--write-tree`) only
work in modern mode, which is selected by **1 or 2** positional branch
arguments. Three positionals drops merge-tree into legacy mode and the
modern flag is rejected with the confusing message
`fatal: --trivial-merge is incompatible with all other options` — even
though the operator never wrote `--trivial-merge`.

| Command                                                                                       | Action                                                    |
| --------------------------------------------------------------------------------------------- | --------------------------------------------------------- |
| `git merge-tree --name-only abc HEAD origin/main`                                             | **ADVISORY** — 3 positionals + modern flag                |
| `git merge-tree --write-tree A B C`                                                           | **ADVISORY**                                              |
| `git merge-tree --name-only $(git merge-base HEAD origin/main) HEAD origin/main`              | **ADVISORY** (3 positionals expanded)                     |
| `git -C /tmp merge-tree --name-only A B C`                                                    | **ADVISORY** — `-C` is git global                         |
| `git merge-tree --name-only HEAD origin/main`                                                 | **SILENT** — 2 positionals, modern OK                     |
| `git merge-tree --merge-base=A --name-only HEAD origin/main`                                  | **SILENT** — explicit merge-base (equals form)            |
| `git merge-tree --merge-base A --name-only HEAD origin/main`                                  | **SILENT** — explicit merge-base (space form)             |
| `git merge-tree -X ours --name-only HEAD origin/main`                                         | **SILENT** — `-X` consumes one value token                |
| `git merge-tree --merge-base $(git merge-base HEAD origin/main) --name-only HEAD origin/main` | **SILENT** — unquoted `$(...)` run coalesced as one value |
| `git merge-tree --merge-base "$(...)" --name-only HEAD origin/main`                           | **SILENT** — quoted form already one token                |
| `git merge-tree abc HEAD origin/main`                                                         | **SILENT** — no modern flag (legacy form)                 |

#### `kubectl` deprecated flag

Known deprecations:

| Flag                     | Reason                                                 |
| ------------------------ | ------------------------------------------------------ |
| `--use-protocol-buffers` | Removed in kubectl ≥1.27 — protobuf is auto-negotiated |

| Command                                             | Action                                                          |
| --------------------------------------------------- | --------------------------------------------------------------- |
| `kubectl --use-protocol-buffers get pods`           | **ADVISORY**                                                    |
| `kubectl --use-protocol-buffers=true get pods`      | **ADVISORY** (`=value` form)                                    |
| `kubectl --use-protocol-buffers exec pod -- mytool` | **ADVISORY** — flag is kubectl-side, before `--`                |
| `kubectl exec pod -- mytool --use-protocol-buffers` | **SILENT** — flag is the in-container command's arg, after `--` |
| `kubectl get pods -n default`                       | **SILENT**                                                      |

### Response format

```
stderr: "[cli-flag-incompat-advisory] <cli> <category>\n<body>"
exit 0
```

Advisory checks never block and never emit JSON. The user
sees the stderr text and decides whether to re-run with the suggested
fix or proceed. The `gh` check's deny and rewrite responses are described in
[Check: gh flags](#check-gh-flags-gh_flagspy).

### Adding a new CLI

The hook uses a plugin-style registry:

```python
def _check_<cli>(seg: list[Token]) -> Optional[str]:
    argv = filter_argv(seg)
    if not argv or argv[0].text != "<cli>":
        return None
    # Return advisory text or None
    ...

CHECKS = (_check_git, _check_kubectl, _check_<new_cli>)
```

Command segments come from `_hook_utils.tokenize_with_roles` (role-aware
tokenization, issue #263), so each check receives typed `Token` segments
and `filter_argv` drops env-prefix/wrapper tokens before matching.

Each check function returns `Optional[str]` (the advisory text). The hook
walks every command segment, runs every check, and emits the first hit.

### Parsing guarantees (fail-open)

- malformed JSON stdin → exit 0
- non-Bash tool → exit 0
- empty / whitespace command → exit 0
- uncaught exception in inner logic → swallowed, exit 0
- `python3` unavailable → shell wrapper exits 0

### Relationship to sibling hooks

| Hook                          | Scope                                                  | Overlap                                                             |
| ----------------------------- | ------------------------------------------------------ | ------------------------------------------------------------------- |
| `block-gh-state-all`          | `gh search --state all`                                | Co-fires with the `gh` check on `gh search`; see below              |
| `verify-commit-flag-override` | `git commit --no-verify` etc.                          | Complementary — covers commit safety, this hook covers shape errors |

### Tests

```bash
bash tests/hooks/advisory-nudge/test_cli_flag_incompat_advisory.sh
bash tests/hooks/advisory-nudge/test_cli_flag_incompat_advisory_gh.sh
python3 -m pytest tests/hooks/advisory-nudge/test_cli_flag_incompat_advisory_gh_rewrite.py
```

The first file: 26 cases: 7 advisory (4 git merge-tree variants, 3 kubectl including
flag-before-`--`), 17 silent (correct merge-tree usage including
space-form `--merge-base`, `-X`, `--strategy-option`, unquoted `$(...)`
command substitution, equals-form `--merge-base=$(...)`, quoted
`"$(...)"`, `kubectl exec -- mytool --flag` remote-arg shadowing,
unrelated commands, comment), 2 infrastructure (non-Bash passthrough,
malformed JSON fail-open). The other two cover the `gh` check (listed under
its own Tests heading below) through this hook's `impl.py`, plus the host
scope: on a host outside `GH_FLAG_HOSTS` the `gh` check does not run.

## Check: gh flags (`gh_flags.py`)

`hooks/advisory-nudge/cli-flag-incompat-advisory/gh_flags.py` reads every Bash tool call and hard-blocks
`gh <subcommand>` invocations that supply a flag not in the subcommand's
accepted set, emitting `permissionDecision: "deny"` before the command executes.

#### Why this exists

Claude routinely pattern-matches a flag from one subcommand to another where
it doesn't exist (e.g. `--base` on `gh issue list`, `--include-prs` on
`gh pr list`). The existing `block-gh-state-all` hook covers one specific
value-based mistake (`--state all` on search); this hook generalises the
pattern to cover unknown-flag mistakes structurally across all listed
subcommands. Flag compatibility table sourced from `gh <subcmd> --help` output
(verified live — see PR #176 for captured --help outputs).

#### What is blocked

The hook uses the same role-aware structural tokenization
(`_hook_utils.tokenize_with_roles`, issue #263) as sibling hooks. Only subcommands
explicitly listed in the compatibility table are validated; unknown subcommands
pass through silently (fail-open). Inherited flags (`--help`, `-R/--repo`,
`--hostname`, `--color`) are always allowed regardless of subcommand.

| Command | Action |
| --------- | -------- |
| `gh issue list --base main` | **BLOCKED** (`--base` not valid for `issue list`) |
| `gh pr list --include-prs` | **BLOCKED** (`--include-prs` not valid for `pr list`) |
| `gh issue create --base main` | **BLOCKED** (`--base` not valid for `issue create`) |
| `gh pr create --state open` | **BLOCKED** (`--state` not valid for `pr create`) |
| `gh search repos --state open` | **BLOCKED** (`--state` not valid for `search repos`) |
| `gh issue list --base main` chained after valid cmd | **BLOCKED** (chained segment scanned) |
| `gh -R owner/repo issue list --base main` | **BLOCKED** (global flag stripped before check) |
| `gh issue list --state all` | **PASS** (`--state` is valid for `issue list`) |
| `gh pr list --state merged` | **PASS** (`--state` is valid for `pr list`) |
| `gh search issues --state open` | **PASS** (`--state` is valid for `search issues`) |
| `gh release list --limit 10` | **PASS** (unknown subcommand — silent pass-through) |
| `gh pr comment 1 --body "note --base flag"` | **PASS** (flag text inside quoted string) |
| Non-Bash tool (`Read`, `Write`, etc.) | **PASS** |

#### Covered subcommands

Validated against the static compatibility table (flags sourced from `gh --help`,
verified 2026-05-11):

| Subcommand | Notable valid-only flags |
| ------------ | ------------------------ |
| `gh search issues` | `--state {open\|closed}`, `--include-prs`, `--app`, `--commenter` |
| `gh search prs` | `--state {open\|closed}`, `--merged`, `--review`, `--checks` |
| `gh search repos` | `--stars`, `--forks`, `--topic` (no `--state`) |
| `gh issue list` | `--state {open\|closed\|all}`, `--mention`, `--search` |
| `gh pr list` | `--state {open\|closed\|merged\|all}`, `--base`, `--head`, `--draft` |
| `gh issue create` | `--title`, `--body`, `--assignee`, `--label`, `--milestone` |
| `gh pr create` | `--base`, `--head`, `--fill`, `--reviewer`, `--draft` |
| `gh issue comment` | `--body`, `--edit-last`, `--delete-last` |
| `gh pr comment` | `--body`, `--edit-last`, `--delete-last` |

#### Relationship to block-gh-state-all

`block-gh-state-all` blocks the specific value `--state all` on `gh search`
subcommands (a value-level check). This hook blocks unknown flag *names*
(a flag-presence check). The two co-fire in the same PreToolUse group; both may block the same command without conflict — deny
precedence ensures the user sees the first denial reason. Removing either
hook does not break the other.

#### Response

```json
{
  "hookSpecificOutput": {
    "hookEventName": "PreToolUse",
    "permissionDecision": "deny",
    "permissionDecisionReason": "Flag '--base' is not valid for 'gh issue list'. Run 'gh issue list --help' to see accepted flags."
  }
}
```

#### Rewrite arm — `PRAXIS_GH_FLAG_VERIFY_REWRITE=1` (issue #1334)

Off by default. Exported as `1` (surrounding whitespace is stripped before the
comparison), a deny whose offending flag has exactly one plausible correction
is replaced by that correction, handed to the harness through
`hookSpecificOutput.updatedInput` so the call proceeds. Nothing else about the
detection changes.

This arm makes a **guess**, which the sibling `block-gh-state-all` arm does
not. `--state all` is invalid for `gh search` and omitting it returns every
state, so that correction restores an intent the CLI rejected — there is one
answer and no judgement. A misspelled flag has no such property: the hook is
inferring what the caller meant to type. Four guards keep the inference narrow
enough to be worth making, and every one of them falls back to the ordinary
deny:

| Guard | Why |
| ----- | --- |
| exactly one candidate one edit away | `--stat` sits one edit from both `--state` and `--stats`; with two candidates the hook has no basis to pick, and guessing replaces a round-trip the actor resolves in one turn with a wrong flag they never chose |
| long flags only | `-b` is one edit from `-B`, `-a`, and every other single letter the subcommand accepts, so uniqueness carries no information about intent at that length |
| the value arity has to match in both directions | a value-taking flag given no value leaves a command gh still rejects; so does a value-less flag inheriting the offender's value (`--wed open` → `--web open`, where `open` becomes a positional gh does not accept). Either way the swap trades one error for another |
| single segment, no line continuation | same reasoning as the sibling arm: the correction must change exactly the one thing it claims to change |

The swap is textual (the tokenizer keeps no offsets, so rebuilding the command
from tokens would lose the caller's quoting) and then certified by
re-tokenizing: the result must match the original tokens with exactly one
position changed, and that position must be the offending flag.

The corrected call is announced on the same object, as `additionalContext` —
naming both flags and both commands. Not decoration: the transcript's
`tool_use` record keeps the command the model wrote (measured on Claude Code
2.1.266), so an unannounced rewrite is invisible to the actor, to a reviewer
reading the transcript, and to the praxis hooks that scan prior calls.

Each firing is recorded in the fire ledger with decision `rewrite`
(`_fire_ledger.DECISION_REWRITE`), which is what the promotion-to-default
decision is measured on — and for an arm that guesses, that measurement is the
whole basis for ever promoting it.

#### Tests

```bash
bash tests/hooks/advisory-nudge/test_cli_flag_incompat_advisory_gh.sh
python3 -m pytest tests/hooks/advisory-nudge/test_cli_flag_incompat_advisory_gh_rewrite.py
```

The pytest file covers the rewrite arm: the two value spellings it corrects,
the other `tool_input` fields surviving, the context naming both flags, the
corrected command no longer denying, the arm switch across
unset/`0`/`""`/`true`/`11`, and each guard's fallback to the deny (two
candidates, no candidate, a short flag, a missing value, a compound command, a
line continuation) plus `_edit_distance_1`'s own insert/delete/substitute
table.

Covers 26 cases: known-good calls per subcommand (silent), known-bad
single-flag deny paths (`--base` on issue list, `--include-prs` on pr list,
`--base` on issue create, `--state` on pr create, `--state` on search repos),
multiple-flags-one-bad deny, unknown subcommand silent pass-through, non-Bash
tool silent, malformed JSON fail-open, quoted body containing flag text (silent),
chained command with bad flag in second segment, gh global flag stripping, and
short-flag validation.
