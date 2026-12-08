---
name: surface-enumeration
description: >
  Pre-implementation input-surface enumeration — before writing a
  parser/validator/sanitizer/classifier, enumerate every input variant so each
  becomes a required test case.
when_to_use: >
  Triggers on "surface enumerate", "input surface enumeration", "input parser",
  "input validation", "intent classifier", "정규식 경계", "입력 표면 열거",
  "multi-PR shared state", "convention guide reflection", "apply lesson".
  Do NOT activate on "surface a question", "user-facing surface", or merely
  explaining an existing parser.
verified-against-runtime: true
runtime-verified-at: 2026-07-14
runtime-verified-note: "python3 3.14.5 — SKILL.md Step 4 regex examples executed live: re.search(r'\\bpush\\b', 'push할까요?') → False (Unicode \\w suppresses the ASCII word boundary between 'h' and '할'), re.search(r'(?<![a-z])push(?![a-z])', 'push할까요?') → True; confirms the mixed-text word-boundary guidance in Step 2."
---

# surface-enumeration

## Overview

Code that validates, classifies, routes, sanitizes, or interprets variable input
fails one missed variant at a time. A reviewer finds case A, you fix it, the next
round finds case B, and so on — each round is a full round-trip because the input
surface was never enumerated up front. This skill front-loads that enumeration:
list the variants **before** implementing, turn each into a test case, and re-run
the full list after every fix.

**Core principle:** enumerate the input surface before writing the handler — a
variant you did not list is a variant you did not test.

## When to Use

- Implementing anything that inspects variable input: SQL/shell/markup parsers,
  sanitizers, auth/validation checks, intent/command classifiers, tokenizers,
  routers, regex matchers.
- A reviewer (Codex / BugBot / human) just found a missed input case — before
  fixing only that case, enumerate the whole surface so the next round is empty.
- Designing a mock/fixture for input-handling code (each enumerated variant is a
  fixture case, including a must-fail case).
- Dispatching N independent PRs / worktrees in parallel, or authoring a
  lesson-reflection / convention-guideline update — enumerate the shared-file
  collision surface, or the source guideline's own §1~§N matrix, before starting.

Skip for code with a fixed, closed input (a function called only with an enum you
control) or a single-token mechanical transform with no interpretation.

## Process

### Step 1: Classify the input-handling code

Name what the code does to the input — this selects which variant families apply:

| Code class | Example | Highest-risk families |
| ---------- | ------- | --------------------- |
| Security / validation | SQL filter, sanitizer, auth check | keyword-in-literal, marker-in-comment, multi-statement, quote mismatch |
| NLP / signal detection | intent classifier, command-signal hook | affirmation, **negation**, **status/question**, continuation-without-headline, substring-vs-word-boundary |
| Regex over mixed text | Korean+English command strings | ASCII word-boundary in Unicode (`\b` is Unicode-aware) |
| Text / grammar parser | shell/SQL/markup tokenizer | comment/heredoc stripping, quoting variants, command-position-only keywords, direction-sensitive ranges, path-invoked binaries, dynamic expansions |
| Multi-PR / shared state | parallel PR dispatch, multi-worktree | shared-file collision (`hooks.json`, `CLAUDE.md`/`AGENTS.md` + symlink targets, `marketplace.json`, `plugin.json`, README/docs hook-index), first-merge-wins rebase |
| Convention-guideline reflection | lesson-reflection PR, skill update from source-PR findings | oracle = the guideline's own §1~§N matrix (not the surfaced finding list), lint-bypass silent-merge |
| Bulk / stateful | 100+ item loop, multi-run write | connection lifecycle, per-item isolation, idempotency (see limitations) |

### Step 2: Enumerate the surface

Walk the checklist and write down each variant that applies. Do not stop at the
"obvious" ones — the missed variant is by definition not obvious.

- **Escape / quoting**: single vs double quote — in SQL `'--'` is a string
  literal while `"--"` is a quoted identifier, so they take different parse
  paths even though the enclosed value is identical; also escaped quote,
  backslash, nested quotes.
- **Comment / marker position**: keyword inside a string literal; comment marker
  inside a literal; literal marker inside a comment.
- **Multi-statement / separator**: semicolon-joined statements, newline-joined.
- **Negation forms**: `don't proceed`, `진행하지 마`, `not X` — a signal detector
  that only matches the affirmative form misfires on the negation.
- **Status / question forms**: `진행 상황을 알려줘`, `should I push?` — a question
  about X is not a command to do X.
- **Continuation without the headline token**: `계속해` ("keep going") vs
  `계속 진행` ("continue proceeding") — the token you keyed on may be absent.
- **Substring vs word boundary**: `Product plan` vs `production`, `prod` vs
  `prod-only`. In Korean+English mixed text Python `re.\w` is Unicode-aware, so
  `\bpush\b` does NOT separate `push` from `할까요`; use `(?<![a-z])foo(?![a-z])`.
- **Non-executable text**: comments, heredoc/string bodies that must be stripped
  before parsing; command-position-only reserved words (`echo done` does not
  close a loop); direction-sensitive ranges (`{30..1}`); path-invoked binaries
  (`/bin/sleep` vs bare `sleep`); dynamic expansions (`$(...)`, `$VAR`) needing
  explicit fail-open.
- **Encoding / container / integrity**: alternate encodings, wrapped/nested
  container formats, missing field, truncated/corrupt payload.
- **Empty match text** (regex checkers): a lookahead-only pattern
  (`^(?=.*A)(?=.*B)`) matches the empty string, so `re.search` /
  `RegExp.exec` returns a hit whose text is `""`. If the checker returns that
  text, a caller that tests truthiness (`if (match)`) reads the hit as "no
  finding", and CI passes. Return a value that is truthy for every hit (the
  whole line when the match text is empty, and a fixed marker such as
  `"<empty line>"` when the flagged line is itself empty), or change the caller
  to test `match is not None` / `!== null`. Assert the hit the way the real
  caller tests it (`assert.ok`, not `!== null`, while the caller tests
  truthiness), keep an empty-line case when the rule can flag one, and prove
  the change end to end: commit a probe comment on a throwaway worktree and
  confirm the real CLI exits non-zero.
- **Backtracking on long input** (regex checkers): never put two optional
  whitespace runs next to each other (`\s*#?\s*\d+`). With `#` absent, the
  engine splits the same spaces between both runs and backtracks polynomially
  on a long whitespace line. Write `\s*(?:#\s*)?\d+`, and add a timing case
  (the trigger word followed by ~30k spaces, no digit) to the case list.

Cover **both** dimensions: semantic coverage (count/threshold math) does NOT
substitute for syntactic coverage (the variants above), and vice versa. Scope
each construct independently — never merge tokens across sibling constructs into
one verdict.

Two enumeration surfaces are process-level rather than string-input — they apply
when the surface being enumerated is a set of PRs or a source guideline, not a
value being parsed:

- **Multi-PR / multi-worktree shared state**: when dispatching independent PRs
  in parallel, enumerate every file each PR touches that a sibling also touches —
  `hooks.json`, `AGENTS.md`/`CLAUDE.md` (and their symlink targets),
  `marketplace.json`, `plugin.json`, hook-index tables in `README`/`docs/`. First
  PR to merge wins; each sibling then needs a rebase.
- **Convention-guideline reflection artifacts**: when authoring a "lessons from
  PR X about guideline G" artifact (lesson-reflection PR, skill update reflecting
  upstream/source-PR findings), the enumeration oracle is **G itself — its §1~§N
  matrix** — not the externally-surfaced finding list (BugBot, Codex,
  sibling-conflict, mode dispatch). Sweep §1~§N against every commit in the
  source PR, or lint-bypass violations (deprecated import, hardcoded literals,
  `any` typing, missing i18n) silent-merge. Trigger phrases: "apply lesson",
  "skill update", "convention guide update".

**Narrowing a rule is a surface change too.** When a policy change removes or
relaxes a pattern (e.g. a lint that blocked `PR #N` now allows bare PR refs),
list the composite inputs the removed pattern caught *as a side effect*
(`PR 123 review`, `…/pull/N review`, `PR #123 by Codex`, `pull/88 via
Copilot`), classify each against the new policy, and add each as a case with
the expected result that policy gives before shipping the relaxation:
must-fail when the new policy still forbids it (an author attribution such as
`PR #123 by Codex`), must-pass when the policy now allows it (a bare `PR 123
review` under a policy that permits every PR reference). The broad pattern was
silently covering them, so nothing else in the suite fails when their verdict
changes.

### Step 3: Promote each variant to a test case

Every enumerated variant becomes a required test case, including at least one
**must-fail** case (input that should be rejected → assert the error/raise, not a
silent default branch). For mocks/fixtures, cite field names from vendor docs or
a working baseline — never mirror them from the code under test (that produces a
tautological pass).

**One case table for sibling implementations.** When the same checker exists
in several repos or languages (Python, JS, TS ports), keep one tab-separated
case file (`F<TAB>text` must flag, `P<TAB>text` must pass) and a tiny
per-language runner that imports each checker's match function and prints
`ok`/`MISS` per line. Run it against every sibling after each change; a gap
found in one port is almost always in the others.

### Step 4: Verify each test input actually reproduces its variant

An input that does not reproduce the intended variant gives a false pass. Confirm
before relying on it:

```bash
# word-boundary claim in mixed text — verify the regex actually behaves as assumed
python3 -c "import re; print(bool(re.search(r'\bpush\b', 'push할까요?')))"
# SQL marker — '--' (string literal) parses differently than "--" (identifier)
```

**Measure a pattern change on the whole tree, not only on the case table.**
Load the old checker from a revision known to predate the fix (`git show
$(git merge-base HEAD origin/<base>):<file>`, or the commit before the fix;
`HEAD:` already holds the new checker once the fix is committed, and the
comparison then shows no change) and the new one side by side. Run both over
every comment line in the tracked tree, and list each line whose verdict
changes. Expect zero changes, or only lines the change meant to reclassify.
The case table proves the new cases; the tree diff shows what else the regex
now matches or stops matching. A checker that does not exempt its own file
also scans its own comments, so describe examples in words there, not as
literal strings the rule catches.

### Step 5: Re-run the full list after every fix

When a reviewer finds a new case, add it to the enumeration and re-run the
**entire** list — not just the one new test. "Unit tests pass" ≠ "surface
covered". The goal is a review round that discovers nothing new.

**Word-order gaps: keep the gate to closed markers, then stop.** When a
reviewer finds the same two parts in a new order (`by Claude in PR #123` after
`PR #123 by Claude`), do not add one ordering per round. Widening does not
converge either: a same-line co-occurrence (`^(?=.*A)(?=.*B)`) draws the false
positive next round (`consumed by Codex; see PR #123`), and a "making verb …
by X" rule draws both sides at once (it misses
`Codex implemented this in PR #123` and flags
`PR #123 adds the payload consumed by Codex`). A regex cannot
tell who authored a clause. After two review rounds on the same pattern, or as
soon as one round asks for more recall and fewer false positives at once, stop
patching and put the scope to the user before narrowing anything: "closed
markers only, free prose left to the agent rule and human review" versus "keep
chasing". Until the user answers, keep the coverage the gate has today (a
phrase it flags now, such as `Codex implemented this in PR #123`, stays
flagged). Once the user picks closed markers, gate only markers whose meaning
does not depend on grammar: fixed tokens (bot names, round labels, comment
ids) and parts that are adjacent (`PR #123 by Codex`, `review of PR #123`).
Answer the remaining findings as out of scope only after that decision, and
put each unrelated co-occurrence in the case list as a must-pass case.

## Limitations

- Enumeration is a discipline, not a solver — it lists variant *families*; the
  concrete variants still require domain knowledge of the input format.
- Bulk/stateful concerns (connection lifecycle, per-item failure isolation,
  reconnect policy, partial-progress checkpointing, write-path idempotency for
  repeated runs) are named here but their full treatment is a separate concern —
  enumerate them explicitly when the code mutates an external system in a loop.
- Does not enforce at the tool layer; it is knowledge injection. A structural
  gate (e.g. a commit-time hook) is a complementary, separate mechanism.
