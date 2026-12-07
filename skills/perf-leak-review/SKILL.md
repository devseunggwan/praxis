---
name: perf-leak-review
description: >
  Point at performance-defect and memory-leak candidates in a diff — a
  read-only LLM reviewer reads the change plus the repository around it and
  reports candidates in a closed list of six classes. Report-only: nothing is
  executed, nothing is written, no finding is a proven defect.
when_to_use: >
  Triggers on "perf review", "leak review", "performance defect", "memory
  leak", "성능 결함 점검", "메모리 누수 점검". Do NOT activate on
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
runtime-verified-at: 2026-12-02
runtime-verified-note: "Hermes `hermes -p reviewer chat -Q --oneshot --query-file` (Hermes Agent v0.23.4, 2026-12-02) — `record_review.py run` against a live 4-file PR: the reviewer read the brief, the diff and both listed code files, printed a bare envelope on stdout and `session_id:` on stderr, and the empty-envelope read check found all four `read_file` paths in the reviewer profile's state.db; Hermes delegate_task (2026-11-25) — 9 read-only delegations over the fixture corpus with C6 added returned schema-valid unfenced envelopes, 6/6 planted classes recalled, all three clean controls empty, every prepared tree porcelain-clean; Claude Code Agent(general-purpose) (2026-10-16) — 7 read-only delegations over the fixture corpus returned schema-valid envelopes, 5/5 planted classes recalled, both clean controls empty, every prepared tree still porcelain-clean; a third of envelopes arrived inside a ```json fence; git 2.50.1 (2026-10-16) — the repo-wide sweep's sizing reads (`git ls-files | wc -l`, `git ls-files -z <area> | xargs -0 cat | wc -l`) and its `rev-parse` / `status --porcelain` snapshot ran on a scratch repo — forcing two-file batches, `xargs wc -l | tail -1` printed one batch's count while the `-0 cat | wc -l` form printed the full 50/60 lines, a path with a space included; the inside-the-repo scratch guard rejected `<repo>/sub` (exit 1) and accepted an outside path, with the repo reached through a symlink; the sweep's AskUserQuestion not round-tripped"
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
one of six defect classes? It is **report-only** — it runs none of the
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
- Do **not** use it to measure anything. No profiler, no benchmark, no
  before/after comparison — those need execution, which this skill refuses.
  Proving or refuting a candidate by running it is separate work that starts
  from this skill's report.
- No diff — the user wants the whole repository swept. That changes this
  skill's contract (Step 1 requires `--diff`); follow
  [`references/repo-wide-sweep.md`](references/repo-wide-sweep.md), which
  reuses the reviewer brief per area and reports area sampling, not
  exhaustive coverage.

## The closed list

Six classes, and nothing outside them is reported. The list is the spec:
widening it is one change that touches every place the list is pinned, or CI
and the live eval disagree with the brief:
[`references/reviewer-brief.md`](references/reviewer-brief.md) (definition,
signal, and the class's absence check in the read budget),
`validate_findings.py` (`DEFECT_CLASSES` and its `C1..Cn` messages),
`record_review.py` (`_CLASSES`, a separate tuple that feeds the anchor-row
counts), this file (table, Step 4/5 wording, the summary line, the
description's class count, *Limitations*), `references/repo-wide-sweep.md`
(hotspot list and summary line), the class count in the repo's `AGENTS.md`
skill row and `docs/skills.md`, and the tests: the fixture inventory and
planted-class list in `tests/test_perf_leak_review_fixtures.py`, the
validator test's out-of-list probe (move it to the next unused number, since
the old probe is now a valid class), and the anchor-row string in
`tests/hooks/preflight-gate/test_merge_gate_perfleak.py`. Grep
`C1\.\.C6|six|"C6"|C6:` (with the current last class) to find them. Add the
new class as a fixture pair that shares one byte-identical `change.diff`: the
planted half, and a clean half whose bound sits in a file the diff never
touches, so a reviewer that reads only the diff fails the pair. Keep the brief
free of identifiers the fixtures declare (the shape test rejects a leak), and
re-pad the `AGENTS.md` table row to the column width (markdownlint MD060).
A requested class whose name has two readings ("context pollution": model
prompt growth vs. unreset `contextvars`/thread-local state) is settled with
the user before drafting it. Word the new class's absence check per path: a
bound clears only the calls whose path applies it (a window behind a flag or
on one call site leaves the others open), never "a reachable bound" or "every
call sends all of it", which let a partial bound clear the whole finding and
is the first thing a bot reviewer flags.

Measure the widened list live before the PR anchor: run
`scripts/perf-leak-review-eval.sh prepare <fixture> <results>/<name>` for
every fixture, dispatch one reviewer per fixture in a single delegation call
(on Hermes, one `delegate_task` with one task each, told to use read/search
tools only), write each envelope to `<results>/<name>/envelope.json`, then
`score` each. Recall is every planted class, and every clean control draws 0
findings with the tree porcelain-clean. Check that the clean half's reviewer
actually opened the bounding file before counting its empty envelope as a pass.
Any later edit to the brief (a review-round wording fix) re-runs the whole
eval on the new head, since every fixture's result depends on the brief text.
When the merge-gate record for the same PR is due in that turn, run
`record_review.py prepare` first and add the PR review as one more task in the
same `delegate_task` batch, so the turn's single delegation covers both.

| #  | Class                                                      |
|----|------------------------------------------------------------|
| C1 | N+1 / remote call inside a loop                            |
| C2 | Unreleased resource (file, socket, connection, subprocess) |
| C3 | Unbounded global container or cache                        |
| C4 | Load-everything-then-filter-in-memory                      |
| C5 | Unreleased listener, callback, or timer                    |
| C6 | Unbounded LLM context (prompt, message list, history)      |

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
"${CLAUDE_SKILL_DIR}/record_review.py" prepare --pr <PR URL>   # last line is `diff <path>`: strip the `diff ` prefix (sed 's/^diff //') before using it
# Steps 1-4 with --diff <that path> --repo <a checkout of the PR head>
"${CLAUDE_SKILL_DIR}/record_review.py" commit --pr <PR URL> --envelope <envelope file>
```

`commit` refuses when the head or diff moved since `prepare`, or when the
envelope fails the validator, and prints one verification-anchor row.
GitHub refuses `gh pr diff` over 300 files (`PullRequest.diff too_large`);
then pass `--in <checkout at the PR head>` to both `prepare` and `commit`,
which diff `origin/<base>...<head>` locally after checking the checkout's
`HEAD` equals the PR head. Never review a hand-made subset diff instead: the
record binds the full PR diff, so a subset review cannot be committed. Put
that row in the anchor before the merge question and list any candidate you
could not refute under the briefing's Open items; a candidate never blocks
the merge. Before changing code to clear a candidate, find why the container
is shaped that way (who reads it, and on which path it is written): shrinking a
per-key map to "last key only" to silence a low-confidence C3 broke a reader
that ran when a cache served the value without re-running the writer. A map
bounded by what one user can open is usually a candidate to keep and explain in
Open items, not to rewrite. When the next head is reviewed, do not tell the
reviewer how to judge the earlier candidate; the prompt names files, not verdicts. When the anchor's evidence block quotes the envelope, replace its
`repo_root` value with `<worktree>` and say so: it is an absolute home path,
which a published anchor must not carry. Size a C1 candidate in the same
block with the loop's real upper bound (a count from the live store) times one
measured call, so the reader can judge it without re-deriving it. A push moves the head, so run both steps again on the new head. Exception, a
head move that leaves the PR diff unchanged (a base merge, or a commit followed
by its revert): run `prepare` on the new head,
compare its `.diff` with the reviewed head's (`diff -q <old>.diff <new>.diff`,
exit 0), and when they are byte-identical commit the reviewed head's envelope
(the `.envelope` field of its record JSON, written to a file) on the new head
instead of dispatching another reviewer; the record's `diff_sha256` matches, so
the review covers exactly the same change. An identical diff is necessary, not
sufficient: a base merge can change a callee the diff does not show (a helper
inside a changed loop loses its cache, an eviction the changed code relied on
goes away). So also list the files the head move brought in (`git diff
--name-only <reviewed head> <new head>`, minus the PR's own paths) and reuse
the envelope only when none of them is a file the reviewer read or a callee of
the changed code; otherwise run a fresh review. Any byte difference (a bot commit, a
conflict fix) needs a fresh review. A base merge that also touched a file the PR
changes rewrites that file's `index <blob>..<blob>` line even when no hunk moved,
so expect a fresh review whenever the pre-merge overlap check lists a shared file.
Record the review while preparing the merge question (once the final head's
CI is green), not after the approval arrives: the gate otherwise denies the
approved merge and costs a whole extra turn while the approval waits.

On Hermes, one command does all three steps when the caller cannot spend a
`delegate_task` on the review (a headless run, or one whose result must land
in this turn):

```bash
"${CLAUDE_SKILL_DIR}/record_review.py" run --pr <PR URL> --repo <clean checkout at the PR head> [--profile <name>]
```

It runs `prepare`, writes the reviewer prompt (brief path, `--diff`, `--repo`,
the diff's line count, and a numbered required-reading list of the changed
code files with their diff line ranges) next to the diff, runs
`hermes -p <profile> chat -Q --oneshot --query-file <prompt>` (profile
`reviewer` by default) and waits for it, takes the one envelope from its
stdout, and runs `commit`. It refuses a checkout that is not clean at the PR
head, a reviewer that exits non-zero, and output without exactly one
envelope. An empty envelope is recorded only when the reviewer profile's
`state.db` shows that session (and any segment it was compressed from) read
the diff and every listed file with a `read_file` call that did not fail;
otherwise it names the files it skipped. The reviewer's stdout
and the prompt stay beside the diff (`.reviewer.out`, `.prompt.txt`), so no
caller writes its own wrapper script or edits an older prompt for a new head.
The validated envelope is the `.envelope.json` file beside the record (also
the record JSON's `envelope` field): read each candidate's `file`, `line` and
`evidence` there
to refute it or list it under Open items. When the PR head moves while the
reviewer runs, `run` refuses to record and you run it again. Its `--repo`
checkout also serves as `--in`, so a PR past GitHub's diff cap needs no extra
flag.

Name the repository in the merge (`--repo` or the PR URL) and run it alone, or
pin the reviewed head with `--match-head-commit <sha>`; otherwise the gate
cannot tell which head the merge takes and denies it. A trailing marker
comment (`# briefing-surfaced: …`, `# side-effect:ack`) makes the gate read the
call as "after another command", so any merge carrying a marker needs
`--match-head-commit <40-char head>` too.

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
paths, carries the numbered `REQUIRED reading (read_file each, full file)`
list of Step 3, and tells the child to read the brief and return only its envelope; the
child returned a bare (unfenced) envelope that the validator accepted. When
the call runs in the background (it returns at once and the result arrives as
a later message), end the turn after dispatching; when it returns the result
in the same call, continue in this turn. For a merge-gate record on Hermes,
`record_review.py run` (see *Merge gate*) runs this delegation as a
synchronous one-shot session instead. Outside the merge gate, a headless or bus-resumed Hermes run whose result must land in this turn
(a merge question needs the record before it can be asked, and a background
result arrives only after the run that would use it has ended), or one that
already spent its one `delegate_task` for the turn, runs the same delegation
as a separate synchronous one-shot session instead, without trying
`delegate_task` first (there it can still come back `dispatched` in the
background, and stopping that child still spends the turn's one delegation) (put the command in a
script file and run it; inline `-q` strings with quotes trip approval):
`hermes -p reviewer chat -Q --oneshot -q "<read the brief at <path> and
follow it read-only; --diff <path> --repo <root>; REQUIRED reading (read_file
each, full file): 1. <code file> (diff lines a-b) …; return only the envelope>"`
(the numbered list is the one described under Step 3; `record_review.py run`
writes it for you).
When the session is told to stay off a model family ("use codex, no Claude"),
pin the reviewer with `--provider <provider> -m <model>` on that command: the
reviewer profile's default model may be the one the session must not use.
Before demanding offset paging, check the diff's size (`wc -c`): under the
read cap (~100KB) one `read_file` call with no offset is the whole diff, so a
transcript with a single diff read is full coverage there.
Its stdout carries the envelope line, and a bus-wrapped profile may add other
lines (a session-close line) after it; pass only the envelope to Step 4
(`grep '^{' <out> > envelope.json`). With `-Q` the `session_id:` line goes to
stderr, so run the one-shot with `> <out> 2> <err>` and take the id from
`<err>` (`grep -h '^session_id:' <out> <err>` covers a build that prints it on
stdout).
Several PRs due in one turn: put one one-shot per PR in a single script that
backgrounds each (`… &`) and ends with `wait`, start that script as a
background terminal job, and block on it with `process_manage wait` in the same
turn (the terminal refuses `&` in a foreground command, and an un-awaited job
returns after the run ends). Name each diff's code files in its prompt, then
check each transcript's read paths before committing its empty envelope. Build each run's prompt from the `head`/`diff` lines `record_review.py prepare` just printed, never by search-and-replacing the previous head's sha in an older prompt script: replacing the short sha before the full one rewrites the full sha into a diff path that does not exist, and the reviewer then reviews whichever diff file it finds. Name each prompt script by its full head sha (`perfleak-<pr>-<sha>.sh`) and write it fresh: a write that is refused because the name already exists leaves the older script on disk, and running that name reviews a previous head's diff (check the printed `wc -c`/diff path against `prepare` before committing). Never put the script write and its run in the same parallel tool batch: the run does not wait for the write's result, so a refused write still executes the stale file and spends a full reviewer run. Push every pending fix before the review,
including fixes for open review threads (query the PR's unresolved threads, bot
reviewers included, before `prepare`: a thread fixed after the record moves the
head and costs a second run),
and bring the base in first when a pre-merge rebase trigger has fired (base
gained 3+ commits, PR over 24h, `CONFLICTING`): the record binds the head, and
each later push, a base merge included, costs another run. The
reviewer reads the working tree, so do not start anything that rewrites the
repo's source files (a mutation matrix, a formatter) until its envelope is
back; otherwise it may review a mutant instead of the change. On a
host with neither — the Codex host is **UNKNOWN** here, never verified —
**stop** and report
`perf-leak-review: this host cannot delegate a read-only reviewer — unverified
here`. Do not review the diff inline instead: the session that wrote the diff is
the one context that cannot read it independently (CLAUDE.md, *the author-exempt
trap*), and an inline fallback would silently trade that away.

### Step 3: Delegate the review

Read [`references/reviewer-brief.md`](references/reviewer-brief.md) and pass it
as the prompt, verbatim, followed by the two resolved paths:

```text
Agent(
  subagent_type="general-purpose",
  prompt=<the full text of references/reviewer-brief.md>
         + "\n\n--diff <resolved diff path>\n--repo <resolved repo root>\n"
         + "\nREQUIRED reading (read_file each, full file):\n"
         + "1. <repo root>/<code file> (diff lines a-b)\n…"
)
```

Build the numbered list before this first dispatch from the diff's non-deleted
code files (the rules for it are below); a diff with no code file says
`(none: the diff changes no code file)`.

Under Hermes Agent, the `delegate_task` call of Step 2 is this delegation:
make no `Agent` call, and take its envelope to the next step.

Before committing an **empty** envelope, read the child's transcript
(`grep -E -- "-> (read_file|search_files)" <live transcript>`; for the Hermes
one-shot of Step 2 there is no live transcript file, so read the reviewer
profile's DB with the id from the `session_id:` line (stderr under `-Q`, see Step 2):
`sqlite3 -readonly ~/.hermes/profiles/reviewer/state.db "select tool_calls from messages where session_id='<id>' and tool_calls is not null"`
and list the `path` arguments; require `read_file` coverage of the changed code and the relevant callee/lifecycle bodies before accepting an empty envelope. A call is not a read: count a path only when that call's own tool result succeeded (`select tool_call_id, content from messages where session_id='<id>' and role='tool'`; a result whose JSON has `error` set or `success: false` is a failed read, as `record_review.py` checks), because a failed `read_file` still sits in `tool_calls`. A `search_files` match merely locates a definition; it does not show the function body or its cleanup path. The column holds JSON whose arguments are a
nested, backslash-escaped string, so a plain `"path": "` grep finds nothing,
match loosely instead: `... | grep -oE '(path|offset)[^,}]*'`; or export it,
`hermes -p reviewer sessions export <out>.jsonl --session-id <id>` then
`grep -oE '\\"path\\": ?\\"[^\\"]+' <out>.jsonl | sort | uniq -c`) and confirm it
read every code hunk and opened at least one file the changed code calls into.
A child that read only the brief and the first page of the diff returns
`findings: []` in seconds, and that is no review: the diff page cap hides the
code behind a large non-code hunk (a durations/lock/snapshot JSON file first in
the diff, or a generated one-line JSON schema in the middle, which alone can
push the diff past the read cap). For the latter, list the `diff --git` header
line numbers before the first dispatch and tell the child which range to skip
and at which line to resume (`read_file` offset past the generated hunk). Re-dispatch with the line where code starts, an instruction to page
the diff with offsets to its last line, and the named callee files and
module-level caches to open, then commit only that envelope. Name the code files as a numbered `REQUIRED reading (read_file each, full file)` list in the **first** dispatch, not as "files to open": a child given the same paths as soft context ran only `search_files` or read only the diff and returned empty, while the numbered required list was read in full on the next dispatch. On a deletion-heavy diff (most files `deleted file mode`), list every non-deleted code file with its diff line range up front (the prompt `record_review.py run` writes is that list) (drop tests/data files), and put that numbered list in the first dispatch as required reading: given only "focus on modified files", a reviewer opened 4 of 14 and returned empty in 30s. Ask for coverage in prose only and confirm it from the transcript's `read_file` offsets; never add a coverage key to the envelope, since the validator rejects any key besides `repo_root` and `findings`. When you named a
suspected candidate in the re-dispatch, grep its bound yourself (cache max,
close/`with` site) before committing, so the anchor row does not rest on the
child's self-report alone.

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
they are: a class outside C1..C6 is a false positive that the count has to see,
and quietly rewriting it into a compliant finding is what the closed list exists
to prevent.

### Step 5: Report

Print the validated envelope, then one summary line:

```text
perf-leak-review: <n> candidate(s) — C1:<n> C2:<n> C3:<n> C4:<n> C5:<n> C6:<n> (candidates, not verified by execution)
```

Zero findings is a result, not a failure — say `0 candidates` plainly. Every
finding carries `file`, `line`, and the quoted `evidence`, so the reader can go
to the line without re-deriving anything.

The report — the validated envelope and the candidate list above — is the
whole output. This skill runs nothing and hands off to nothing; whether a
candidate gets proven by execution is the reader's decision.

## Error Handling

| Error                                                                              | Recovery                                                                                                                                                                                               |
|------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| `--diff` absent, or its path missing or empty                                      | Abort and report it. There is no fallback: this skill cannot create a diff file (Step 1)                                                                                                               |
| `--repo` is not a directory                                                        | Abort with the path                                                                                                                                                                                    |
| Neither `Agent` nor Hermes `delegate_task` available on this host                  | Stop with the unverified-host message (Step 2); never review inline. With `delegate_task`, take the Hermes path of Step 2                                                                              |
| Reviewer wrapped the envelope in a ```` ```json ```` fence, or put prose around it | Strip the fence and extract the single JSON object; if there is not exactly one, report the raw output and stop. Observed on a third of live envelopes, so treat it as normal rather than as a failure |
| Validator exits 1                                                                  | Report its violation lines verbatim; do not repair the envelope                                                                                                                                        |
| Reviewer reports a class outside C1..C6                                            | The validator rejects it — report it as an out-of-list finding, which is a false positive                                                                                                              |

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
- **Six classes only.** Algorithmic complexity, concurrency, and security are
  out of scope by construction.
- **A diff of model-read text gets 0 by construction.** Skill files, rules,
  prompts, and agent docs have no loops or handles, so `0 candidates` there says
  nothing; their cost is context growth and slop, which no class covers. Never
  report that 0 as "the PR is clean" or write `Risk: docs only, no impact` on it.
  Measure the text axis yourself and give it its own anchor row: added chars
  (`git diff <base>...HEAD -- <dir> | grep '^+' | grep -vE '^\+\+\+ (b/|/dev/null)' | wc -l -m`:
  the three-dot form counts only what the PR adds since the merge base, and
  only the `+++` file headers are dropped, so an added line that itself starts
  with `+` still counts), the share landing
  in always-loaded files (`-- '*/SKILL.md'`), one-line paragraphs over 600/1000
  chars (`awk 'length>1000'`), rules repeated across files, and one person's
  session-operations lore mixed into team-shared text. A large number there is a
  scope question for the user (ship, shrink, or drop), not a pass.
- **The diff bounds what is read.** A leak in unchanged code the diff calls
  into (a loader that re-executes modules on every call, say) is not reported.
  When the user asked for a leak check rather than a diff review, pair this
  report with a measurement on both base and branch, so a pre-existing growth
  is not missed and is not blamed on the change.
- **Claude and Hermes hosts only.** The `Agent` delegation is verified on the
  Claude host and its `delegate_task` equivalent on Hermes (Step 2); the Codex
  host is UNKNOWN and the skill stops there rather than guessing.
