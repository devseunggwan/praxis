# Hook development: precision, corpus replay, transcript gates

The checklist for changing how a hook decides its verdict
(`hooks/<role>/<name>/impl.py` + `spec.md` +
`tests/hooks/<role>/test_<name>.{sh,py}`). The mechanics of adding a hook —
layout, manifest, wrapper build, INDEX row, canary — are in
[CONTRIBUTING.md → Adding or modifying a hook](../CONTRIBUTING.md#adding-or-modifying-a-hook);
this file covers how to show the new decision is right before a reviewer asks.

An issue that proposes a hook change is usually the approved plan already:
problem, proposal, expected effect, verification plan, one PR of scope.
Carry out that plan; do not plan it again.

## 1. Before proposing a new gate

Prove the gate is missing and that it can be precise, before writing a spec.

- **Check what already runs.** Read `hooks/manifest.json`, not a copy of it
  elsewhere: a hook with no `hosts` runs on every host, so an existing gate on
  the same tool may already cover the case. Send that gate one payload it must
  block as a positive control before claiming a gap.
- **Replay the real calls before writing anything.** Feed every recorded call
  of the gated tool to the draft impl and hand-label each fire against what
  the call actually was. For a question/menu gate, that means every
  `AskUserQuestion` `tool_use` in `~/.claude*/projects/*/*.jsonl`: build the
  PreToolUse payload from its `tool_input`, pipe it into `impl.py`, count a
  fire on rc 2 or any stdout/stderr, and print the question tail, the option
  labels and the user's answer (the matching `tool_result`) for each fire.
  Count distinct questions: retried calls repeat rows. On a Hermes host,
  [`scripts/replay-clarify-corpus.py`](../scripts/replay-clarify-corpus.py)
  `<impl.py>` does the same over every `clarify` call in
  `$HERMES_HOME/state.db` and its profiles; its per-fire lines quote real
  questions, so publish only the totals and your labels.
- **Measure what an existing gate does on Hermes** before proposing to keep,
  narrow or drop it:
  [`scripts/hermes-gate-effectiveness.py`](../scripts/hermes-gate-effectiveness.py)
  counts each gate's interventions and what the agent did next (identical
  re-issue, ack-only, edit, changed, abandoned). Identical re-issues are
  ceremony unless the gate reads a file the command names.
- **Label against context the text does not carry.** A text-only detector
  cannot see repo visibility, branch ownership, or whether the rules require
  the ask. A gate meant to flag "unnecessary" asks therefore tends to fire
  mostly on asks the rules demand (a write to a public repo, a change to
  someone else's PR).
- **Stop rule.** If most fires are asks the rules require, drop the gate and
  report the replay numbers in the issue instead of shipping a noisy
  advisory. The numbers follow the
  [recurrence-evidence format](../CONTRIBUTING.md#evidence-and-sunset-review).

## 2. Orient on the existing hook

- Read `impl.py`, `spec.md` and the test file in full before editing. The
  spec's behavior table and its "why" paragraphs are the contract: every
  behavior change edits a table row and adds a paragraph citing the corpus
  numbers (§6).
- Check the issue's prerequisites merged and that no open PR already covers
  it (`gh pr list --state all --search "<hook-name> <keyword>"`).
- An issue's simulation numbers were measured against an older baseline.
  Re-measure on current `origin/main` before reporting the PR's effect.
- **A change that relaxes what a rule demands** (for example, one answer
  covering several merges) also touches every surface that states the old
  rule: `ETHOS.md`, the checklist text in `hooks/_lib/block_message.py`,
  sibling specs, and the skill that teaches the procedure. `git grep` the old
  phrasing — in this repo and in any rule files you keep downstream — before
  calling the change complete.

## 3. Enumerate the input surface

Run the [`surface-enumeration`](../skills/surface-enumeration/SKILL.md) skill
before writing code. For a gate that parses shell text, the surface includes
at least:

- quoting: single, double, `$'…'`
- escapes
- nested expansions, and separators inside them
- command position vs argument position
- unterminated constructs
- newlines and heredocs
- arithmetic `(( ))`

## 4. Precision rules

- **A false block is the serious defect** for a gate that blocks: exit 2 on a
  command the shell would run fine. A miss is acceptable.
- **Inverted for a new release path on a consent gate** (merge, external
  write): a false release — an action the user never approved — is the
  serious defect, and a missed release (one more ask) is acceptable. See §7.
- When the parser cannot find where a construct ends, pass the whole command
  through instead of guessing.
- If the change uncovers a path the old blanket pass-through used to hide,
  close that path in the same PR and say so in the report.
- Segment-splitting gates already accept one false positive: an earlier
  segment's side effect, as in `touch a.x; ls *.x`. Use it as the precedent
  for a similar case, and record the decision in `spec.md`.

### Security invariant for gates that probe the shell

A span replayed to `zsh -c ': <span>'` must never contain an executable
`$(…)`, backtick, or `(e:…:)` glob qualifier outside single quotes. Pin it
with a side-effect test: run the hook on a span whose substitution would
create a file, then assert the file does not exist.

### Gate design recipes

Each list below is what review rounds found one shape at a time in a first
implementation. Put every shape in the first commit's fixtures, so review
does not spend a round per shape.

#### Narrowing a Bash gate to an allowed shape

For a change that lowers an ask to advise (or pass) only for a safe argv
shape. This opens a release path, so a false release is the serious defect.

- **Reject on raw characters first.** If the raw command holds `<`, `>`, a
  backtick, a backslash, `$(` or a quoted `#`, keep the whole command on the
  old path. The shell passes words after a redirection to the command
  (`> /dev/null --force`); the tokenizer splits `&>` at `&`; commands inside a
  substitution, process substitution or heredoc are never a command start;
  a backslash continues a line or escapes `#`. Count these characters in the
  target rows first, and pin a quoted plain argument
  (`--title "feat(x): y"`) as still allowed.
- **Relax whole commands, not segments.** Allow only a command that is
  exactly `<step>` or `cd <dir> && <step>`. A second step, `;`, `|`, `||`,
  `|&`, `&|`, a trailing `&`, `{ ...; }`, `cd` with options or two `cd`s keep
  the ask. A per-segment rule also releases commands the detector never sees
  (`timeout 600 gh pr merge`, `xargs gh pr merge`, `(git push origin main)`,
  `bash -c`), which the dropped ask had covered by accident.
- **Match the command word literally** (`git`, `gh`). Do not run it through
  `strip_prefix`: that drops `VAR=` assignments, `env -S` and absolute paths,
  which change what runs. Allowlist the argv (known options, positional
  count, remote); anything else asks. Only after the character check passes,
  read a `#` token as the start of a comment, so ack markers still work.
- **Check characters before a configurable regex.** A user pattern such as
  `^.+$` admits `+main` or `x:main` when the default pattern only rejected
  them by accident. Validate the branch name against a fixed character set
  (no `HEAD`, `refs/`, `..`, trailing `.`, `/` or `.lock`) through
  `hooks/_lib/_branch_names.py`, then apply the pattern; pin loose patterns
  as fixtures.
- **Host-specific relaxation** reads `_hook_runtime.member_host()`. Test it
  in-process under `set_member_host(...)` with every other host and `None`
  parametrized as still-asks, and check `member_host() is None` right after
  the first call (a second call would reset it and hide a missing cleanup).
- **Replay every Bash command on both sides, one process per side**: both
  `hooks/_lib` copies use the same module names, so one process mixes them.
  Save the deduplicated command list on the first run; transcript caches are
  pruned between review rounds, and later heads must be measured on the same
  input. Pass when no row moves from advise/pass to ask and every changed row
  is an allowed shape.

#### Judging per segment instead of the whole command

For narrowing "a marker anywhere and not read-only, so ask" to "a marker
bound to the segment it acts on", to cut false positives.

- **Tokens have lost their quotes.** A marker the raw-text regex found as
  `"prod"` arrives as `prod`, `--stage=prod` or `ENV=prod`. Re-check per
  token: the bare value, the value after the last `=`, case-insensitive.
- **Order carries meaning.** A marker before a remote segment
  (`cd prod-x &&`, `K=prod-x;`) or in its pipeline asks; one only after every
  remote segment is quiet. Fall back to whole-text judgement where order
  cannot be trusted: substitutions, heredocs, loops, functions, `trap`,
  `coproc`, a trailing `&`, or a marker that no segment holds. Search these
  keywords in every token, not only the first (`builtin trap`, a function
  inside `{ }` or an `if` body), and print real `safe_tokenize` output for
  each candidate shape before writing its fixture.
- **Write "local" as a closed allowed shape, not a deny list.** Git decides
  what it runs outside the subcommand: global options (`-c`,
  `--config-env`, `--exec-path`, `--git-dir`), the environment (`GIT_*`,
  `HOME`, `XDG_CONFIG_HOME`, pager, editor) and an earlier `git config`.
  A deny list loses one more path per review round. A git segment is local
  only when nothing but `-C <dir>` precedes the subcommand, no
  `--upload-pack` (or an unambiguous prefix of it) follows, the command
  assigns no variable anywhere (`VAR=`, `VAR+=`, after `env`, `export` or
  `declare`), and every other non-read-only git segment is local too.
- **Leave out of "local" whatever overwrites files or spawns programs**:
  `cp`, `tee`, `ln`, `git clean`, `rebase --exec`, `apply --unsafe-paths`.
  An exception for redirecting to a file must exclude `/dev/tcp/` and
  `/dev/udp/`, which bash opens as sockets.
- **Read every ask-to-quiet row by hand.** Before widening a marker to win
  one back, count quiet-to-ask on the same corpus; when that is large, record
  the row as an accepted loss with its count in the spec and PR body.
- **After each review fix, rerun the replay** and check the changed rows are
  a subset of the rows you already read. Give each fix one mutant that
  disables it and one that over-matches; assert each mutation's old string
  occurs exactly once (`src.count(old) == 1`), and let the script rerun a
  named subset.
- **When the same class of bypass returns in a second round**, measure two
  variants before asking for another round: a closed allow rule, and dropping
  the class from "local" outright. Report each one's issue replay, corpus
  changes and attack-shape results side by side as the choice.

#### Dropping read-only and prose shapes

For removing markers from tokens that name no target (prose flag values,
read-only query payloads, `--help`, read verbs).

- **`--help` is harmless only on a CLI.** On an interpreter or runner
  (`bash x.sh --help`, `python3 x.py --help`, `env`, `npx`, `make`) it is
  passed to code. Put the marker in an earlier segment in that fixture; a
  marker in a file name is not one on `main` either, so it proves no RED.
- **A read statement can still act through a function**:
  `SELECT pg_terminate_backend(...)`, `setval`, `SYSTEM$CANCEL_QUERY`.
  Refuse server-acting function families (`pg_*`, `set_config`,
  `nextval`/`setval`, `lo_*`, `dblink*`, `SYSTEM$*`, `dbms_*`, `xp_*`,
  `sp_*`, `sleep`) and pin `count(*)` as quiet.
- **A quieted producer piped to a remote consumer still asks**
  (`<prod query> | kubectl apply -f -`); `| tee out.txt` stays quiet.
- **A value holding `$(...)` or a backtick is not prose.** Exclude it from
  prose stripping itself; a guard that only skips the read-only shortcut runs
  too late.
- **`|&` is a pipe.** Every segment helper and the whole-command read-only
  early return must split on it. Write that fixture with a read-only
  producer; a wrapper producer is not read-only anyway and hides the path.
- **Check the reviewer's premise first**: run the exact command on `main`
  and the previous head. If both already ask, add a guard test and change
  nothing else.
- **RED against the previous head's impl**, not `main`: `main` has no
  stripping, so every still-asks case passes there.

#### Env-enabled extension points

For a gate that calls an executable the host names in the hook environment
and hands it part of the decision.

- **Unset means byte-identical to `main`.** Check the variable first in the
  new branch; without it, a sibling gate does not even load the shared
  module. An allow/deny replay cannot show this;
  [`scripts/merge-gate-byte-identity.py`](../scripts/merge-gate-byte-identity.py)
  compares reason strings and the sibling check's stdout byte for byte, and
  its `--control` run is the positive control.
- **Bound the call by the group budget**:
  `timeout = min(cap, remaining_budget(cap + margin) - margin)`, and refuse
  rather than call below `MIN_SUBPROC_BUDGET_SEC`. The dispatcher runs a
  Bash group under one deadline.
- **Two gates, one decision, one call.** Keep a public decision function in
  the owning impl, and record its result (refusals included) under the state
  lock, keyed by `(session_id, tool_use_id, target)` with a short TTL. A
  missing id refuses. Test "one call" in both gate orders.
- **Spend a one-shot token under the lock**, and re-open it only when the
  spending call's `tool_result` is `is_error` (Hermes re-issues a command
  under a new call id after another gate blocks it). Refuse when the lock is
  not held. Bound its timestamp both ways (`math.isfinite`, and
  `-skew <= age <= retention`): a future or NaN time outlives the record of
  its spending.
- **Target only what the command names, as `gh` resolves it.** Collect every
  repo form (`--repo`, `--repo=`, `-R`, `-Rx`, a PR URL) and call only when
  they all agree: `gh` prefers the URL over `--repo` and takes the last
  `-R`. Read a URL's host and first two path parts, and refuse a host the
  contract does not carry (`-R host/o/r`, an exported `GH_HOST`).
- **Every failure refuses.** Catch all exceptions in the decision function:
  the gate is `@fail_open`, so a leaked exception is a release.
- **Surfaces in the same commit**: the README count of hooks with a variable
  (`check-plugin-manifests.py` fails otherwise), both specs,
  [`bypass-vars.md`](bypass-vars.md) (say it is not an opt-out), the adapter
  paragraph in `ARCHITECTURE.md`, and the bridge probe in
  [`hermes-adapter-dev.md`](hermes-adapter-dev.md).
- **RED** in a detached `main` worktree with only the new `_lib` module,
  tests and fixture generator copied in, so both gates are `main`'s.

#### Merge prerequisites in merge-gate

For "the harness makes sure X ran before a merge".

- **Add an opt-in check module to `merge-gate`**, off unless its variable is
  set: that covers every `gh pr merge` on every host the gate runs on.
- **Evidence is a record file, not prose.** A recorder writes it in two
  steps: `prepare` stores the PR head and a diff hash, `commit` checks both
  are unchanged and the result validates, then writes a record keyed by host,
  owner, repo, PR and head. Grading a written line lets a line stand in for
  the run. A push moves the head and asks again. Share the path rule through
  one `hooks/_lib` module.
- **Gate on "ran at this head"**, not on the findings, unless the user chose
  otherwise: a read-only reviewer's candidates are often false positives.
- **Wiring**: run it before the approval check (so a host approval is not
  spent first), check the variable on the first line of `main()` and pin
  "no `gh` call when unset", and deny when the target cannot be resolved
  while it is on.
- **Tests with a fake `gh`** first on `PATH`: no record, record at the current
  head, record at an older head only, variable unset, unresolved target,
  `--help`, a chained merge, and a recorder that refuses a moved head or a
  changed diff.

#### Merging several hooks into one

For folding hooks into one entry point plus check modules without changing
any verdict.

- **Keep each check module's runtime identifiers byte-identical**:
  `rule_name`, `_HOOK_NAME`, `_PREFIX`, fire ledger names, spec paths in
  messages. Exclude the modules from any bulk rename and confirm with
  `git diff -U0`; a renamed identifier splits fire counts and reasons
  silently.
- **Call each check unwrapped** (`getattr(main, "__wrapped__", main)`), or a
  fire is recorded once per check, and fold verdicts the way the dispatcher
  does (first deny, else first ask, all stderr kept).
- **Separate host timeouts become one.** When standalone, the entry point
  sets a shared deadline below the manifest timeout; each check uses
  `min(limit, remaining_budget(limit))` with the floor
  `min(limit, MIN_SUBPROC_BUDGET_SEC)`, or a check whose own limit is below
  the shared floor never runs. Tie the manifest timeout to the entry
  constant in a test.
- **Prove the budget in-process**: shrink the timeout constant, put slow
  `gh`/`git` stubs on `PATH` that take the worst path, and revert only the
  check modules for RED.
- **`_hermes.HUMAN_APPROVAL_HOOKS` is per hook name.** Once the merged hook is
  listed, every ask it emits is a human prompt; pin that only one check
  emits an ask.
- **Tests and scripts that glob `*/impl.py` miss check modules.** Grep the
  old hook names across the repo, and keep a legacy-path fallback in replay
  scripts so older checkouts still replay.
- **Prune split suites**: drop copied cases for triggers the check has no
  code for, and move "never denies" cases to the suite of the hook that
  still owns the trigger.
- **Measure speed and memory against `main` with the same harness** and a
  `gh` stub that exits 1 at once, and report `main`'s numbers beside the
  branch's; growth that `main` shows too is not the PR's.

## 5. Tests and the real-shell check

- Write each new case as a single-quoted bash string, so the hook receives
  the command exactly as written.
- Keep the old expectations. Change one only when the new rule deliberately
  flips it, and explain the flip in a comment.
- **Check every new case against the real shell.** Write the exact string to
  a script outside the repository from bash, so no second quoting layer can
  break a case that contains `'` —
  `{ echo 'setopt nomatch'; printf '%s\n' <literal>; } > <scratch>/case.zsh` —
  run `zsh -f <scratch>/case.zsh` from a fixture with the same file layout,
  and label it: agree, deliberate MISS (zsh aborts, gate passes), or
  deliberate FP (gate blocks, zsh runs). Document every MISS and FP in
  `spec.md` as a trade-off.
- To probe `main` without checking it out, pipe a
  `{"tool_name":"Bash","tool_input":{"command":…},"cwd":…}` payload into the
  `impl.py` of an extracted main copy (§6) with `SHELL=$(command -v zsh)`.

## 6. Corpus replay: main vs branch

The effect section of the PR body is these numbers, not adjectives.

1. **Main copy.** `D=$(mktemp -d) && git archive origin/main hooks | tar -x -C "$D"`.
2. **Load both.** Import `impl.py` from `$D` and from the worktree with
   `importlib.util.spec_from_file_location`; tests and replays call the
   internals directly.
3. **Corpus.** Stream `~/.claude*/projects/*/*.jsonl` and pair each tool call
   with its `tool_result`. For a glob gate, keep the Bash calls whose result
   matches `\(eval\):\d+: no matches found: (\S+)` — those are the real
   failures the gate exists to catch. If several config dirs link to the same
   `projects/` dir, glob only one, or every row counts N times. On a Hermes
   host also stream `~/.praxis/cache/hermes-transcripts/*.jsonl` (under
   `$PRAXIS_HOME` when set): calls made under Hermes are recorded only there.
4. **Static coverage.** For each row, run each side's pre-probe pipeline
   (pass-through checks → segments → candidate spans) and count how often
   the failed pattern is a candidate.
5. **Regressions.** List the rows `main` covers that the branch drops. The
   list must be empty, or each row explained.
6. **Live run.** Feed the targeted rows to both hooks, only where the row's
   `cwd` still exists, and count rc 0 vs rc 2. Report rows whose `cwd` is gone
   as `cwd_gone` rather than dropping them silently.

**For a decision change, replay every recorded call of the gated command**,
not only the targeted rows. Write the transcript lines preceding each call
(tail-capped at the gate's scan limit) to a temp file, call the gate's
decision function on both sides with the gate's advisory env var unset, and
report `{transcripts, calls, same, deny_to_allow, allow_to_deny, errors}`
with every changed row listed. Zero changes plus green release fixtures means
the new path opens only for the new shape; say exactly that in the spec and
PR instead of implying real-world coverage.

For the merge gate this replay is
[`scripts/replay-merge-gate-corpus.py`](../scripts/replay-merge-gate-corpus.py)
`<worktree>`, which also prints the last question and answer before each
changed row.
[`scripts/verify-gate-change.sh`](../scripts/verify-gate-change.sh)
`<worktree> <out-dir> [<session.jsonl> <main-checkout>]` collects the
`run-tests.sh` log, this replay and an optional session replay on main and
branch in one run at the committed head, each log headed by the SHA it
measured. For a path that only an environment variable turns on, also show
"unset changes nothing" with
[`scripts/merge-gate-byte-identity.py`](../scripts/merge-gate-byte-identity.py)
(Gate design recipes, *Env-enabled extension points*).

- **Read every `deny_to_allow` row by hand**: was a real briefing shown and
  approved? Widening the text a gate reads (every question, not only the
  merge ask) collects keywords from unrelated questions and releases on
  answers that approved nothing; limit a widened input to text about the
  merge's target PR.
- **Reproduce a live block before fixing it** with
  [`scripts/replay-session-merges.py`](../scripts/replay-session-merges.py),
  which feeds the session's recorded merge commands, `--repo` included, so
  verdicts that depend on the repo or an earlier `cd` reproduce (`--cut`
  builds its own command and cannot). Change code only once every replayed
  verdict matches the live one.
- **Find the failing step, not the message.** Call the gate's internal steps
  (`_latest_ask_answer`, `_ask_decision`, `_pr_sections`,
  `_briefing_item_count`, `_merge_target_repo`, …) on the same cut; one deny
  message comes from several steps.
- **Copy a Hermes transcript out of `~/.praxis/cache/`** the first time you
  reproduce from it: after a context compaction the bridge rewrites it, row
  numbers move, and the same cut lands elsewhere and looks like a regression.
- **Counts that move between review rounds**: run the previous head
  (`git worktree add --detach`) on the current corpus before blaming the
  code. Equal numbers mean the corpus changed; re-measure both sides on your
  saved copy.

## 7. Transcript-reading gates

Gates such as `merge-gate` (briefing and approval checks)
decide from the session transcript: what the assistant wrote, what the user
answered, which calls ran. Parse conservatively: when the answer or the
briefing shape is ambiguous, do not release.

**One decision, one parser.** When a sibling gate must agree (a prompt gate
skipping its ask exactly when the briefing gate releases), expose a public
function from the owning `impl.py` and load it in the sibling with
`spec_from_file_location` (the pattern `early-stop-advisory` uses). On a
consent gate, wrap the call so any exception or unreadable transcript returns
"not approved": the gate keeps asking, whereas the owner's `@fail_open`
contract would release on a crash.

**Counting earlier calls in the turn.** When PreToolUse fires on Hermes, the
transcript already holds the current call and any later blocks of the same
assistant message; under Claude Code it does not. A gate that counts the
turn's earlier `tool_use` blocks drops candidates from its own block on,
matched by the payload's `tool_use_id`, but reads `tool_result`s from the
whole turn. The bridge and the rebuilt transcript both take ids from
`_hermes.tool_use_id`, so the match holds.

### Adversarial checklist for approval and briefing parsers

Hand this to the reviewer and pin each item as a denying test. Each one was a
false release in a first implementation.

- **Section headings.** Count only markdown headings, or lines bold from end
  to end; a bold lead inside a bullet (`- **Risk**: #999 …`) is an item that
  mentions another PR. Skip lines inside ``` / ~~~ fences — a
  `# then rebase #999` shell comment reads as a heading — and close a fence
  the CommonMark way (a bare run of the opener's character, at least as
  long). A heading names a PR only when it names exactly one PR: test all of
  the heading's refs, not their intersection with the approved set, or
  `### PR #833 / PR #1001` is cut down to #833's section. The first per-PR
  heading fixes the section level; a deeper sub-heading is content of its
  section, and a shared trailing block (`### Common`) is credited to no PR.
  Score each PR on its first section only, so fragments cannot add up to a
  briefing.
- **The ask.** A list of PRs before "merge" is a merge ask only when merge is
  the predicate and the ask ending follows it directly. Prep or status
  questions ("re-run CI before merging #A and #B?", "queue it for merge?")
  do not count.
- **The last question wins.** A reply naming no PR (`ok`, `yes`) answers the
  turn's last question. Credit it to the merge ask only when that ask is the
  last ask sentence of the turn; a trailing "rebase first?" or "or just #833
  for now?" is what it answers.
- **Only AskUserQuestion results are answers.** Match a `tool_result` to an
  `AskUserQuestion` `tool_use` by `tool_use_id` before reading `"q"="a"`
  pairs from it; a Bash or Read output that prints such pairs otherwise
  stands in for the user.
- **Results carry several pairs.** Read every pair: a refusal on any of them
  voids the result, and only a pair whose question is the merge ask (or whose
  label names the PRs) decides. An approval on an unrelated question
  ("clean up the worktree too?") must not approve a merge.
- **Free-text answers.** Parse a free-text ("Other") label whole, the way a
  typed reply is parsed, not only the lead before the first `—` or `,`.
  Require every sentence of the reply to be PR references plus approval
  words: a deferral or precondition need not cite a number ("look at the
  second one tomorrow. merge all", "run CI once more. ok"). Cap the reply at
  a few hundred characters before parsing; a long reply is not a bare
  approval.
- **Bare numbers.** Users approve as `98, 1118 merge` with no `#`, so a
  reply-only regex accepts bare numbers, while briefing text keeps requiring
  `#`/`PR` so `CI 10/10` is not a PR. Read bare numbers as PRs only in a reply
  with no `#N`/`PR N`: beside one, a bare number is an ordinal
  (`1 — #833, #999 merge`) and must void the reply, not name PR #1.
- **The command.** Release only a command that is the merge alone, with an
  explicit number (one command start in total). `cd <other> && gh pr merge N`
  and a `GH_REPO=`/`GH_HOST=` prefix retarget the repo invisibly to `-R`
  parsing; loops, chains of merges and numberless merges stay out. A `cd`,
  `pushd`, `popd` or `export GH_REPO=` issued as an earlier call persists into
  the merge call, so after one since the briefing window opened, release only
  a merge whose `--repo` matches the repo the window's probes named.
- **Regex cost.** Two adjacent optional whitespace runs (`pr\s*#?\s*`)
  backtrack quadratically, and an exception or timeout inside a `@fail_open`
  gate is a release. Write `pr\s*(?:#\s*)?` and time each new pattern on a
  50k-character adversarial input.
- **Consumption.** One answer releases each listed PR once, in order; a merge
  outside the set, or a repeat, ends it. Read executed merges from clean
  `tool_result`s only and count every clean call containing a merge, chained
  or conditional ones included (`gh pr merge 1001 && echo done`). Do not
  reuse a blocking gate's "executed merges" helper as-is: it drops chained
  merges to fail open, which on a release path is a hole — add a flag
  (`include_skippable=True` in `merge-gate`'s briefing check) instead.
- **Widening what the gate reads.** When a change widens the input (the
  question text, say), write these deny fixtures first: a question answered
  with a hold; a refused question (an `is_error` result with no `"q"="a"`
  pair, so read the whole result block); a question naming a PR that has no
  section; and a count phrase ("merge the two") whose count differs from the
  PRs the answer names. A `tool_result` answer does not close the window the
  way a user message does, and the first merge has no answer check, so these
  four release directly.
- **A new parser.** Normalise the way the parser it is compared with does
  (lowercase `owner/repo`; GitHub matches it case-insensitively). Read only
  the lines that hold the decision: a section's repo from its heading, not
  its body, which may cite another repo's PR with the same number. Extend
  sibling regexes that accept the same vocabulary together.
- **Another release path.** Widen a deny onto another release path only
  within the issue's scope. That path also reads briefings an earlier merge
  in the turn consumed and sub-headings inside another PR's section; pin both
  as allow fixtures, checked to allow on `main`, before widening.

Before choosing vocabulary, mine real replies: scan short user messages near
merges in the corpus and sort them into approvals ("merge both", "merge all")
and look-alikes that are not ("merged both", "brief 41 and 47 separately",
"merge from 1316 on"). Keep the non-English phrasings the corpus actually
contains.

### Pairing an approval reply with the turn before it

For reading a numbered or lettered answer against the question list of the
turn it answers.

- **Replay the reporting session first** with
  [`scripts/replay-session-merges.py`](../scripts/replay-session-merges.py)
  and print the answer text and the internal steps on the blocked row: real
  questions are shaped differently from the issue's example.
- **Deny fixtures for the first implementation**:
  - later text in the same reply wins: another item that names the PR without
    approving, unindented text after the list, or text before the first item
    (a quoted question list included) voids the list answer;
  - pair only a plain merge question; one with hold, defer, before, after,
    rebase, rerun, delete or "or" is not a merge ask, and within one item the
    last question wins (`Approve merge? Or wait?`);
  - a question that names no PR belongs to the target PR only when the turn
    names no other PR;
  - count only top-level markers as items (a sub-list belongs to its parent),
    and start a new list where the numbering goes down;
  - strip PR references per item, not from the whole reply, where a list
    number equal to the PR number would vanish;
  - an item that names another PR, even as a bare number, is not an approval;
  - text after the question is part of it (`Approve merge of #N? Only after
    the release.`), option bullets under it are not;
  - a dot inside a URL does not end a sentence; mask URLs before extracting
    the ask;
  - a later numbered hold on a re-asked question retracts the earlier
    approval;
  - a negation in a reply item outranks a trailing `ok`;
  - a letter answer reads only the lead of its option line (`A: merge`),
    matched whole against a closed phrase set; two option lines with the same
    letter refuse.
- **Cost.** Sentence regexes can be quadratic on long lines without a
  sentence end: cap the line length before calling one per item, and time
  each on a 50k-character input (the hook timeout is seconds).
- **Grep the impl for a new constant name** before adding it: a later
  definition with the same name silently replaces it.
- **One helper for every caller** (window extension, exclusions, the
  follow-up merge check, the hold check), so all of them pass the same turn
  and target.

### Release paths that replace a human approval window

For skipping a human consent prompt when the chat already approved the
merge. A false release is a merge nobody approved; a missed one is one more
prompt.

- **Write a separate, stricter reader**; do not reuse the deny side's. The
  whole message, PR references removed, must be approval tokens, and it must
  either name the PR with a merge word or answer a last question that is a
  plain merge question for that PR. Return the index of the approving entry,
  not a bool.
- **"Plain merge question" is a closed word set**: no other PR number, and
  every remaining word on a short allow list. Normalise the question first
  (a literal `\n` back to a newline, list markers and bold lead-ins removed,
  PR URLs read as `#N`, `name#N` as a PR reference), and apply the same
  normalisation in every reader of that sentence.
- **After the question, accept a closed tail only**: option lines, one reply
  instruction from a closed vocabulary, and host status lines matched by an
  environment regex (`PRAXIS_MERGE_ASK_TRAILER_REGEX`, none when unset).
  Tests unset that variable at the top and set it per case.
- **A picked option label or AskUserQuestion answer must be an approval
  whole**: `A: Approve, only after CI passes` is not one.
- **The approval must be the last human message** before the merge: a short
  `hold` to a re-asked question names neither the PR nor a merge.
- **A question that names no PR** targets one only when the answered turn
  names exactly that PR.
- **URL masking must not eat the question mark** after `.../pull/N`.
- **Bind the repo from what the user read before answering**: the PR must be
  named with exactly one repo between the last merge and the approval, and
  the merge command's repo must equal it. Text after the approval does not
  count.
- **Changing a reader the deny side shares** needs a replay with
  `scripts/replay-merge-gate-corpus.py . --base-ref <before>` showing no
  deny-side change.
- **Count releases and attribute each one** to the message that released it.
  On each guard change, count the lost rows by the guard that rejected them;
  that shows an over-tight guard at once. When a review fix collapses the
  release count, measure and ask before pushing it.

### Fixtures and RED proof

- Generate fixtures with
  [`tests/fixtures/merge_gate_fixtures.py`](../tests/fixtures/merge_gate_fixtures.py)
  (helpers for user text, assistant text, Bash `tool_use`, `tool_result`,
  `AskUserQuestion` with a `"q"="a"` result, a six-item briefing section):
  add a `CASES` entry and run it to write
  `tests/fixtures/<gate>-<case>.jsonl`. Pin each case in the gate's test as a
  pass/deny pair — for the merge gate,
  `run_merge_escalation_case "<name>" "<yes|no>" "" "<fixture>" "<command>"`.
  Name each PR in one reference form per fixture (`owner/repo#N` or a
  `/pull/N` URL), so a broken regex for one form cannot pass on the other.
- A change that widens what a gate allows ships a "same shape, different
  target → deny" fixture, run on RED as well: when the base wrongly allows
  it, that is a separate finding for the PR body and spec.
- Ablate each fix alone (drop only that change, such as one `.lower()`) and
  show the case it guards fails; a whole-impl revert does not show which fix
  guards which case.
- Prove RED by reverting only the impl files to the old ref, with the copy
  procedure in [Applying review findings](#applying-review-findings) (save a
  copy of `<impl>` and `<sibling impl>`, write the old versions with
  `git show`, run both test files, copy the saved files back). A
  `git stash pop` afterwards would pop whatever sits at `stash@{0}`, and a
  stash of committed impl changes saves nothing. Each new release case must
  fail on `main`, and each new
  deny case must fail on the previous commit's impl.

**Mutation and positive-control safety.** A run that removes the code under
test executes whatever that code used to stop.

- Before a mutation or positive-control run, read what each test spawns
  once the code is gone: a test that starts a real child falls through to
  the default command, which can be a live process on real state. Point the
  fallbacks (binary lookup, project dir) at paths with nothing to run.
- Run every mutation script with a throwaway home and a time limit:
  `env HOME="$(mktemp -d)" timeout 300 bash mutants.sh <tree>`.
- Never write a mutant that turns an argv list into a shell string
  (`shell=True`, `create_subprocess_shell(" ".join(argv))`): it runs the
  test arguments as real commands. Assert the spawn shape with a stubbed
  spawner instead.
- A shell-injection payload is an inert marker
  (`$(touch "$TMPDIR/injected")`, then assert the file is absent), never a
  destructive command: a fake command that forwards its argv through
  `/bin/sh -c` executes it.
- Restore a mutated file from a copy, or commit first; `git checkout <file>`
  restores the index and wipes uncommitted work in that file. The time limit
  above can stop the script mid-test, so restore from a trap, not from the
  script's last line:

  ```bash
  orig=$(mktemp "$(dirname f)/.mutant-backup.XXXXXX") || exit 1
  cp -p f "$orig" || exit 1
  trap 'mv "$orig" f' EXIT   # set only once the copy exists
  trap 'exit 143' INT TERM   # turn timeout's TERM into a normal exit
  # mutate f, run the test
  ```

  A unique backup name keeps two runs, or a file already named `f.orig`,
  from overwriting each other's copy, and installing the trap after the copy
  succeeds keeps a failed copy from restoring a stale or missing backup over
  `f`. The backup sits beside `f`, so the restore is a rename on the same
  filesystem rather than a copy that a full disk can cut short, and `cp -p`
  keeps `f`'s mode (`mktemp` creates the file `0600`). A `SIGKILL`
  (`timeout -k`) skips the trap, so prefer a disposable
  worktree (`git worktree add --detach <dir> HEAD`) for long lists. After
  every run, finished or interrupted, check `git status --short` (it lists a
  leftover `.mutant-backup.*` file) and paste its output as the evidence.
- Run mutants alone: anything else that reads the worktree meanwhile (a
  background review, a build, a replay) sees mutated code. Keep untracked
  probe files in a separate detached worktree of the head.
- Make the mutation helper print `NOT APPLIED` when the exact old string is
  absent, and read it before trusting a SURVIVED. It is a finding about the
  source: an editor can write a real TAB byte where `\t` was meant inside a
  regex; check the line with `od -c`.
- When a review or a replay finds a defect after the mutation list ran, add
  a mutant for the fix and rerun the whole list at the new head; the
  evidence must come from one run at the head it names.
- A stub standing in for a query CLI (`kubectl -o jsonpath=...`, `gh --jq`,
  `aws --query`) proves nothing about the query: assert the query string in
  the stub's recorded argv, and run the changed function once, read-only,
  against the real service.

## 8. Before opening the PR

Run what CI runs (see [CONTRIBUTING.md → Testing](../CONTRIBUTING.md#testing)).
Notes that the entry point does not tell you:

- `shellcheck` with the CI flags, `--severity=warning
  --exclude=SC2154,SC2034`. At default severity it reports SC2016 on
  single-quoted commands meant to stay literal; that is not a finding.
- `markdownlint-cli2` at the version pinned in `.github/workflows/ci.yml`,
  run from inside the checkout so the repo's rule config applies. CI lints
  changed lines only, so a hit is yours only if its line appears in
  `git diff -U0 origin/main...HEAD`.
- `scripts/run-tests.sh` takes several minutes: run it in the background and
  write `git rev-parse --short HEAD` as the log's first line. A result counts
  for that SHA only; any later commit or rebase needs a fresh run before the
  PR body says the suite passed. Until it lands, leave a placeholder.
- If the suite fails in a hook test your diff does not touch (check with
  `grep -rln <gate>` that it does not reference the changed gate), run that
  file alone, then rerun the whole suite; push only on a green rerun and note
  the flake in the CI evidence. Transcript-gate tests flake under load.
- `git fetch origin` before drafting the PR and rebase if `origin/main`
  moved; re-run the touched test files afterwards.
- Mirror the body of recent merged PRs on the same hook
  (`gh pr view <N> --json body`), including the `Caller chain verified:` line
  backed by a grep. Use `Closes #N` for the full scope, `Refs #N` for part.
- Before publishing a `$` block, read its output: a probe can exit 0 while
  doing nothing (a lock held by a concurrent run, an empty payload). If you
  trimmed the output, say so above the block and name the refs each side ran
  on; re-run probes on the final HEAD rather than pasting a pre-rebase run.
- Before posting a body or comment, grep it for home paths (`/Users/`,
  `/home/`) and org identifiers. Session replay output prints each merge's
  real `--repo`: replace those with placeholders (`<org>/<repo-a>`) and say so
  under Unverified. Filter test output with an anchored pattern
  (`grep -E '^FAILED|^[0-9]+ (passed|failed)'`); a bare `failed` also
  matches pytest traceback paths, which carry the username.

## 9. Review

- **Independent review while the suite runs.** Give the reviewer the diff, the
  precision rule from §4, the security invariant, and the accepted trade-offs
  so it does not re-report them. Require it to reproduce every finding as
  hook rc vs the real shell's outcome — or, for a transcript gate, the hook's
  decision on branch vs `main` for a written fixture. For a release path,
  hand it the §7 checklist and ask for false releases only.
- Stop when a round finds nothing new and valid; at most two rounds. When the
  last fix came from round two, re-run that reviewer's probe on the fixed HEAD
  yourself and say the last fix had no independent round.
- A [`codex-review-wrap`](../skills/codex-review-wrap/SKILL.md) pass after the
  subagent rounds still finds release holes. Reproduce each finding as a
  fixture RED on the current impl before editing.
- When a round's findings sit in a block the previous round added, run the
  impl without that block and ask first whether the block should exist;
  patching each finding grows code the next round finds regressions in.
- A bot reviewer that skipped the head (rate limited) leaves those commits
  unreviewed; run a `codex-review-wrap` round before the merge ask.
- **Regression or feature request.** For a finding that main allowed the same
  thing, or that asks for a check the gate never had, run main's original
  fixture and `git show origin/main:<impl> | grep -c <check>`. If neither
  shows a regression, do not fix it in this PR: reply `Not fixed —` with that
  probe, carry it in an issue comment, and list it under the merge briefing's
  open items when the PR closes that issue.
- Bot reviewers often post after CI turns green, with real findings on
  release paths. Before asking for a merge, read the inline threads on the
  final HEAD, fix with a RED-proven fixture, reply with the fixing SHA, and
  re-run the suite on the new SHA.

### Applying review findings

1. Prove each new test RED on the old code by reverting **only the
   implementation file** to the old ref and then restoring your exact copy:
   `cp <impl> <scratch>/impl.keep`, `git show <ref>:<impl> > <impl>`, run the
   tests, `cp <scratch>/impl.keep <impl>`. Do not restore with
   `git checkout -- <impl>` (it brings back the index version and drops
   unstaged edits), and do not rely on `git stash push -- <impl>` (it saves
   nothing when the implementation change is already committed). Reverting
   everything reverts the new tests too, so the run passes and proves nothing.
2. A behavior you decide to keep (an accepted trade-off) gets a test that pins
   it, with the reason in a comment.
3. Re-run the review's probes on the new code, then `ruff check` and `mypy`
   on the touched files.
4. Atomic commits: fix + tests in one, docs wording in another
   (`git add -p` to split hunks). Behavior commits carry `Confidence:` /
   `Not-tested:` trailers. When one hunk holds two changes, stage the first
   through the index only — the `HEAD` text with just that change applied,
   via `git hash-object -w --stdin` and
   `git update-index --cacheinfo <mode>,<blob>,<file>` — so a background test
   run never reads a temporarily edited file. After the last commit, `cmp`
   the file with `git show HEAD:<file>` (before it, `HEAD` lacks the unstaged
   change and the two differ), and prove the earlier commit green in a
   `git worktree add --detach <scratch> <sha>`.
5. Rewrite the PR body (`gh pr edit --body-file`) and fix every sentence the
   review falsified: test counts, renamed symbols, new behavior, pointers to
   a verification comment that does not exist. Re-measure every count you
   state; say which claims were re-measured and which carried over.
6. Read all three comment surfaces (conversation, inline threads, review
   bodies), say whether each bot finding is fixed on HEAD, and check whether
   base commits touch the PR's files (`git diff --name-only HEAD...origin/main`).
   Pick a round's new inline findings by `original_commit_id` and
   `created_at`: GitHub moves a kept comment's `commit_id` to the new head.
   Answer findings with no thread (outside-diff, nitpicks in a review body)
   in one `--body-file` comment, and read `reviewThreads{isResolved}` before
   resolving: a bot may resolve its own thread after a `Fixed —` reply.

## Pitfalls

- **Sibling imports in `hooks/_lib`.** A module that imports a sibling
  (`_state_lock`, …) does it at module scope inside `try/except ImportError`
  with a no-op fallback (the `_fire_ledger` pattern). Tests load modules via
  `spec_from_file_location` without `hooks/_lib` on `sys.path`, so a bare or
  function-local import raises `ModuleNotFoundError` there.
- **Removing a helper.** Grep the whole repo for the symbol
  (`--include=*.py --include=*.sh --include=*.md`) first; tests call `impl.py`
  internals directly.
- **Scratch dirs.** Use a fresh `D=$(mktemp -d)` per run instead of
  `rm -rf`-ing an old one; destructive-command guards block the latter.
- **Rewriting unpushed commits.** Use
  `git reset --soft $(git merge-base HEAD origin/main)`, never
  `--soft origin/main`: if a fetch moved `origin/main`, upstream's new files
  get staged as reverted. Check `git diff --stat origin/main...HEAD` lists
  only your files before committing.
- **Commit titles ≤ 50 characters**, docs commits included:
  `commit-title-length-check` blocks a longer one, and a chained
  `git add && git commit` then aborts as a unit.
- **Chained cleanup traps.** Suites like `tests/test_codex_broker_reaper.sh`
  chain `EXIT` traps: each gate's cleanup calls the previous one by name. A
  gate inserted mid-file must also be named by the next gate's cleanup, or its
  fixture processes and temp dirs leak; check `pgrep -f <fixture>` and the
  temp-dir glob are empty after the run.
- **Prerequisite rows.** Leave the `README.md` / `AGENTS.md` prerequisite
  rows alone unless the change needs them: the two tier tables are kept
  identical by a drift check, and `AGENTS.md` has a
  word budget (see
  [Keeping `AGENTS.md` small](../CONTRIBUTING.md#keeping-agentsmd-small)).
  Put a skill's dependency note in the skill itself.
- **Transient CI failures.** A job that dies before linting with a GitHub API
  5xx is transient: find the run with
  `gh pr checks <N> --json name,link,workflow`, confirm `main`'s recent runs
  are green, then `gh run rerun <run-id> --failed`. The same holds for a red
  `markdownlint` job whose failed log ends in a `reviewdog` 502 from the
  reviews API: that step runs with `-fail-level=none`, so lint findings alone
  never fail it.
- **Waiting on CI.** When the review bot's check reports `skipping` (its
  review limit), `gh pr checks <N> --watch` can exit 1 while the test job is
  still pending; wait on the run itself with
  `gh run watch <run-id> --exit-status` (the id is in the job URL,
  `actions/runs/<id>/...`). A watch that ends with `operation timed out` lost
  its connection, not the run: query `gh pr checks <N>` once more.
- **CI-only failures.** CI runs on Linux, so filesystem behaviour (inode
  reuse, for one) differs from macOS. Save
  `gh run view <run> --job <job> --log-failed` to a file, grep it for
  `FAILED` and for pytest's `E` lines, and turn the difference into a
  deterministic local test before fixing it.
- **`.pyc` files under `tests/fixtures`.** `test_no_live_keys_in_fixtures.sh`
  scans every file there, and a `.pyc` embeds the absolute path of its
  source, which can match the secret pattern. A test that imports a module
  from `tests/fixtures` sets `sys.dont_write_bytecode = True` around the
  import; run fixture generators with `python3 -B`. Delete stray
  `__pycache__` files one by one. CI runs the Python and shell halves in
  separate jobs, so only a full local run shows this.
- **`tests/test_paths.sh` on macOS** can fail its "fire ledger: nothing
  written under HOME/.praxis" case: it finds any file under the fake HOME,
  and the macOS system Python writes bytecode under `$HOME/Library/Caches`.
  Run the same test on a detached `main` worktree; when it fails there too,
  record it as pre-existing.
- **Background runs read the worktree.** Do not edit files while a
  background test, RED or replay run reads the worktree: its result measured
  mixed code. Stop the whole chain (not only the inner script, or the next
  command in the chain still runs), finish the edits, commit, and rerun once.
