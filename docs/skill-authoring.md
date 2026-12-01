# Skill authoring guide

## Overview

A new praxis skill needs a SKILL.md that the Claude Code plugin runtime can
parse and route correctly. Without a consistent structure, the runtime silently
misroutes or truncates the description, and contributors have to reverse-engineer
the pattern from the existing specs.

**Core principle:** one skill = one responsibility. If a skill needs a second
trigger phrase to describe a second job, split it into two skills.

## When to Use

- Creating a new praxis skill from scratch
- Reviewing an existing SKILL.md for structural compliance
- Onboarding a contributor who will add a skill

## Process

### Step 1: Copy the Template

```bash
cp skills/SKILL.md.tmpl skills/<skill-name>/SKILL.md
```

### Step 2: Fill in the Frontmatter

Replace every `<...>` placeholder. Do not leave any placeholder text in the
committed file.

```yaml
---
name: <skill-name>         # kebab-case; must match the directory name
description: >
  <One-line description of what the skill does.>
when_to_use: >
  Triggers on "<keyword1>", "<keyword2>", "<Korean-keyword>".
---
```

**Rules:**

- `name` must exactly match the directory name under `skills/`.
- `description` says what the skill does — concise, scannable, and with no
  trigger phrases in it.
- `when_to_use` holds the `Triggers on "..."` clause, plus any
  `Do NOT activate on "..."` exclusion. The runtime appends it to
  `description` in the skill listing
  (<https://code.claude.com/docs/en/skills.md>), so routing — the runtime's
  own listing match, any routing table a user keeps in their `CLAUDE.md`, and
  the roster in `docs/skills.md` — matches exact keywords from here;
  `check-plugin-manifests.py` Rule 13e fails on any drift between
  `when_to_use` and the roster row.
- **Hard budget: the folded `description` must stay ≤ 1,024 characters** (see
  [`RUNTIME_CONSTRAINTS.md` §5](../RUNTIME_CONSTRAINTS.md)). The runtime
  truncates longer descriptions; `when_to_use` shares the listing budget as
  its tail, so trimming description prose is still what protects the
  triggers. Trim prose, never triggers.
- The frontmatter `Triggers on "..."` clause is the **sole** source of trigger
  keywords. Do NOT duplicate them in an in-body `- Triggers:` bullet — that
  bullet was retired (#591) because the two copies drifted; frontmatter is the
  single source of truth.
- Use a multi-line `>` block for a description or clause longer than one
  line; use inline text for a short one (see `strikes/SKILL.md`).
- A `disable-model-invocation: true` skill is never routed by the model, so
  its `when_to_use` only tells the reader what the user types: `Use when the
  user types "/strikes"` is the form there, and `Triggers on` is not required.
- `scripts/check-plugin-manifests.py` Rule 30 fails on a `name` that differs
  from the directory, a trigger phrase in `description`, a missing
  `when_to_use` or `Triggers on` clause, a field over the length budget, and
  an `allowed-tools` entry that is bare `Bash` or a mutation.

**Optional runtime fields** (each documented at
<https://code.claude.com/docs/en/skills.md>; add one only when its condition
holds):

- `disable-model-invocation: true` — the skill runs only when the user types
  `/praxis:<name>`: the model never auto-loads it from `when_to_use`, and
  `Skill(...)` cannot reach it
  ([`RUNTIME_CONSTRAINTS.md` §2](../RUNTIME_CONSTRAINTS.md)). Use it for
  user-only commands — `strike`, `strikes`, and `reset-strikes` declare it.
  Never add it to a skill another skill chains into via `Skill(...)`
  (`worktree-merge-cleanup`, `codex-review-wrap`; issue #163).
- `allowed-tools` — tools the skill's steps may run without a permission
  prompt during the invoking turn. List only what the steps actually run, as
  specific `Bash(cmd *)` prefixes rather than bare `Bash`, and never a
  mutation (`gh pr merge`, `git push`, `gh issue create`) — those must keep
  prompting. `retrospect`, `codex-review-wrap`, and `merge-briefing` are the
  instances.
- `user-invocable: false` and `disallowed-tools` exist as well; no praxis
  skill uses them.

**If the skill wraps an external CLI, calls `AskUserQuestion`, or delegates to
another skill via `Skill(...)`,** add the runtime-verification fields after the
initial description fields:

```yaml
verified-against-runtime: true
runtime-verified-at: YYYY-MM-DD
runtime-verified-note: "<cli-name> <version> — one-line observed behavior"
```

### Step 3: Design Trigger Keywords

Trigger keywords are the phrases users type (or say) that route to this skill.
The runtime matches them against the skill listing — `description` with
`when_to_use` appended (see
[`RUNTIME_CONSTRAINTS.md` §5](../RUNTIME_CONSTRAINTS.md)); a user may
additionally keep a routing table in their own `CLAUDE.md`.

**Principles:**
- **Specific over generic.** "recover cmux" beats "recover" — the generic form
  collides with unrelated skills.
- **Cover the Korean variants.** If users will describe the task in Korean,
  add the Korean form. Example: "크래시 복구", "세션 살려야".
- **Cover the negation gap.** Phrases that look like a trigger but shouldn't be:
  "strike a balance", "strike that" → these must NOT match `strike`.
  Add exclusion notes to `when_to_use` when collisions are plausible.
- **3–6 keywords is the target range.** Fewer leaves gaps; more creates false
  positives. Rule 30 prints a warning outside the range and does not fail.

**Language policy — body vs literals.** Body prose (Overview, When to Use,
Process steps, tables) is written in English across the praxis corpus. Korean
belongs in exactly two places: trigger keywords in the frontmatter
`when_to_use` (the "Cover the Korean variants" principle above), and literal
strings the skill must match or emit verbatim — quoted user utterances, CLI/UI
output, and `AskUserQuestion` option labels. `merge-briefing` quoting the
progress signals `"계속"` / `"진행"` and `codex-review-wrap`'s `"취소"` option
label are the pattern: the literal stays in its source language because
translating it would change what the skill matches or displays. Do not write
section prose in Korean, and do not translate a literal into English.

### Step 4: Choose Sections

Every SKILL.md must include **Overview**, **When to Use**, and **Process**.
Rule 30 checks these three headings, a `Done when:` line in every
`### Step` section, and a `references/` split once `SKILL.md` passes 15 KiB.
Skills that predate a check are listed in its baseline in
`scripts/skill_authoring.py`; the check fails when a listed skill complies, so
fix a skill and drop it from the list in the same change. User-typed
`disable-model-invocation` skills are exempt from the section check.
Add the others when relevant:

| Section | Include when |
| --------- | ------------- |
| `## Overview` | Always |
| `## When to Use` | Always |
| `## The Iron Law` | Skill has non-negotiable invariants (recovery, destructive ops) |
| `## Process` | Always — numbered steps, one logical op per step |
| `## Error Handling` | Skill calls external CLIs, APIs, or cmux |
| `## Limitations` | Known gaps the user might hit |
| `## Architecture` | Multiple execution paths (modes, distribute variants) |

**Step granularity:** each step is one logical operation. Avoid "do A and also
B" in one step — split. Every step should leave the system in a coherent,
inspectable state.

**Completion criterion:** every step ends on a `Done when:` line — the
condition that tells the agent the step is finished. A step whose end the
agent cannot check invites premature completion: the steps still ahead pull
attention to *being done* before the work is. Grade the line on two properties:

- **Clarity** — can the agent tell done from not-done by looking? "Every
  changed file listed with its test" is checkable; "the change is understood"
  is not.
- **Demand** — does the wording force the whole job? "Every modified caller
  accounted for" drives the search that "list the callers" leaves optional.

The strongest criterion is both checkable and exhaustive. When a step still
gets rushed, sharpen its criterion first. Split the sequence so the later
steps are out of view only when the criterion is irreducibly fuzzy, and only
across a real context boundary (a subagent dispatch or a hand-off) — an inline
step leaves the later steps in context. (Adapted from mattpocock/skills
`writing-for-agents`, MIT.)

**Steps that need consent.** A skill never states that "the user approved"
an action: that is false for every other user. Write the step as "runs
without asking when the user's own instructions (`CLAUDE.md`, `AGENTS.md`, or
agent memory) record a standing approval, otherwise ask once". Purely local,
reversible steps (a worktree, a local branch, a scratch file) run without
asking.

#### Progressive disclosure: split large bodies into `references/`

When a skill's body grows past **~15KB**, stop growing the single file and
split it:

- **`SKILL.md` stays the spine** — frontmatter, Overview, When to Use, the
  decision flow (step list, execution order, gates that route between steps),
  and a one-paragraph summary per moved step.
- **`references/*.md` hold the per-step detail** — procedures, tables, worked
  examples, prompt templates. One file per coherent group of steps (2–6
  files), not one per heading.
- **Link at the point of use.** Every summary in the spine links the reference
  file that holds its full procedure, and the Overview carries a reference
  map, so the reader loads detail only when a step actually runs.
- **Move text, don't rewrite it.** A split is a refactor: normative rules keep
  their wording; fix only what the move breaks (heading levels, relative
  links). Every rule in the old body must survive in the spine or a reference.

Precedents: `retrospect` (#687) — an ~18KB spine over six reference files
(four stage references plus appendices and a report template) — and
`codex-review-wrap` (#1181), whose Step 5 detail lives in three
`references/step5-*.md` files. Note that
`scripts/check-plugin-manifests.py`'s runtime-metadata gate scans
`references/*.md` alongside `SKILL.md`, so moving an `AskUserQuestion` or
external-CLI surface into a reference file does not exempt the skill from the
verification-metadata requirement.

#### Splitting a large SKILL.md

1. **Land other pending edits to the same file first**, each in its own
   commit, then split. A split mixed with a rewrite in one diff hides which
   lines moved and which changed.
2. **Measure each section** (characters per heading, ignoring `#` inside
   code fences). Move failure tables, host-specific rows and long step
   bodies. Keep the decision flow, rules that always apply, each step's
   summary, and its `Done when:` line (Rule 30f reads it in the spine).
3. **Move sentences, do not rewrite them.** Moved relative links go one
   level deeper (`](../` becomes `](../../`, `](references/x)` becomes
   `](x)`). Rewrite an in-page anchor `](#a)` by where its heading ends up:
   it stays `](#a)` when the heading moves into the same reference file, and
   becomes `](../SKILL.md#a)` when the heading stays in the spine. A link
   whose heading moved to another reference file becomes `](other.md#a)`;
   the survival check below reports that line, so name it in the commit
   body. The only new text in the spine is step summaries, a reference map
   and the description.
4. **Prove nothing was dropped** before committing:
   [`scripts/skill-split-survival.py`](../scripts/skill-split-survival.py)
   `skills/<name> [<pre-split ref>]`, run from the repository root, checks
   that every non-blank line of the old SKILL.md appears in the new spine
   or a reference file, allowing the link rewrites above. Report its count
   in the commit body.
5. **Run the checks**: `scripts/check-plugin-manifests.py`; if the skill sits
   in `SPLIT_BASELINE` in `scripts/skill_authoring.py`, remove it in the same
   commit. Run markdownlint on the moved files and show that any remaining
   finding exists in the same file on `main`.
6. **One commit per skill** (`refactor(skills): split <name> body`), with
   sizes before and after and the list of moved files.

Pitfalls: a wrapped line that starts with `>` is a blockquote, which breaks
a code span placed there (MD038); re-wrap so another word starts the line.
Use a double-backtick span to hold a backtick, and leave no space at a
span's edge. Review bots read every moved line as new, so plan the review
budget for that.

### Step 5: Understand Host Differences

The same SKILL.md ships to every platform under `manifests/platforms/` that
lists `skills/` — Claude Code, Codex, and Cursor today. The Gemini CLI
extension (`gemini-extension.json`) gets the same files because Gemini
discovers `skills/` in the extension root on its own; it installs no praxis
hook. The table covers the
two hosts the `runtime-verified-note` entries in this repo were recorded on;
no skill carries a Cursor verification, so treat Cursor as unverified rather
than identical to either column. Hermes Agent reads the same files when a user
adds a praxis checkout to its skill directories; its column is read from
Hermes source, not from a `runtime-verified-note`:

| Aspect | Claude host | Codex host | Hermes host |
| -------- | ------------- | ------------ | ------------ |
| Invocation | `Skill("praxis:<name>")` or `/praxis:<name>` | `Skill("praxis:<name>")` | `skill_view("<name>")` or `/<name>` |
| Skill listing | `description` + `when_to_use` | not recorded | `description` only, cut to 60 characters at a word boundary |
| `{{ARGUMENTS}}` | Populated from the slash command argument string | Populated from Skill args | Not substituted; text after `/<name>` follows the body as the user's instruction |
| `Skill(...)` delegation | Supported for most skills | Supported for most skills | The agent loads the named skill with `skill_view` |
| `AskUserQuestion` | Supported, max 4 options | Supported, max 4 options | `clarify`, max 4 choices plus a free-text row |
| `Agent` subagent | Supported | not recorded | `delegate_task`, one task per `Agent` call |
| `Read` / `Grep` | Supported | not recorded | `read_file` (each line prefixed `N\|`) / `search_files` |
| `Bash` cwd | Resets between separate Bash calls | Same behavior | `terminal` keeps the last `cd` across calls |
| File `Write` | Supported | Sandbox-restricted; verify with `git status` after | `write_file` / `patch` |

Under Hermes, routing sees only the first words of `description`, so open it
with the action the skill performs. `CLAUDE_PLUGIN_ROOT` is unset there; see
[hermes-adapter-dev.md §8](hermes-adapter-dev.md#8-auditing-a-live-install).
Gemini CLI does not set `CLAUDE_PLUGIN_ROOT` either, so a body that runs a
bundled script through it (`strike`, `strikes`, `reset-strikes`,
`cmux-delegate`, `codex-review-wrap` Step 6) gets an empty prefix there.
On activation Gemini adds the skill's folder structure to the conversation
and grants read access to that directory (Gemini CLI `docs/cli/skills.md`);
resolve the script from the extension root above it.

**Critical cross-host constraint:** never call `Skill("codex:review")` from
inside any skill on either host — it declares `disable-model-invocation: true`
and always fails. Invoke the codex CLI binary directly via `Bash` instead,
mirroring the `codex-review-wrap` skill's Step 4 pattern.

**`Bash` cwd reset trap:** a `Bash` call does not persist `cd` across calls.
To change directory and run a command, chain them: `cd <path> && <command>`,
or pass `cwd` as part of the same Bash invocation. Never assume the previous
Bash call's directory is still active.

### Step 6: Respect Runtime Constraints

Read [`RUNTIME_CONSTRAINTS.md`](../RUNTIME_CONSTRAINTS.md) before finishing
the spec. The three constraints that bite most often:

| Constraint | What to do |
| ------------ | ----------- |
| `AskUserQuestion.options` max 4 items | Surface top 3 + "취소"; put the full list in the question body text |
| `Skill(...)` rejects `disable-model-invocation: true` skills | Use the binary directly (see Step 5) |
| `Bash` cwd resets between calls | Chain with `&&` or use absolute paths |

### Step 7: Verify Before Merging

Any skill that wraps an external CLI, calls `AskUserQuestion`, or delegates via
`Skill(...)` **must** complete a live round-trip before the PR is merged.

1. Invoke the skill in a real Claude Code session.
2. Confirm the trigger keywords route correctly.
3. Confirm `AskUserQuestion` renders with the expected options.
4. Add `verified-against-runtime: true` + `runtime-verified-at` to frontmatter.
5. Include a `verified:` line in the commit body (see CONTRIBUTING.md) —
   required for any commit that introduces or significantly revises a skill spec.

Skills that do not match any of the three conditions in CONTRIBUTING.md
"Rule: verify before publishing" may skip the live round-trip, but must still
have a reviewer read-through.

### Step 8: Register the Skill

1. Add the skill to the tables in `AGENTS.md` and `docs/skills.md`
   (`check-plugin-manifests.py` Rule 13 fails until both list it).
2. Run `./scripts/check-plugin-manifests.py` — new skill directories are
   picked up automatically by the build script, but the check confirms no
   packaging drift.

### Step 9: Open the PR

Follow the standard praxis PR workflow:
- Title: `feat(skill): <what the skill does>` (≤ 50 chars)
- Body in Korean (praxis repo convention; verify the target repo's CONTRIBUTING.md for cross-repo work); `Closes #<issue-number>`
- Include the `verified:` line in the commit body if Step 7 applies

## Weighing an outside rubric

An outside checklist or rubric is a list to find gaps against, not a set of
rules to adopt. Start from praxis's own written conventions and turn the
ones worth checking into rules; answer "does X follow the rubric?" in the
same order.

1. **List praxis's own conventions first**: for skills,
   this guide, `skills/SKILL.md.tmpl`, `RUNTIME_CONSTRAINTS.md` and
   `CONTRIBUTING.md`; for hooks, `DESIGN.md` and
   [hook-development.md](hook-development.md).
2. **Split them by enforcement**: already checked by CI (the rule list in the
   `scripts/check-plugin-manifests.py` docstring, the other
   `scripts/check-*.py`, the steps of `scripts/run-tests.sh`) or written
   only.
3. **Split the written-only ones into deterministic and judgement.** Run each
   deterministic one (regex, count, parse) over every current target and
   count violations per convention. Open each regex hit and drop false
   positives such as a literal inside a code example or a "never do X"
   sentence.
4. **Where there are violations, read the issue that set the convention**:
   when retrofitting existing targets was out of scope, keep the existing
   violations as a baseline that may only shrink (the shape of
   `EXPECTED_SKILLS` in Rule 12) and check new targets only. A convention the
   docs call a target range warns rather than fails.
5. **Score deterministic rules only.** Leave model judgement out, as the
   grading in `scripts/rule-ab-eval.py` does.
6. **Put a new `check-plugin-manifests.py` rule in its own stdlib-only
   module** (`scripts/<topic>.py`, pure functions) called once from
   `main()`. Test it on two layers: (a) a fixture with one violation per rule
   fails with that rule's ID alone; (b) wiring: load the checker with
   `importlib`, monkeypatch its skill list to the real list plus a violating
   fixture, and assert `main() == 1` and the diagnostic. Without (b) the tests
   stay green when `main()` never calls the rule; confirm (b) fails on a
   mutant that drops the rule's result.
7. **Frontmatter read with a line-anchored regex** misses a YAML block list
   that starts in column 0 (`allowed-tools:` followed by `- Bash`): use a
   lookahead such as `(?=^(?!-\s)\S|\Z)` and add that shape as a fixture
   from the start. Measure a folded (`>`) value after folding whitespace,
   with one fixture on each side of the limit.

## Failure Modes

| Failure | Cause | Fix |
| --------- | ------- | ----- |
| Skill not invoked by routing | Trigger keywords absent from the `when_to_use` `Triggers on` clause, or pushed past the listing budget by a long `description` | Put them in `when_to_use` and keep `description` to what the skill does |
| `Skill(...)` call fails silently | Target skill uses `disable-model-invocation: true` (both hosts) | Call the underlying binary directly |
| `AskUserQuestion` call rejected before tool runs | Options array > 4 items — JSON schema rejects the call | Truncate to 3 + "취소" |
| Codex worker produces empty `git diff` | Sandbox write restriction | Add `git status` check + claude fallback re-dispatch |
| Trigger collides with unrelated skill | Keyword too generic | Make the keyword more specific; add exclusion note |

## Examples

### Minimal skill (no external CLI)

Verbatim from [`skills/strikes/SKILL.md`](../skills/strikes/SKILL.md) — the
canonical short-inline-description instance. If the two drift, that file
wins; update this excerpt.

```markdown
---
name: strikes
description: Show the current session's strike count (0-3) and the list of recorded violation reasons.
when_to_use: Use when the user types "/strikes", "strike status", "몇 진", "check strikes".
disable-model-invocation: true
---

# Praxis Strike Status
...
```

### Skill with multi-line description and runtime verification (schematic)

The shape below is **schematic** — every `<...>` is a placeholder, and the
field values are not copied from any real skill. For a real instance of the
folded description plus the three runtime-verification fields, read
[`skills/cmux-recover-sessions/SKILL.md`](../skills/cmux-recover-sessions/SKILL.md)
directly rather than trusting a transcription that can drift.

```markdown
---
name: <skill-name>
description: >
  <Multi-line description folded with `>` — what the skill does and any
  priority notes.>
when_to_use: >
  Triggers on "<keyword1>", "<keyword2>", "<Korean-keyword>".
  Do NOT activate on "<colliding-phrase>".
verified-against-runtime: true
runtime-verified-at: <YYYY-MM-DD>
runtime-verified-note: "<cli-name> <version> — one-line observed behavior"
---
```
