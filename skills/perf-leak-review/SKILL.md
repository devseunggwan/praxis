---
name: perf-leak-review
description: >
  Point at performance-defect, memory-leak and AI-slop candidates in a diff — a
  read-only LLM reviewer reads the change plus the repository around it and
  reports candidates in a closed list of seven classes. Report-only: nothing is
  executed, nothing is written, no finding is a proven defect.
when_to_use: >
  Triggers on "perf review", "leak review", "performance defect", "memory
  leak", "AI slop", "성능 결함 점검", "메모리 누수 점검", "슬롭 점검". Do NOT activate on
  "프로파일링", "벤치마크", "성능 측정", or any request to measure runtime —
  this skill never runs the code it reviews.
allowed-tools:
  - Read
  - Grep
  - Glob
  - Bash(git rev-parse *)
  - Bash(git ls-files *)
  - Bash(git status *)
verified-against-runtime: true
runtime-verified-at: 2026-12-26
runtime-verified-note: "Hermes `hermes -p default chat -Q --oneshot --query-file` (Hermes Agent v1.0.8, 2026-12-26) — 11 read-only one-shot reviews over the fixture corpus with C7 added: 7/7 planted classes recalled, all four clean controls empty, every prepared tree porcelain-clean; Hermes `hermes -p reviewer chat -Q --oneshot --query-file` (Hermes Agent v0.23.4, 2026-12-02) — `record_review.py run` against a live 4-file PR: the reviewer read the brief, the diff and both listed code files, printed a bare envelope on stdout and `session_id:` on stderr, and the empty-envelope read check found all four `read_file` paths in the reviewer profile's state.db; Hermes delegate_task (2026-11-25) — 9 read-only delegations over the fixture corpus with C6 added returned schema-valid unfenced envelopes, 6/6 planted classes recalled, all three clean controls empty, every prepared tree porcelain-clean; Claude Code Agent(general-purpose) (2026-10-16) — 7 read-only delegations over the fixture corpus returned schema-valid envelopes, 5/5 planted classes recalled, both clean controls empty, every prepared tree still porcelain-clean; a third of envelopes arrived inside a ```json fence; git 2.50.1 (2026-10-16) — the repo-wide sweep's sizing reads (`git ls-files | wc -l`, `git ls-files -z <area> | xargs -0 cat | wc -l`) and its `rev-parse` / `status --porcelain` snapshot ran on a scratch repo — forcing two-file batches, `xargs wc -l | tail -1` printed one batch's count while the `-0 cat | wc -l` form printed the full 50/60 lines, a path with a space included; the inside-the-repo scratch guard rejected `<repo>/sub` (exit 1) and accepted an outside path, with the repo reached through a symlink; the sweep's AskUserQuestion not round-tripped"
---

# perf-leak-review

## Overview

A session writes code and the next thing that reads it is a reviewer looking for
correctness. Performance defects and leaks survive that pass: they are correct
code, they pass the tests, and the cost shows up in production instead. praxis
has no axis that looks for them — [`retrospect`](../retrospect/SKILL.md) grades
workflow friction, and its one "performance" word means a slow *tool call*, not
slow code.

This skill hands a unified diff and the repository around it to a **read-only
LLM reviewer** and asks one question: does this change introduce a candidate in
one of seven defect classes? It is **report-only** — it runs none of the
project's code, writes nothing into the repository, and grades every finding
`candidate` rather than defect, the same read-oracle lineage
[`codex-review-wrap`](../codex-review-wrap/SKILL.md) sits in.

**Core principle:** a reader can point at a candidate; only an execution can
prove a defect — so the output says `candidate` and never more.

**References:** [`references/reviewer-brief.md`](references/reviewer-brief.md)
is the delegated reviewer's prompt (Step 3);
[`references/repo-wide-sweep.md`](references/repo-wide-sweep.md) is the
area fan-out for a request with no diff. The skill ends at the candidate list;
proving a candidate by execution is outside it.

## When to Use

- A change touches loops, I/O, handles, subscriptions, caches, query paths, or
  the prompt or message history sent to a language model, and you want the leak axis read before it merges.
- You have a diff (any repository, any language) and want its perf/leak
  candidates listed with file and line.
- You want the same pass to flag AI slop (C7): code that adds nothing, each
  pattern cleared or kept by a Grep or caller read.
- Do **not** use it to measure anything. No profiler, no benchmark, no
  before/after comparison — those need execution, which this skill refuses.
  Proving or refuting a candidate by running it is separate work that starts
  from this skill's report.
- No diff — the user wants the whole repository swept. That changes this
  skill's contract (Step 1 requires `--diff`); follow
  [`references/repo-wide-sweep.md`](references/repo-wide-sweep.md), which
  reuses the reviewer brief per area and reports area sampling, not
  exhaustive coverage. When the user then asks to fix the C7 findings, its
  Step 8 is the fix procedure.

## The closed list

Seven classes, and nothing outside them is reported. The list is the spec:
widening it is one change that touches every place the list is pinned, plus
a live eval, both listed in
[`references/widening-the-list.md`](references/widening-the-list.md).

| #  | Class                                                      |
|----|------------------------------------------------------------|
| C1 | N+1 / remote call inside a loop                            |
| C2 | Unreleased resource (file, socket, connection, subprocess) |
| C3 | Unbounded global container or cache                        |
| C4 | Load-everything-then-filter-in-memory                      |
| C5 | Unreleased listener, callback, or timer                    |
| C6 | Unbounded LLM context (prompt, message list, history)      |
| C7 | AI slop: code that adds nothing (patterns in the brief)    |

## Caller-agnostic by contract

The skill takes `--diff <path> --repo <root>` and returns a finding envelope. It
does not decide **when** a review runs or **where** the findings go — those are
the caller's, and they are deliberately unsettled. So no step here reads a
session transcript, posts a comment, opens an issue, or blocks anything; a
trigger surface added later attaches by passing the two arguments.

## Merge gate

One such caller ships in praxis: the merge-gate `perfleak` check
(`hooks/preflight-gate/merge-gate/spec.md` → *Check: perfleak*). With
`PRAXIS_MERGE_PERF_LEAK_REVIEW=1` in the hook environment it denies
`gh pr merge` until a record exists for the PR's current head. The recorder
wraps this skill's run, so the skill itself still writes nothing:

```bash
"${CLAUDE_SKILL_DIR}/record_review.py" prepare --pr <PR URL>   # prints `head <sha>`, then `diff <path>`
# Steps 1-4 with --diff <that path> --repo <a checkout of the PR head>
"${CLAUDE_SKILL_DIR}/record_review.py" commit --pr <PR URL> --envelope <envelope file>
```

GitHub refuses `gh pr diff` past 300 files (`PullRequest.diff too_large`).
Then pass `--in <checkout at the PR head>` to both `prepare` and `commit`: they
check that the checkout's `HEAD` is the PR head, fetch `<base>` from the PR's
base repository, and diff `<base tip>...<head>` locally. `run` passes its
`--repo` checkout as `--in`, so it needs no extra flag. Never review a
hand-made subset of the diff instead: the record binds the full PR diff, so a
subset review cannot be committed.

`commit` refuses when the head or diff moved since `prepare`, or when the
envelope fails the validator, and prints one verification-anchor row. Put
that row in the anchor before the merge question and list any candidate you
could not refute under the briefing's Open items; a candidate never blocks
the merge. A push moves the head, so run both steps again on the new head.

The record binds one head, so order the work to need it once: push every
pending fix first, fixes for open review threads included (bot reviewers
too), and bring the base in before the review when you are going to; each
later push, a base merge included, voids the record. Record while you prepare
the merge question, once the final head's CI is green, not after the approval
arrives: the gate otherwise denies the approved merge.

Exception, a head move that leaves the PR diff unchanged (a base merge that
touches none of the PR's files, or a commit followed by its revert): run
`prepare` on the new head and compare its `.diff` with the reviewed head's
(`cmp <old>.diff <new>.diff`, exit 0). When they are byte-identical, `commit`
the reviewed head's envelope (the `envelope` field of its record JSON, written
to a file) on the new head instead
of dispatching another reviewer. An identical diff is necessary but not
sufficient: a base merge can change a callee the diff does not show (a helper
inside a changed loop loses its cache). So also list the files the head move
brought in (`git diff --name-only <reviewed head> <new head>`, minus the PR's
own paths) and reuse the envelope only when none of them is a file the
reviewer read or a callee of the changed code. A C7 "Test-only survivor" or
"Single-use indirection" verdict also rests on the rest of the repository, so
a head move that adds or removes a reference to a reported or cleared symbol
needs a fresh review too. Any byte difference needs a fresh review. A base
merge that also touched a file the PR changes rewrites that file's
`index <blob>..<blob>` line even when no hunk moved, so expect a fresh review
then.

On Hermes, one command does all three steps when the caller cannot spend a
`delegate_task` on the review (a headless run, or one whose result must land
in this turn):

```bash
"${CLAUDE_SKILL_DIR}/record_review.py" run --pr <PR URL> --repo <clean checkout at the PR head> [--profile <name>]
```

It runs `prepare`, writes the reviewer prompt (brief path, `--diff`, `--repo`,
the diff's line count, and a numbered required-reading list of the changed
code files with their diff line ranges) next to the diff, runs
`hermes -p <profile> chat -Q --oneshot --query-file <prompt>` (the
`default` profile unless `--profile` names another) and waits for it, takes the one envelope from its
stdout, and runs `commit`. It refuses a checkout that is not clean at the PR
head, a reviewer that exits non-zero, and output without exactly one
envelope. An empty envelope is recorded only when that profile's
`state.db` shows that session (and any segment it was compressed from) read
the diff and every listed file with a `read_file` call that did not fail;
otherwise it names the files it skipped. The reviewer's stdout
and the prompt stay beside the diff (`.reviewer.out`, `.prompt.txt`), so no
caller writes its own wrapper script or edits an older prompt for a new head.
The validated envelope is the `.envelope.json` file beside the record (also
the record JSON's `envelope` field): read each candidate's `file`, `line` and
`evidence` there
to refute it or list it under Open items. When the PR head moves while the
reviewer runs, `run` refuses to record and you run it again.

Name the repository in the merge (`--repo` or the PR URL) and run it alone, or
pin the reviewed head with `--match-head-commit <sha>`; otherwise the gate
cannot tell which head the merge takes and denies it.

## Process

### Step 1: Resolve the two inputs

```bash
git rev-parse --show-toplevel
```

`--diff <path>` is a unified diff file and `--repo <root>` is the root the diff
applies to. **`--diff` is required.** Step 3 hands the reviewer a path, and this
skill cannot produce one from `git diff`: that writes to stdout, and the
`allowed-tools` above carry no `Write` and no redirect, deliberately — a skill
whose whole claim is that it does not write to the repository does not get a
file-creating step. A caller with no diff file on hand makes one itself
(`git diff > <path outside the repository>`) and passes it.

With `--diff` given and `--repo` omitted, the root comes from
`git rev-parse --show-toplevel`. Both paths are read-only for the rest of the
run.

Stop if `--diff` is absent and report
`perf-leak-review: --diff <path> is required — this skill does not create one`.

Stop if the diff is empty: there is nothing to review, and an empty envelope
from an empty diff says nothing about the reviewer.

### Step 2: Check the host can delegate

This step needs the `Agent` tool. Under Hermes Agent the equivalent is
`delegate_task` with a goal that names the brief's path and the two resolved
paths and tells the child to read the brief and return only its envelope; the
child returned a bare (unfenced) envelope that the validator accepted. When
the call runs in the background (it returns at once and the result arrives as
a later message), end the turn after dispatching; when it returns the result
in the same call, continue in this turn. For a merge-gate record on Hermes,
`record_review.py run` (see *Merge gate*) runs this delegation as a
synchronous one-shot session instead. The
reviewer reads the working tree, so do not start anything that rewrites the
repo's source files (a mutation matrix, a formatter) until its envelope is
back; otherwise it may review a mutant instead of the change. On a
host with neither — the Codex host is **UNKNOWN** here, never verified —
**stop** and report
`perf-leak-review: this host cannot delegate a read-only reviewer — unverified
here`. Do not review the diff inline instead: the session that wrote the diff is
the one context that cannot read it independently (CLAUDE.md, *the author-exempt
trap*), and an inline fallback would silently trade that away.

Outside the merge gate (a diff with no PR to record), a headless Hermes run
whose result must land in the same run cannot use a background
`delegate_task`: its result arrives as a later message, after the run has
ended. Run the reviewer as a synchronous one-shot instead:

```bash
hermes -p default chat -Q --oneshot --query-file <prompt file> > <out> 2> <err>
```

Name the profile even for `default`: a caller running inside a named profile
exports its `HERMES_HOME`, and a bare `hermes chat` keeps that profile.

The prompt file holds the brief's path, `--diff`, `--repo` and the numbered
required-reading list described under *Merge gate*, written fresh for this
diff from the paths it uses now. Never make it by editing an older prompt: replacing a short
sha before the full one turned a diff path into one that did not exist, and
the reviewer reviewed whichever diff it found. The envelope is the line of
`<out>` that starts with `{` (other lines may follow it); under `-Q` the
`session_id:` line is on `<err>`. When the session must stay off a model
family, pin the reviewer with `--provider <provider> -m <model>`, since the
profile's default model may be that family (`-p <profile>` runs it in
another profile). For several diffs, start
one one-shot per diff in parallel and wait for every one before reading any
envelope.

### Step 3: Delegate the review

Read [`references/reviewer-brief.md`](references/reviewer-brief.md) and pass it
as the prompt, verbatim, followed by the two resolved paths and a numbered
required-reading list:

```text
Agent(
  subagent_type="general-purpose",
  prompt=<the full text of references/reviewer-brief.md>
         + "\n\n--diff <resolved diff path>\n--repo <resolved repo root>\n"
         + "\nREQUIRED reading (read_file each, full file):\n"
         + "1. <repo root>/<code file> (diff lines a-b)\n…"
)
```

The list is the one `record_review.py run` writes (see *Merge gate*): every
file the diff leaves behind that is not deleted, binary, docs, data or a
test (a `test`, `tests`, `__tests__` or `spec` directory, or a test file
name such as `test_x.py`, `x_test.go`, `a.spec.ts`, `FooTest.java`), with
the diff lines that cover it, or `(none: the diff changes no code file)`.
Tests are left out because the brief's read budget is the hunks' lifecycle
sites, and reviewers skipped them in every run observed, so listing them only
refused empty envelopes from reviewers that had read all the code.
Give it in the **first** dispatch, as required reading rather than "files to
open": reviewers given the same paths as soft context searched, or read only
the diff, and returned empty; on a deletion-heavy diff one told to "focus on
modified files" opened 4 of 14. When a large non-code hunk (a lock, snapshot
or generated JSON file) sits before the code in the diff, also give the line
where the code starts.

Under Hermes Agent, the `delegate_task` call of Step 2 is this delegation,
with the same prompt: make no `Agent` call, and take its envelope to the next
step.

Before taking an **empty** envelope to Step 4, check the reviewer's transcript:
it read the diff to its last line and every listed file, each with a read
call whose own result succeeded. A search hit only locates a definition, and
a failed read still appears as a call. When the host leaves no transcript you
can read and the diff is a PR's, run the review through `record_review.py run`,
which makes this check itself. If coverage falls short, dispatch again naming the files it
skipped and the diff line to resume from, and use only that envelope. Ask for
coverage in prose; never add a key to the envelope for it, since the validator
rejects any key besides `repo_root` and `findings`. When that dispatch named a
suspected candidate, check its bound yourself (a cache's maximum size, the
close or `with` site) before reporting, so the result does not rest on the
reviewer's word alone.

One delegation per diff. The brief, not this file, is the source of truth for
what the reviewer is told — the class definitions, the read budget, the tool
restriction, and the output schema all live there, so they cannot drift from
what the validator enforces.

The reviewer is told to use Read, Grep, and Glob only. That instruction is the
whole enforcement: `allowed-tools` above is an allow list for *this* skill's
steps and does not bind a subagent, so "it did not write" is a claim the
caller's own after-the-fact check has to settle (see Limitations).

### Step 4: Validate the envelope

Pipe the reviewer's JSON through the validator; it exits non-zero and prints
every violation:

```bash
printf '%s' "$envelope" | "${CLAUDE_SKILL_DIR}/validate_findings.py"
```

A rejected envelope is **not** repaired and re-emitted. Report the violations as
they are: a class outside C1..C7 is a false positive that the count has to see,
and quietly rewriting it into a compliant finding is what the closed list exists
to prevent.

### Step 5: Report

Print the validated envelope, then one summary line:

```text
perf-leak-review: <n> candidate(s) — C1:<n> C2:<n> C3:<n> C4:<n> C5:<n> C6:<n> C7:<n> (candidates, not verified by execution)
```

Zero findings is a result, not a failure — say `0 candidates` plainly. Every
finding carries `file`, `line`, and the quoted `evidence`, so the reader can go
to the line without re-deriving anything.

The report — the validated envelope and the candidate list above — is the
whole output. This skill runs nothing and hands off to nothing; whether a
candidate gets proven by execution is the reader's decision.

When you act on the candidates (refute them, list them under Open items, or
change code), keep these in mind:

- Before changing code to clear a candidate, find why the container is shaped
  that way: who reads it, and on which path it is written. Shrinking a per-key
  map to "last key only" to silence a low-confidence C3 broke a reader that
  ran when a cache served the value without re-running the writer. A map
  bounded by what one user can open is usually a candidate to keep and explain
  under Open items, not to rewrite.
- When a later head is reviewed, the prompt names files, never verdicts on the
  earlier candidates; a reviewer told how to judge one is no longer
  independent.
- When published evidence quotes the envelope, replace its `repo_root` value
  with a placeholder such as `<worktree>` and say so: it is an absolute local
  path.
- Size a C1 candidate with the loop's real upper bound (a count from the live
  store) and the cost of one call, so the reader can judge it without
  re-deriving it.
- Before deleting code for a C7, re-run its pattern's check yourself (the
  repository Grep or caller read the brief names) and keep that output as the
  control; the reviewer's word alone does not settle it.
- When a slop cleanup keeps one check as "the real guard" (an `assert
  TARGET.endswith("-main")` next to the tautologies it removed), grep where
  every operand is assigned first: when all of them are module literals and the
  check passes today, it passes on every run, and the merge-gate reviewer flags
  it on the next head, costing one more push, record and anchor revision. Keep
  a guard whose operand comes from input, env or a call, or one meant to stop a
  later edit of the literal.
- When the first C7 "history in a comment" candidate appears on a PR that is
  heading for a merge-gate record, sweep every comment line the PR adds for
  the same pattern (moved / old / previously / issue or decision numbers) and
  fix them in one push. The reviewer samples different comments on each run,
  so fixing only the cited line costs one push, one voided record and one
  more run per comment. A line that follows the file's own established
  convention (a running log where every line of a count constant names its
  issue) is not slop: refute it by quoting the neighbouring lines and leave
  it, since rewriting one line breaks the convention the file keeps.
- Before the first `run` on a PR that removes or rewires a call site, grep
  each symbol the removed lines called (`git grep -n <name> HEAD` minus test
  paths) and delete any export left with only its own test as a caller,
  together with that test, the import it freed and comments naming it. Keep it
  when the package publishes it to other repositories, or you cannot tell. The
  reviewer reports such a test-only survivor as C7 even though the file
  holding it is outside the diff, so missing it costs one push, one voided
  record and one more CI round.

## Error Handling

| Error                                                                              | Recovery                                                                                                                                                                                               |
|------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| `--diff` absent, or its path missing or empty                                      | Abort and report it. There is no fallback: this skill cannot create a diff file (Step 1)                                                                                                               |
| `--repo` is not a directory                                                        | Abort with the path                                                                                                                                                                                    |
| Neither `Agent` nor Hermes `delegate_task` available on this host                  | Stop with the unverified-host message (Step 2); never review inline. With `delegate_task`, take the Hermes path of Step 2                                                                              |
| Reviewer wrapped the envelope in a ```` ```json ```` fence, or put prose around it | Strip the fence and extract the single JSON object; if there is not exactly one, report the raw output and stop. Observed on a third of live envelopes, so treat it as normal rather than as a failure |
| Validator exits 1                                                                  | Report its violation lines verbatim; do not repair the envelope                                                                                                                                        |
| Reviewer reports a class outside C1..C7                                            | The validator rejects it — report it as an out-of-list finding, which is a false positive                                                                                                              |

## Limitations

- **Candidates, not defects.** Nothing is executed, so a finding is a reading of
  the code, and a false positive is expected rather than exceptional. Driving
  and measuring a candidate happens outside this skill.
- **Read-only is an instruction, not a structure.** `allowed-tools` does not
  constrain the delegated reviewer. A harness that needs proof runs the review
  against a write-protected copy and checks `git status --porcelain` afterwards
  — which is what `scripts/perf-leak-review-eval.sh` does, and even that
  observes only traces left *inside* the prepared tree.
- **Non-deterministic.** Two runs over one diff can differ. `scripts/run-tests.sh`
  never executes a skill, so CI gates the schema, the fixture inventory, and the
  scorer; recall and the clean controls are measured live and transcribed into
  the PR verification anchor.
- **Seven classes only.** Algorithmic complexity, concurrency, and security are
  out of scope by construction.
- **A diff of model-read text gets 0 by construction.** Skill files, rules,
  prompts and agent docs have no loops or handles, so `0 candidates` there
  says nothing. Their cost is context growth, which no class covers. Never
  report that 0 as "clean" or as "docs only, no impact".
- **Test files are outside the required reading.** `run` and Step 3 leave
  test files off the list, so a `0 candidates` record says nothing about C7 in
  tests (a re-check of a value the line above already pinned, a comment that
  narrates the change). When the user asks for an AI-slop check rather than a
  merge-gate record, also sweep the diff's added test and comment lines
  yourself against the C7 patterns in the brief, and report those hits as your
  own reading, separate from the reviewer's count.
- **The diff bounds what is read.** A leak in unchanged code the diff calls
  into (a loader that re-executes modules on every call, say) is not reported.
  When the user asked for a leak check rather than a diff review, pair this
  report with a measurement on both base and branch, so a pre-existing growth
  is not missed and is not blamed on the change.
- **Claude and Hermes hosts only.** The `Agent` delegation is verified on the
  Claude host and its `delegate_task` equivalent on Hermes (Step 2); the Codex
  host is UNKNOWN and the skill stops there rather than guessing.
