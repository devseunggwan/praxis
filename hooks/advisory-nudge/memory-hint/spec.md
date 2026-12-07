# PreToolUse Memory Hint

Supported hosts: all
Requires: hookable-memory-store (a memory dir using `hookable:`/`hookKeywords:` frontmatter; absent = permanent no-op)

`hooks/advisory-nudge/memory-hint/impl.py` fires on PreToolUse for `Bash`, `Edit`, `Write`,
`NotebookEdit`, and `AskUserQuestion` tool calls and emits stderr lines
referencing user-scoped memory files whose YAML frontmatter declares
`hookable: true` plus a matching `hookKeywords: [...]` token. Memories opt
into specific events via `hookEvents: [...]` (default `[Bash]`). The signal
is purely attention-shifting for the LLM's next reasoning step — the hook
**never blocks**, **never asks**, **always exits 0**.

### Why this exists

Some friction patterns can be matched with structural enforcement (e.g.
`block-gh-state-all`, the `gh` flag check of `cli-flag-incompat-advisory`). Others — like "verify the CLI flag
before using it" — only show up as soft-textual rules in memory files. Without a hook,
Claude only retrieves those memories *after* a failure, not while
constructing the tool call. This hook surfaces them at decision-construction
time so the LLM has the option to reconsider before executing.

Reference: issue [#139](https://github.com/devseunggwan/praxis/issues/139).

### Frontmatter contract

Memory authors opt in by adding fields to their existing frontmatter:

```yaml
---
name: my-memory
description: Short rule statement
type: feedback
hookable: true                                  # opt-in switch
hookKeywords: [kubectl, gh]                     # match tokens (whole-token)
hookEvents: [Bash, Edit, AskUserQuestion]       # event whitelist (default [Bash])
---
```

| Field | Required | Notes |
| ------- | ---------- | ------- |
| `hookable` | yes | scalar; `true` / `True` / `TRUE` / `yes` / `Yes` enable. Anything else (or missing) → not indexed. |
| `hookKeywords` | yes | flat single-line list, e.g. `[a, b, "c d"]`. Scalar form (`hookKeywords: kubectl`) is **rejected** — the memory is silently skipped. |
| `hookEvents` | no | flat single-line list of supported tool names — any of `Bash`, `Edit`, `Write`, `NotebookEdit`, `AskUserQuestion`. Default `[Bash]`. Tool names outside that set are dropped; if every listed event is unsupported, the parser retains the default `[Bash]`. |
| `description` | no | optional; emitted after em-dash when present. Without it, the stderr line is just `[memory:hookable] {filename}`. |
| `type` | no | unrelated taxonomy field; the parser ignores it. `type` ≠ `hookable`. |

### Authoring

The fields above are not authored by hand in the typical flow. The `retrospect` skill emits them at memory-write time. See [`skills/retrospect/references/stage4-execution.md`](../../../skills/retrospect/references/stage4-execution.md) Stage 4 Action 1 — specifically the "Frontmatter contract — `memory-hint` opt-in" subsection — for the per-category `hookable` default matrix and `hookKeywords` selection rules. This file specifies the **runtime parser contract** (what the hook accepts); the Stage 4 reference specifies the **authoring decision** (which memories should opt in, which keywords to pick).

### Per-event tokenization

| Event | Payload surface | Tokenization |
| --- | --- | --- |
| `Bash` | `tool_input.command` | shlex via `safe_tokenize` (quoted multi-words preserved as a single non-matching token — see AC-10) |
| `Edit` | `file_path` + `old_string` + `new_string` | free-text regex (ASCII identifier-with-dashes OR unicode word) |
| `Write` | `file_path` + `content` | free-text regex |
| `NotebookEdit` | `notebook_path` + `new_source` | free-text regex |
| `AskUserQuestion` | each question's `question` + `header` + every option's `label` + `description` | free-text regex |

Whole-token equality + case-sensitive matching applies uniformly across events.

### Hook execution model

Per Anthropic docs (https://code.claude.com/docs/en/hooks), PreToolUse hooks
run **in parallel**. Array position in `hooks.json` is presentational, not a
priority gate. When multiple hooks return decisions, precedence is
`deny > defer > ask > allow`. `memory-hint` only emits stderr (no
`permissionDecision`) so it co-fires with the blocking hooks — the user may
see a hint line *alongside* a block from `block-gh-state-all` (exit 2) or an
`ask` from `side-effect-scan`. Co-firing is intentional: the hint can
clarify *why* a block fired.

Since #1239 the `Bash` leg is a member of the `PreToolUse(Bash)` dispatch
group, where members run in manifest order and a deny ends the group at
once. The leg is declared first in that roster so its stderr is forwarded
before any deny can return — pinned by
`tests/hooks/_lib/test_dispatch.py::test_memory_hint_runs_before_any_bash_deny`.
The other matchers keep their own standalone node.

### Matching semantics

- **Whole-token equality, case-sensitive.** `hookKeywords: [kubectl]` matches
  the bare token `kubectl` but NOT `Kubectl`, `KUBECTL`, or `kubectl-prod`.
  Authors who want case-insensitive matching list the casings explicitly.
- Quoted **multi-word** strings are preserved as a single token (shlex
  behavior). `echo "use kubectl"` parses tokens as `[echo, use kubectl]`
  (the quotes are stripped, the spaces stay) — the keyword `kubectl` does
  NOT match the multi-word token. This is the false-positive guard.
- Quoted **single-word** strings are NOT protected — shlex strips the quotes
  and the bare word is matched normally. `gh search issues "kubectl"` ends
  up as `[gh, search, issues, kubectl]` and matches the `kubectl` keyword.
- Comment-prefixed lines (`# kubectl get`) DO match. `safe_tokenize` runs
  with `commenters = ""` so `#` is just another token; `kubectl` ends up as
  argv[1] of the segment and is matched. Niche case; accepted v1 behavior.

### Discovery and fail-safe

Memory directory resolution is delegated to the shared resolver
`hooks/_lib/_memory_dir.py` (`resolve_memory_dir()`) — hoisted there as the
single source of truth in #823 after `momentum-rule-retrieval-gate`'s private
copy drifted from the #799/#800 per-character slugify fix. Resolution order:

1. `PRAXIS_MEMORY_DIR` env var (when set + points to an existing directory)
2. fallback `~/.claude/projects/{slugified-cwd}/memory/` — slugify rule:
   replace every non-alphanumeric character in the absolute cwd with `-`
   (per-character, not collapsed) — matches Claude Code's own project-slug
   convention, e.g. `/Users/jane.doe/.claude` → `-Users-jane-doe--claude`
   (double dash from the adjacent `/` and `.`). The full #799 drift story
   lives in the `_memory_dir.py` module docstring.
3. neither resolves → exit 0 silently (no fallback attempt, no error)

Five exit-0 fail-safe paths:
- python3 missing (shell wrapper guard)
- malformed JSON stdin
- non-Bash tool
- empty command
- memory directory missing or unreadable

### YAML parser limits

Pure-regex parser, no PyYAML dependency. Supported shapes: flat scalar
`hookable`, flat single-line list `hookKeywords` (e.g. `[a, b, "c d"]`),
optional `description`. Multi-line / flow-mapping / anchored YAML forms are
NOT supported — any parse error skips that memory, never the hook.

### Tests

```bash
bash tests/hooks/advisory-nudge/test_memory_hint.sh
```

Covers 36 cases: hit/silent core paths, frontmatter gates, noise cap, mtime
ordering, discovery fail-safes, malformed inputs, AC-21 (no description),
AC-22 (scalar rejection), AC-23 (case sensitivity), and (35) the
`resolve_memory_dir()` fallback-path per-character slugification fix
(issue #799).
