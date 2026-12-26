# Repo-wide sweep — perf/leak candidates beyond one diff

`perf-leak-review` is diff-scoped by contract: Step 1 requires `--diff`, and
the reviewer brief's read budget starts from the changed hunks. A request like
"check the whole repository for leaks" has no diff, so running the skill on it
changes its contract. This file is the procedure for that request — fan out
read-only reviewers per area, validate, and report **candidates** — without
pretending the result is the same thing as a diff review.

Nothing here is executed. The sweep ends at the reported candidate list;
proving any of them by execution is outside this procedure.

## Step 1: Size the repository, then ask once

```bash
git ls-files | wc -l
git ls-files -z <area> | xargs -0 cat | wc -l     # per candidate area
```

The per-area count concatenates every file into one `wc`, so it stays a
single total however many batches `xargs` splits the list into, and `-z` /
`-0` keep paths with spaces whole. (`xargs wc -l | tail -1` reports only the
last batch's subtotal on a large area.)

Then one `AskUserQuestion`:

- "Area hotspot sweep" — sampling per area, not exhaustive
- "Uncommitted diff only" — the skill's own contract (`git diff` to a file
  outside the repo, then `SKILL.md` Step 1)
- "Both"
- "취소"

When the request names one class and no diff ("check the harness for AI
slop"), only the area sweep answers it and it is read-only: state that mode
and the resolved root (for an agent harness, the directory that holds its
hooks, scripts and skill scripts) as the assumption and proceed instead of
asking.

Done when: the user picked a mode (or you stated it), and the area list with
line counts is written down.

## Step 2: Snapshot for the no-write check

Every artifact of the sweep (snapshots, brief, envelopes) goes under a scratch
directory **outside** the checkout. Refuse a scratch path inside it before
writing anything:

```bash
repo=$(git -C <repo> rev-parse --show-toplevel)
mkdir -p <scratch>/<run> && run_dir=$(cd <scratch>/<run> && pwd -P)
case "$run_dir/" in "$repo"/*) echo "scratch is inside the repo" >&2; exit 1;; esac
git -C <repo> rev-parse HEAD > "$run_dir/HEAD.before"
git -C <repo> status --porcelain > "$run_dir/status.before"
```

Done when: the scratch directory is confirmed outside the checkout and both
files exist in it.

## Step 3: Write the sweep brief to a file

Copy [`reviewer-brief.md`](reviewer-brief.md) verbatim into
`<scratch>/<run>/brief_full.md`, then append an adaptation block:

- There is no diff. Review **area X** (a directory list).
- Grep the area for hotspot patterns of the seven classes (loops around
  remote calls, acquisitions stored on `self`, module-level containers,
  unfiltered `load_all`-style fetches, `subscribe` / `on` / `setInterval`
  registrations, appends to a message list or prompt passed to a model call,
  and for C7 the brief's slop patterns, each with its own check).
- Before reporting, open the lifecycle sites the brief already requires —
  release, evict, unregister, the batched sibling.
- Name any **sibling container with a cap or TTL** in the same codebase: it is
  the strongest evidence that a missing bound is a bug.
- Surface a code comment saying a retention is deliberate (for example
  descriptors held to preserve POSIX locks) as such, not as a plain defect.
- Tools: Read, Grep, Glob only. Exclude tests, `node_modules`, and build
  output.
- Cap at about 12 findings per area; a false positive is worse than an
  omission.
- Echo the exact `repo_root`; the final message is one JSON object in the
  brief's envelope schema.

For a slop-only sweep, add instead of the hotspot line: report C7 only;
treat every line of the area as added (so "History in a comment" applies to
all comments); a script referenced only from a `SKILL.md` or `references/*.md`
has a production caller (the skill), so it is not test-only; for `*.patch`
files review only the `+` lines.

Each delegate's prompt is short: "First read `<brief path>` and follow it",
plus its area and the repo root. A long brief pasted into every prompt drifts
between copies; one file does not.

Done when: `brief_full.md` holds the verbatim brief plus the adaptation block,
and the per-area prompts reference it by path.

## Step 4: Fan out

Build the full area list first, then issue all `Agent` calls in one message.
Never dispatch a placeholder entry to fill it in later — dispatch is
immediate. Prioritize long-lived processes (servers, daemons, background
workers, UI stores) over one-shot CLI code. Areas that partition a large
mixed-language repository well: core runtime, servers/gateways, tools or
plugins, state/scheduling/daemons, UI renderer, desktop main process.

praxis's `fan-out-scope-gate` asks from the second delegation in a turn; the
Step 1 answer is the scope those asks confirm.

Done when: one delegation per area is running, and the count matches the
Step 1 area list.

## Step 5: Collect from the returned results

Rebuild each envelope from the delegate's **returned final message**, not from
progress or log streams — those may truncate long lines, and JSON parsed from
a truncated line fails. Strip a ```` ```json ```` fence if present (normal,
per `SKILL.md` Error Handling).

Done when: one parsed envelope exists per dispatched area, or the missing
areas are named.

## Step 6: Validate and spot-check

1. Merge the envelopes into one (`repo_root` is the same for all) and run the
   skill's validator: `"${CLAUDE_SKILL_DIR}/validate_findings.py" < merged.json`.
   Report rejections verbatim; do not repair them.
2. For each finding, check its `evidence` string appears within ±3 lines of
   its `file:line`.
3. For the top candidates, re-grep the container or handle repo-wide
   (excluding tests) for `delete` / `pop` / `clear` / `close` / unregister
   yourself, and record the grep scope.
4. No-write check against the Step 2 snapshot — both must hold:
   `git -C <repo> status --porcelain | diff <scratch>/<run>/status.before -` is
   empty, and `git -C <repo> rev-parse HEAD | diff <scratch>/<run>/HEAD.before -`
   is empty (a delegate that commits leaves a clean status but moves `HEAD`).

For step 2, match a short prefix of the evidence after the C7 pattern name
(strip a leading diff `+`), since reviewers append explanations to the quoted
line.

Done when: the validator result, the evidence check, the re-grep scope for
each top candidate, and the no-write diff are all recorded.

## Step 7: Report

- **Top:** the scope ("area sampling, not exhaustive"), "candidates, not
  executed", and any dispatch slip (a missing or re-run area).
- **The skill's summary line:**
  `perf-leak-review: <n> candidate(s) — C1:<n> C2:<n> C3:<n> C4:<n> C5:<n> C6:<n> C7:<n> (candidates, not verified by execution)`.
- **Priority table:** candidates on a long-lived process **and** whose absence
  of release you re-confirmed (state the grep scope).
- **The rest**, grouped by class and marked reviewer-only.
- **A class with 0 findings gets a scope caveat** — sampling is not absence.
- For C7, split the priority table by what you re-read (dead branch after an
  exit, assert on a value built the line above, return value every caller
  drops) from reviewer-only groups. Flag "History in a comment" hits that
  explain why a gate exists through the incident that motivated it: those
  need a keep-or-rewrite call, not blind deletion.
- Report only; fix nothing unless asked, and say the fix is available.
- Attach the validated merged envelope. That is the end of the sweep — it
  offers no follow-up execution.

Done when: every finding in the merged envelope appears in the priority table
or in the reviewer-only groups.

## Step 8 (only when asked): fix the C7 findings

- Cut the worktree from fresh `origin/<base>`, not from the live checkout: a
  harness checkout usually carries other sessions' uncommitted edits, and a
  branch cut from it ships them. A finding that exists only in that
  uncommitted state is fixed in place there and reported as outside the PR.
- Two commits: dead code and tautologies (behavior can change), then
  history-in-comments (text only). History rule: drop issue and PR numbers,
  dates, names and incident narration; keep the reason as a present-tense
  rule. Leave strings a session or user reads at run time (briefs, gate
  messages) alone: they are not comments.
- Before keeping an assert as "the real guard" when deleting its tautological
  siblings, check where its subject comes from: an assert on a module-level
  literal (or a value imported from one) can never fail and is the same C7.
  Keep only checks on values computed from input or the environment.
- After fixing the reviewer-cited history comments, grep the whole tree once
  for the pattern (`#[0-9]{3,}`, dates like `11/27`, `20xx-xx-xx`,
  "no longer", "as before"): reviewers sample comments, and each miss found
  later costs a push.
- Prove behavior did not change by running the origin/main copy
  (`git show origin/main:<path> > <scratch>/<name>.old.py`) and the new file
  on the same fixture and diffing the output, plus a positive control that
  makes the changed check fire (an oversized file, a relabeled row). Compare
  lint counts per file base vs new instead of reformatting files the repo
  never formatted.
- Start the merge-gate `record_review.py run` right after the first push,
  before the anchor and the merge ask: on a slop-removal PR the reviewer
  judges the PR's own surviving lines, and a hit then costs one more push
  plus re-recording every head-bound run.

## Another axis: capability fit

The same fan-out skeleton answers a different question — "can a new
framework absorb every existing hand-written unit (providers, runners,
plugins, adapters)?" — whose output is a verdict per unit, not a defect list.
What changes:

- **Freeze a snapshot** (`git -C <repo> fetch origin <base>`, then
  `git archive origin/<base> <paths> | tar -x -C <scratch>/<run>`, short SHA
  recorded beside it), so every reviewer grades the same tree.
- **Write the capability spec yourself before dispatch**, from the schema
  (enums and unions per slot), the extension contract (what custom code may
  and may not change), and the framework's design docs. Open the
  implementing class of each enum value before writing "not supported" — a
  wrong spec line propagates to every reviewer.
- **Define the verdict classes in the spec** so reviewers grade alike, e.g.
  `DECLARATIVE` (fits the vocabulary) · `CUSTOM_OK` (needs extension code,
  nothing fixed blocks it) · `KERNEL_GAP` (blocked by a fixed-skeleton limit;
  name each gap with a short kebab id, seeded in the spec) · `OUT_OF_KERNEL`
  (not this kind of workload). `UNKNOWN` instead of a guess.
- **Balance batches by lines, not by count**: compute non-test LOC per unit
  and greedy-pack into at most ~10 bins (one huge unit gets its own bin).
- **Aggregate in code** — verdict counts, units per gap id, the `UNKNOWN`s —
  and check the unit count equals the dispatched list; re-dispatch only the
  missing ones once. Then open the evidence lines for every `OUT_OF_KERNEL`
  verdict and the top gap ids yourself before reporting.
