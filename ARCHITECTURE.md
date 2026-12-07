# Architecture

The component graph of praxis — how skills, hooks, providers, and platform
manifests relate. Values come from [`ETHOS.md`](ETHOS.md); implementation
mechanisms come from [`DESIGN.md`](DESIGN.md). This file describes the
*wiring*.

## Architectural shape

Four architectural patterns, one per layer — a reading map for the sections
below.

- **Microkernel (plugin) core.** A small shared kernel (`hooks/_lib/` — the
  fail-open runtime, the dispatcher, and shared helpers) hosts the hook suite
  and the skills as independent plugins. Extending praxis at the kernel level
  means adding one hook directory plus one manifest entry
  ([`CONTRIBUTING.md`](CONTRIBUTING.md) walks the full checklist); the kernel
  only executes, isolates, and aggregates. Counts live in
  [`README.md` → Hooks](README.md#hooks) and the generated
  [Hook Operating Matrix](docs/hook-operating-matrix.md), not here.
- **Interceptor chain, most-restrictive-wins.** Hooks intercept the host's
  lifecycle (PreToolUse → PostToolUse / PostToolUseFailure → Stop /
  SubagentStop, plus UserPromptSubmit and SessionStart). Unlike a classic
  chain-of-responsibility, every member runs
  and decisions aggregate `deny > ask > allow`
  ([§Single-process dispatch](#single-process-dispatch-adr-0002)), with each
  member fail-open isolated.
- **Ports-and-adapters packaging.** The runtime core (`skills/`, `hooks/`,
  `scripts/`) knows nothing about platforms; per-platform artifacts are
  build-time adapters generated from `manifests/`
  ([§Multi-Platform Packaging](#multi-platform-packaging)). Adding a platform
  is one manifest file, one entry in the schema's `hosts` enum, and one
  build run.
- **Declared state + drift gate.** Generated artifacts are committed, and
  `scripts/check-plugin-manifests.py` invariants enforce manifest ↔ output
  parity in CI — the same reconciliation model infrastructure-as-code uses.

The structure is self-similar: to its hosts praxis is a plugin; inside, it is
a microkernel made of plugins.

## Provider Routing

Skills that dispatch external CLI workers (`cmux-delegate`) can route tasks to multiple AI providers. When only `claude` is installed, the system behaves exactly as before — no errors, no degradation. The one exception is the jev pick below: with a TypeSafe key present it can choose `opus` or `haiku` where the default was `sonnet`, and a `codex` / `gemini` pick falls back to `claude:sonnet` as before.

### Provider CLI Spec

| Provider | Non-interactive command | Output format | Stdin prompt | Write access |
| ---------- | ---------------------- | --------------- | ------------- | ------------- |
| `claude` | `cat $F \| claude --model {m} --output-format stream-json --permission-mode auto` | stream-json (JSONL) | `cat file \| claude` | Full |
| `codex` | `cat $F \| codex exec {m:+-m m} -o $RESULT_FILE` | stdout verbose logs + last message isolated in `$RESULT_FILE` (preferred); `--json` JSONL also supported | `cat file \| codex exec` | Sandbox-restricted — explicit fallback required |
| `gemini` | `gemini -p "$(cat $F)" --approval-mode yolo {m:+-m m}` | stream-json (`-o stream-json`) | via `-p` flag | Full |

There is no completion sentinel in this repository. The line documenting
`; echo '===WORKER_DONE===' >> $LOG` as a shared convention has been removed (#1054):
`grep -rn WORKER_DONE` found that sentence and nothing else — no caller ever appended
it and no consumer ever waited on it. It also cannot hold for `cmux-delegate`, whose
claude worker stays interactive and does not exit after the task. That skill is
fire-and-forget: nothing reports completion back to the delegator, and the user
reads the result in the worker's own cmux tab.

The `claude` row's stdin column carries a precondition the command does not state.
`claude --help` says the workspace trust dialog is skipped "via `-p`, or when
stdout is not a TTY", and that dialog reads stdin — so a caller that runs the row's
command with stdout inherited from a terminal, in a directory the user has never
trusted, has a dialog and a piped prompt competing for the same stream. Neither
exemption is supplied by the row itself. Using the stdin column obliges the caller
to supply one: redirect stdout, or add `-p`.

**`cmux-delegate` does not use the stdin column** (#1054). Its worker has to stay an
ordinary session — a live TTY on both descriptors — so it passes the prompt as argv
instead: `claude --model {m} "$(cat $F)"`. Command substitution inside double quotes
is not re-expanded by the shell, so this is exactly as safe as the pipe for `$`,
backticks, and braces, while leaving fd 0 on the terminal. A piped stdin closes when
`cat` exits, and the worker then has no channel to answer a permission prompt or a
trust dialog on — measured: it prints "Awaiting your confirmation" and exits 0. The
precondition above is moot for that caller, because a human can answer the dialog.
The stdin column stays correct for genuinely non-interactive callers, which must
still supply one of the two exemptions.

### Model Notation

Unified `--model` flag across all skills: `<provider>:<model>` or bare model name.

| Notation | Resolves to | CLI command |
| ---------- | ------------- | ------------- |
| `fable`, `opus`, `sonnet`, `haiku` | `claude:{name}` | `claude --model {name}` |
| `claude` | Claude default model | `claude` |
| `claude:opus` | Claude Opus | `claude --model opus` |
| `claude:opus:low`, `opus:low` | Claude Opus at an explicit effort | `claude --model opus --effort low` |
| `claude::high`, `opus::low`, `opus:` | Malformed (doubled or stray colon) | abort `invalid claude model` — there is no "default model at an effort" form |
| `codex` | Codex, terra at medium effort | `codex exec -m gpt-5.6-terra -c model_reasoning_effort=medium` |
| `codex:gpt-5.6-sol` | A listed Codex model at its table effort | `codex exec -m gpt-5.6-sol -c model_reasoning_effort=high` |
| `codex:gpt-5.6-sol:xhigh` | A Codex model at an explicit effort | `codex exec -m gpt-5.6-sol -c model_reasoning_effort=xhigh` |
| `codex:<other>` | An unlisted Codex model | `codex exec -m <other>` (config default effort) |
| `gemini` | Gemini default model | `gemini` |
| `gemini:flash` | Gemini Flash | `gemini -m flash` |

Bare names (`fable`, `opus`, `sonnet`, `haiku`) always resolve to Claude — full backward compatibility.

Claude effort (#1499) is passed only when named, and must be one of `low`,
`medium`, `high`, `xhigh`, `max` — anything else aborts, because
`claude --effort <bad>` only warns and runs at the default. Unlike codex there
is no per-tier default table. The
[Opus 5.5 prompting guide → Calibrate effort](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-opus-5-5#calibrate-effort)
says "Effort level names don't correspond to the same amount of thinking
across models" and advises choosing a level per model by testing several
against your own evals rather than carrying one over, so none is baked in:
with no effort named, the model's own default applies (`medium` on Opus 5.5,
`high` on Opus 5). The same section says to "Reserve `xhigh` and `max` for
work where you've measured a quality gain." A jev pick is a bare tier and
never carries an effort.

The claude model is single-quoted in the wrapper (`--model 'opus[1m]'`), so a
`[1m]` suffix cannot glob against files in the cwd.

### Task-Type Routing

Two-phase routing: task keywords select the provider, then complexity selects the model.

**Phase 1 — Task type to provider:**

| Task pattern | Provider | Rationale |
| ------------- | ---------- | ----------- |
| implement, fix, refactor, code generation | `codex` | Code-centric, fast execution |
| search, analyze, summarize, large context | `gemini` | Large context window, search integration |
| review, design, architecture, security, debug | `claude` | Reasoning depth, nuanced judgment |
| Default (unmatched) | `claude` | Safe default |

**Phase 2 — Complexity to model (claude only; codex and gemini use fixed defaults):**

| Provider | Low | Medium | High |
| ---------- | ----- | -------- | ------ |
| `claude` | haiku | sonnet | opus |
| `codex` | terra, medium | terra, medium | terra, medium, or explicit |
| `gemini` | (default) | (default) | (default or explicit) |

codex does not scale with complexity on its own. A jev difficulty question
tried in #1483 found no signal in task titles that separated the levels, so
codex runs one fixed default and the user raises it explicitly
(`codex:gpt-5.6-sol`, `codex:gpt-5.6-sol:xhigh`). The effort each listed
model gets is `luna` low, `terra` medium, `sol` high.

**jev pick (issue #1481):** when `--model` is omitted, `cmux-delegate` first
asks TypeSafe's System One model through `skills/cmux-delegate/jev-route.py`.
Four yes/no questions (deep design, corpus analysis, spec-driven code,
mechanical) are averaged over three samples and read in that order. A mean
within 0.10 of 0.5, a missing sample, no key, or `PRAXIS_SKIP_JEV_ROUTING=1`
returns `fallback`, and each mode keeps its pre-jev default: a single
delegation uses `sonnet`, and distribute mode applies the phases above. On a
30-task hand-labelled fixture this matched 13 labels against 9 for both the
keyword table and constant `sonnet`.

### Fallback Policy

1. **Pre-flight**: `command -v <cli>` before dispatch. If missing → fall back to `claude:sonnet` with warning.
2. **Runtime**: Worker failure → re-dispatch with `claude` as fallback provider.
3. **Graceful**: If only `claude` is installed, all routing resolves to claude. Original behavior preserved.

> **codex write detection**: After a codex worker completes, run `git status` to verify files were actually written. An empty diff after a code-generation task is a strong signal of sandbox write failure — trigger a claude fallback re-dispatch immediately.
> <!-- TODO: automate re-dispatch on empty git diff -->

### Provider Resolution Logic

Skills parse `--model` using this algorithm:

```
input = "--model" value

if input matches /^(codex|gemini)(?::(.+))?$/:
  provider = match[1]           # "codex" or "gemini"
  sub_model = match[2] || ""    # "" or "gpt-5.6-sol:xhigh" or "flash" (first colon stripped)
elif input matches /^(fable|opus|sonnet|haiku)(?::[A-Za-z]+)?$/:
  provider = "claude"
  sub_model = input             # "opus" or "opus:low"
elif input matches /^claude(?::(.+))?$/:
  provider = "claude"
  sub_model = match[1] || ""
else:
  provider = "claude"
  sub_model = input

effort = ""
if provider == "codex":
  sub_model, _, effort = sub_model.partition(":")
  sub_model = sub_model || "gpt-5.6-terra"
  effort = effort || {"gpt-5.6-luna": "low", "gpt-5.6-terra": "medium", "gpt-5.6-sol": "high"}.get(sub_model, "")
  # both are interpolated into a shell command, so anything outside
  # /^[A-Za-z0-9._-]+$/ is rejected rather than quoted
elif provider == "claude":
  # a doubled colon after the provider (`claude::high`, `claude::`) is a
  # likely typo of `claude:opus:high`: abort before the effort split
  if sub_model starts with ":": abort "invalid claude model"
  # only an alphabetic tail after the last colon is an effort
  # (Bedrock `…-v1:0` and ARNs ending `…/<id>` pass through)
  if sub_model matches /^(.*):([A-Za-z]+)$/: sub_model, effort = match[1], match[2]
  # no default: nothing is passed unless named
  if sub_model ends with ":" or sub_model matches /^(fable|opus|sonnet|haiku):/: abort "invalid claude model"
  # the model is single-quoted in the wrapper, so it must hold no `'` or shell metacharacter
  if sub_model does not match /^[A-Za-z0-9._:@\/\[\]-]*$/: abort "invalid claude model"
  if effort and effort not in ["low", "medium", "high", "xhigh", "max"]: abort "invalid claude effort"
```

## Hook index

The per-hook list is not maintained here. Two documents carry it:

- [`docs/hook/INDEX.md`](docs/hook/INDEX.md) — the hand-maintained index,
  grouped by role (`preflight-gate` / `advisory-nudge` / `postuse-correction`
  / `completion-verify`), linking each hook to its `hooks/<role>/<name>/spec.md`.
  `scripts/check-plugin-manifests.py` (Rule 7) fails when a manifest hook is
  missing from it.
- [`docs/hook-operating-matrix.md`](docs/hook-operating-matrix.md) — the
  operating surface generated from `hooks/manifest.json` by
  `scripts/build-plugin-manifests.py`: role, events, host filter, strict /
  bypass knobs, and the external commands each hook may run.

The spec is the source of truth for what a hook blocks, passes, and how it
fails open; the matrix is the source of truth for how it is registered.

### Single-process dispatch (ADR-0002)

Every `Bash` tool call fires the whole `PreToolUse(Bash)` hook group. Under the
per-hook model each member is a `.sh` wrapper that `exec python3 .../impl.py`, so
one `Bash` call cold-started ~33 python3 interpreters — ~99% of the latency is
interpreter startup, not hook logic. ADR-0002 collapses that group into **one**
python3 process.

- **Declaration.** `hooks/manifest.json` carries a `dispatch_groups` array of
  `{event, matcher}` pairs. Six groups are collapsed today: `(PreToolUse,
  Bash)` — the hooks whose manifest `matcher` is exactly `Bash` (count asserted
  by `tests/hooks/_lib/test_dispatch.py::test_group_members_count_and_roles` —
  keep in sync when adding/removing an exact-`Bash` hook) — plus, since #1168,
  `(PreToolUse, Edit|Write)`, `(PreToolUse, Edit|NotebookEdit|Write)`, and
  `(PreToolUse, Bash|Edit|Write)` (secret-print-redaction-advisory,
  block-personal-asset-leak, external-api-literal-trigger), since #1239
  `(PostToolUse, Bash)` (anchor-comment-gate, push-remote-ref-verify,
  pr-thread-resolve-advisory, bypass-telemetry), and since #1281 `(Stop)` —
  the matcher-less group of the twelve stdin-only Stop gates, declared as
  `{"event": "Stop"}` and rendered with the `-` matcher sentinel;
  `strike-counter stop` stays a standalone node beside it because it reads
  its mode from argv (the #1199 `args` rule). A hook that fires on `Bash`
  and on other tools registers its `Bash` leg as a separate exact-`Bash`
  entry so it joins the group, and keeps its other matcher as its own
  standalone node (fan-out-scope-gate `Agent`, memory-hint
  `AskUserQuestion|Edit|NotebookEdit|Write`, approval-premise-reread-gate
  `mcp__.*`); memory-hint's `Bash` leg is declared first in that roster so
  its hint still precedes a deny (see its spec). Groups are keyed
  by the FULL matcher string, so a multi-tool group never merges into the
  exact-`Bash` group — each matcher set runs exactly the members that declare
  it, on exactly the tools it names. The `Edit|Write` and
  `Edit|NotebookEdit|Write` groups are deliberately separate for the same
  reason: folding an `Edit|Write` hook into the NotebookEdit group would make
  it fire on NotebookEdit calls its matcher never covered. Matchers are
  spelled in canonical (alphabetically sorted) token order so identical
  matcher sets share one literal string and can coalesce — enforced by
  `check-plugin-manifests.py` Rule 21. `memory-hint`'s remaining
  `AskUserQuestion|Edit|NotebookEdit|Write` leg keeps its standalone wrapper
  only because it is the sole hook on that matcher — a one-member group
  spawns the same single process a wrapper does, so grouping it buys nothing
  until a second hook shares the matcher.
- **Build path.** For each platform, `build-plugin-manifests.py`
  (`filter_hooks_for_host`) emits, after host filtering, exactly **one** dispatcher
  node per group — `${CLAUDE_PLUGIN_ROOT}/hooks/_dispatch.sh <event> <matcher>
  <host>` — instead of one node per member. The platform `host_id` is baked into
  the command so the runtime applies the same `hosts` filter. The node `timeout`
  is the max of member timeouts (members run sequentially in one process, so the
  budget matches the slowest member's per-process budget, not the sum).
  A member declaring `mode.if` (a permission-rule pattern the **host** evaluates
  before spawning anything) gets its own node, carrying that pattern as the node's
  `if` field and as a fourth command argument, with a budget over its own members
  only — so a non-matching tool call costs no process at all. No member declares
  one yet, so today every group still emits the single unfiltered node.
  [ADR-0002 §6a](docs/adr/0002-hook-dispatch-consolidation.md) (issue #1335).
- **Runtime path.** `hooks/_lib/_dispatch.py` reads the payload from stdin once,
  resolves the ordered member list for `(event, matcher)` from the manifest
  (host-filtered to match the build), imports each member's `impl.py`
  in-process — the `if __name__ == "__main__"` guard means importing does **not**
  run `main()` — re-points `sys.stdin` at a fresh copy of the payload per member,
  and runs each member's `main()` through the existing `_hook_runtime.fail_open`
  decorator. Member `impl.py` files are unmodified; the dispatcher adapts around
  them. A `body: impl.sh` member (the Stop group's completion-verify) has no
  `main()` to import: `run_one` execs it as a
  subprocess with the payload on stdin and the member deadline as its timeout,
  with the child's own `record_fire.sh` arming switched off so the group's
  ledger record is the only one (#1281). Members that read the current turn
  share one transcript parse per group run (`_transcript.enable_turn_memo`).
- **Aggregation (most-restrictive wins).** Decisions are classified
  role-agnostically by exit code / `permissionDecision` marker: any member
  `deny` (exit 2 or `"permissionDecision": "deny"`) → propagate `deny`; else any
  `ask` → propagate `ask`; else allow. Every member's stderr (advisory nudges and
  deny reasons alike) is always forwarded. Role-agnostic detection is deliberate —
  some `advisory-nudge` hooks emit `ask`/`deny` under strict modes, so a role-gated
  split would silently drop their gate decisions. On `Stop`, blocking is carried
  by a top-level `{"decision": "block"}` JSON instead of the exit code: every
  blocking member's reason is merged into one block (#1169), and every advisory
  member's top-level `systemMessage` is merged the same way and rides on the
  block object when a sibling blocks (#1281).
- **Fail-open** ([`ETHOS.md`](ETHOS.md)). Each member runs under `fail_open`, and
  the dispatcher's own `main()` swallows exceptions to a `0` (allow), so a crash
  in one `impl.py` cannot block the tool call or abort the other members —
  restoring the isolation process separation gave for free. Import-time failures
  are forwarded to stderr (visible, not silent) before failing open.
- **Guard.** `scripts/check-plugin-manifests.py` Rule 14 ties the build and
  runtime paths together: for every `dispatch_groups` pair, per platform, the
  committed `hooks.json` must hold exactly one dispatcher node (no leaked member
  node, no second node, correct host args), and `_dispatch.group_members` must
  resolve the same member set the build collapsed, with every `impl.py` present
  on disk. A future manifest or schema edit that breaks the collapse fails CI.

**Measured latency** (`/usr/bin/time -p`, warm caches, no-op `ls -la` payload, 33
members at measurement time, claude host — historical benchmark run, not
resynced to the current member count on every hook addition):

| Path | Wall-clock |
| ------ | ----------- |
| Single-process dispatcher (wired runtime path) | **~0.13s** |
| Reconstructed per-process model (33 wrappers, spawned in parallel) | ~0.46s |

The dispatcher's measured ~0.13s matches the ADR-0002 §1.2 prototype estimate.
The per-process baseline above is the parallel wrapper-spawn cost on the same
bench; the ADR §1.1 figure of 1.87s was measured inside a live, CPU-saturated
Claude Code session (35 hooks) and reflects a harsher orchestration context.
Either way, the cost-growth shape is what changed: each hook added to the group
now costs one in-process `main()` call (~ms) instead of one more cold-started
process on every `Bash` call.

## Multi-Platform Packaging

Runtime source (`skills/`, `hooks/`, `scripts/`) is shared. Platform-specific
packaging is *generated* from canonical metadata, not hand-edited:

- `manifests/plugin.base.json` — shared metadata (name, description, author,
  repository, homepage, category, keywords). `VERSION` is the authoritative
  version string.
- `manifests/platforms/{claude,codex,cursor}.json` — per-platform output list.
- `manifests/platforms/gemini.json` - the Gemini CLI extension. Skills only:
  Gemini discovers `skills/` from the extension root on its own, and no
  Gemini-format `hooks/hooks.json` is emitted, so no hook runs there.
- `manifests/platforms/hermes.json` — the Hermes Agent host. It declares no
  outputs: Hermes reads hooks from its own `config.yaml`, which
  `plugins/hermes/bridge.py --print-config` prints for the running clone (see
  [Hermes Agent adapter](#hermes-agent-adapter)).
- `manifests/platforms/agent-plugins.json` — not a host, a *format*: the
  vendor-neutral [Agent Plugins](https://agent-plugins.org/) 1.0.0 manifest.
- `scripts/build-plugin-manifests.py` — regenerate every artifact. Idempotent.
- `scripts/check-plugin-manifests.py` — CI drift gate. Verifies generated
  files match the source and that the Codex adapter shell's symlinks
  (`plugins/praxis/{skills,hooks,scripts}`) point at the repo root.

Platform manifests support two optional top-level fields:
- `excluded_hooks` — hook script names (without `.sh`) to omit when generating
  `filtered-hooks` outputs. Also serves as compatibility documentation.
- `excluded_skills` — reserved for future per-platform skill filtering.

### Why `plugin.json` declares no `dependencies`

Claude Code plugins can list other plugins in a `plugin.json` `dependencies`
array (`name@marketplace`, with `~` / `^` / `>=` / `=` version ranges). praxis
does not, by decision (#1332, plugin-dependencies reference read 2026-09-06):

- A declared dependency is installed with the plugin and, when it is missing
  or disabled, the dependent plugin is switched off with
  `dependency-unsatisfied`. There is no optional-dependency form — nothing
  that says "more features when present, still works when absent".
- Removing a plugin that another enabled plugin depends on fails outright, so
  declaring oh-my-claudecode would block a user from uninstalling it.
- Cross-marketplace dependencies need the root marketplace's
  `allowCrossMarketplaceDependenciesOn`, which praxis does not control on the
  user's side.

The Standalone tier (the strike skills) must work
with none of oh-my-claudecode, cmux, or the codex plugin installed, so a hard
dependency would break the tier model. What praxis carries instead is
declarative: the per-hook `requires` field in `hooks/manifest.json` (#1158),
mirrored by each spec's `Requires:` line (check Rule 20) and by the README's
[Hook dependencies](README.md#hook-dependencies) table (check Rule 27). Runtime
behaviour is unchanged either way — the affected hooks already fail open.

Generated (committed) outputs:

| Path | Consumer |
| ------ | ---------- |
| `.claude-plugin/plugin.json` | Claude plugin root |
| `.claude-plugin/marketplace.json` | Claude marketplace catalog |
| `.agents/plugins/marketplace.json` | Codex marketplace root |
| `plugins/praxis/.codex-plugin/plugin.json` | Codex plugin root |
| `plugins/praxis/{skills,hooks,scripts}` | Symlinks into repo-root runtime |
| `.cursor-plugin/plugin.json` | Cursor IDE plugin root |
| `.cursor-plugin/hooks/hooks.json` | Cursor-compatible hooks (filtered) |
| `gemini-extension.json` | Gemini CLI extension root (`gemini extensions install`) |
| `plugin.json` | Agent Plugins 1.0.0 portable manifest |

### Hermes Agent adapter

Hermes Agent runs shell hooks declared in its `config.yaml`: it pipes one JSON
payload on stdin and reads one JSON object from stdout, in its own event names
and tool names. `plugins/hermes/bridge.py` is that hook. It translates the
payload to Claude Code's shape (`hooks/_lib/_hermes.py`), runs every matching
manifest group through `_dispatch.run_group` with `host="hermes"`, and turns
the group's decision back into a Hermes response. Which hooks run is the
manifest's `hosts` field, the same filter the other platforms use.

| Hermes event | praxis event | Response |
| --- | --- | --- |
| `pre_tool_call` | `PreToolUse` | deny → `block`, ask → `block` self-check for the agent (`approve`, human approval, only for `HUMAN_APPROVAL_HOOKS`), Bash `updatedInput` → `modify`, additionalContext → `context` |
| `pre_llm_call` | `UserPromptSubmit` | `context`, appended to the user message |

| Hermes tool | Claude tool |
| --- | --- |
| `terminal` | `Bash` |
| `write_file` / `patch` / `read_file` | `Write` / `Edit` / `Read` |
| `clarify` | `AskUserQuestion` (`choices` → `options[].label`) |
| `delegate_task` (spawn) | one `Agent` call per task (`tasks` as a list or a JSON string; a legacy top-level `goal` is one task; none when a task is not an object or has no goal, as Hermes rejects the call) |
| `skill_view` (no `file_path`) | `Skill` |
| `mcp__*` | unchanged |

A `patch` call in V4A mode (`mode: "patch"`) names its files in
`*** Update/Add/Delete/Move File:` headers. It is parsed with Hermes's own
header grammar: each hunk of an update becomes an `Edit` of its lines, an added
file a `Write` of its lines, and a deleted file, or both paths of a move, an
`Edit` with empty strings. A patch Hermes rejects as a parse error becomes no
call.

**Transcript.** Hermes keeps each session's messages in `state.db` and writes
the assistant message carrying a tool call before the call runs. On every call
the bridge syncs a Claude-shaped JSONL under
`~/.praxis/cache/hermes-transcripts/` with the session's active rows (rows
Hermes later deactivates drop out) and passes it as `transcript_path`, so a
gate that reads the text written just before the call (the merge-briefing
gate) works the same way. The sync appends only the rows added since the
last call while every earlier row is unchanged, so the file is append-only
and the gates' resumable scan cursors carry over between calls; a
deactivated or rewritten row rebuilds the whole file under a new inode.
Files untouched for `PRAXIS_CACHE_TTL_DAYS` are swept once a day. A prompt the user typed while a turn runs is
written at once with `display_metadata._queued_prompt` set; it is skipped
until Hermes delivers it, because the model has not seen it yet. A user row
Hermes wrote itself (`display_kind` `process_complete`,
`async_delegation_complete`, or `internal_notification`: a background process
or subagent finishing) gets `origin.kind` set to that kind, the field Claude
Code puts on its own notifications, so the gates skip it as a human message
on both hosts; `steer`, the user's out-of-band message, stays human. Content
Hermes stored as a parts list (a message with an image, saved as `\x00json:`
plus JSON) is reduced to its text parts, in the transcript and in
`pre_llm_call`'s `user_message`; content with no text part (an image-only
message) stays as its JSON, so it is never read as an empty message. A slash-skill
invocation, which Hermes stores as one row (activation header, skill body, the
user's instruction), is split into two user entries: the expanded body as an
`isMeta` entry, then the instruction (or the bare `/<skill>`) as plain text.
Claude Code also marks the body `isMeta`, so gates that skip injected entries
read the same message on both hosts. It differs in two ways: it writes the
typed command first, wrapped in `<command-name>` / `<command-args>` tags, and
the body after it. A gate reading the last user entry without skipping
`isMeta` therefore gets the instruction under Hermes and the skill body under
Claude Code. A `clarify`
answer is written as Claude's `"<question>"="<answer>"` result text, and any
other tool result whose JSON carries a truthy `error` (a gate block) or a
non-zero `exit_code` is marked `is_error`, as Claude Code marks a failed or
denied call. The JSON is the tool's own envelope at the start of the row:
notes Hermes appends after a blank line (a subdirectory's context file, LSP
diagnostics, a tool-loop warning) do not hide it. `state.db` is Hermes-internal; an
unreadable or changed schema leaves the transcript empty, which the
transcript-reading gates already treat as fail-open. Any other error while
building it does the same, so the gates that do not read it still run.

**Working directory.** The payload's `cwd` is Hermes's process directory (the
install root under the gateway), but a `terminal` call without `workdir` runs
in the directory the session last moved to. The bridge runs the gates in
`workdir`, else the last `"cwd"` a `terminal` result of the session echoed
(Hermes echoes it when a command changes directory and never records it for a
`workdir` call; every row counts, since Hermes keeps the record across
compaction), else `TERMINAL_CWD`, else the payload's `cwd`. A path that is not
a local directory is skipped, and when `TERMINAL_ENV` is not `local` (docker,
ssh, …) only the payload's `cwd` is used, since the other two name a directory
inside the sandbox. A restarted Hermes process forgets the session's moves; the
bridge still reads the last one from `state.db`.

**Asks.** A praxis `ask` tells the agent to stop and re-check the call; it is
not a question for the human. The dispatcher emits only the first ask of a
group, so the bridge collects every gate that asked through
`run_group(asked_by=...)` and splits them. Asks from gates outside
`HUMAN_APPROVAL_HOOKS` (`hooks/_lib/_hermes.py`: `merge-gate` (approval check),
`fan-out-scope-gate`) block the call and return each gate's checklist to the
agent as a `[praxis self-check]` message. The bridge records the call (tool +
arguments) per session under `~/.praxis/cache/hermes-self-check/`, under
`state_lock`; when the agent re-issues the same call within an hour, the
record is consumed and the call goes on. A changed call is checked again.
When a consent gate asked too, the re-issued call then goes to the human with
only the consent asks.

**Approval.** Only asks from `HUMAN_APPROVAL_HOOKS` become a Hermes approval.
Hermes remembers an "always" answer by the response's `rule_key`. Gates in
`GROUPED_APPROVAL_HOOKS` are keyed by gate plus the bracketed category tags in
the reason (`praxis:side-effect-scan[git-push]`); if any other gate asked, the
key hashes the reasons with the tool call's arguments and never repeats, so an
"always" there covers only the same call.

**Host approval.** A human may answer a merge question in the host's own
channel, which reaches the session only as a row the host wrote, not as the
user's reply. A host that can verify such an answer sets
`PRAXIS_MERGE_APPROVAL_PROVIDER` in the hook command's environment; the two
merge gates then ask that executable about a merge they would otherwise stop,
and release it when the answer matches the merge and its briefing. This is a
host extension point on every platform, not a Hermes feature; contract in
`hooks/preflight-gate/merge-gate/spec.md` → *Check: briefing* → *Host
approval provider*. Unset, nothing changes.

**Install.** `plugins/hermes/bridge.py --print-config` prints the `hooks:`
entries with this clone's path; merge them into Hermes's `config.yaml`. The
`pre_tool_call` matcher is built from the manifest: it lists only the Hermes
tools whose Claude counterpart has a `PreToolUse` hook that runs on `hermes`
(today `read_file` and `skill_view` have none). Adding such a hook for a new
tool therefore needs the printed entry merged again. The
`pre_tool_call` entry is `fail_closed: true` with a 25 s timeout, under
Hermes's 30 s `plugins.hook_callback_timeout`, past which the plugin layer
blocks the call anyway.

**What does not carry over** (Hermes behaviour, read in its source):

- `Stop` / `SubagentStop` hooks have no Hermes event that fires on every turn.
  `pre_verify` is the nearest and fires only on turns that edited files.
- `pre_tool_call` responses carrying only `context` are discarded, so
  PreToolUse advisories do not reach the model under Hermes. The bridge still
  emits them.
- `post_tool_call` and `on_session_start` ignore hook output, so `PostToolUse`
  and `SessionStart` hooks are not bridged.
- The bridge sees Hermes tool calls only. A command spawned by a script the
  agent runs (a `subprocess` call inside `execute_code`) passes no gate, so
  such scripts suit read-only bulk reads; route every write through
  `terminal` so the gates see it.
- Hooks whose premise is Claude Code's Bash tool are excluded with `hosts`:
  `zsh-dialect-advisory` (Hermes's foreground `terminal` runs bash) and the
  two 120 s foreground-ceiling hooks (Hermes defaults to 180 s, up to 600 s).
  A background `terminal` call runs under the user's login `$SHELL` with
  `-lic` (zsh on a default macOS install), so the zsh exclusion leaves
  background calls unchecked.

### Agent Plugins portable manifest

The spec locates a plugin's manifest at `plugin.json` in the **plugin root**,
so which hosts this file reaches is decided entirely by where each host thinks
praxis's plugin root is. praxis has two:

| Plugin root | Hosts | Sees the root `plugin.json` |
| ------------- | ------- | ----------------------------- |
| repo root | Claude (`marketplace.json` source `./`), Cursor, spec-only clients | yes |
| `plugins/praxis/` | Codex (`marketplace.json` source `./plugins/praxis`) | **no** |

**Codex is deliberately out of scope here.** Its plugin root is nested, so it
never looks at the repo-root file; covering Codex needs a second output at
`plugins/praxis/plugin.json` and is tracked separately. Do not describe this
manifest as Codex support.

What the covered hosts do with it differs, and only one of them acts on it
today:

- **Claude** ignores it — its docs never mention the standard and it reads
  `.claude-plugin/plugin.json`.
- **Cursor** supports the standard alongside its own format and picks between
  them by inspecting the manifest. Which one wins when both are present is
  undocumented and unverified; if the portable manifest wins, `.cursor-plugin/`
  hooks would stop loading. Verify against a real Cursor install before
  relying on either outcome.
- **Spec-only clients** (ChatGPT, Copilot, VS Code, Kiro) are the intended
  consumers — this file is the only thing praxis ships that they could read.
  No install of any of them has been observed loading it, so treat the
  coverage as designed-for, not demonstrated.

Two constraints hold the manifest together, both gated by
check-plugin-manifests Rule 26 because neither is visible to the byte-identity
drift check:

- **`$schema` is pinned to 1.0.0** — the only published spec version (1.1.0 is
  a working draft). Clients find this file by path and read `$schema` only to
  pick which local validation rules to apply, so an unsupported version is
  fatal on its own: "A missing or unsupported `$schema` rejects the plugin."
  The spec defines no fallback, so a newer pin does not defer to the host's
  own manifest — it just fails to load.
- **No host-specific keys** (`skills`, `hooks`, `mcpServers`, `apps`,
  `interface`). This one is praxis policy, not a spec requirement: conformant
  clients "report and ignore each unknown top-level field, then continue if
  the manifest is otherwise valid", which is exactly the problem — such a key
  would load clean and point at a location nothing reads. Component locations
  are fixed by the spec at `skills/` and `mcp.json`; host data belongs under
  `extensions.<namespace>`.

Spec quotes above are from
[loading and discovery](https://agent-plugins.org/client-implementers/loading-and-discovery).

The spec's portable component types are Agent Skills and MCP servers only —
hooks are explicitly outside v1 and the 1.1.0 draft. So this manifest carries
praxis's skills, not its hooks, and it replaces none of the host manifests
above.

**Do not edit generated files directly.** Change `manifests/*.json` (or
`VERSION`) and re-run the build script. Run `./scripts/check-plugin-manifests.py`
before committing if you touched any packaging surface.

Adding a new platform = one file at `manifests/platforms/<name>.json`, its
`host_id` added to the `hosts` enum in `hooks/manifest.schema.json`
(`tests/test_check_manifest_schema.py` asserts the enum equals the platform
set, so a missing entry fails CI), and one build run. No skill, hook, or
existing-platform changes required. Hooks without a `hosts` field ship to
every platform automatically; a hook with an explicit `hosts` list stays off
the new host until that list (and its `Supported hosts:` line) names it.
