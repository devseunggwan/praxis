# approval-premise-reread-gate

Supported hosts: all

`PreToolUse` gate on irreversible production calls. Tracked by issue #1043.

## Decision predicate

The gate emits `ask` when **all** of the following hold:

1. The call is a mutation — a `Bash` command that is **not** provably read-only,
   or an MCP tool one of whose leaf-name tokens is a mutating verb
   (`MUTATING_MCP_VERBS`). Both tests live in the shared
   `hooks/_lib/_mutating_call.py` (#1490). Read-only calls are out of scope; a gate that fires
   on queries becomes the noise it exists to replace. The two branches ask the
   question from opposite ends, and the section below says why.
2. The call's arguments carry a production phase marker (`PROD_MARKER_RE`).
3. For `Bash`, a segment that **reaches beyond this machine** can act on that
   marker: see [A local write is not a production call](#a-local-write-is-not-a-production-call).
4. No acknowledgement is present. Each surface is read only where it is
   declared: the `# approval-premise:ack <premise>` **unquoted comment** in the
   Bash command, and for MCP a **hook-owned file** at
   `~/.praxis/cache/approval-premise-ack-<session_id>.json` (`PRAXIS_HOME`- and
   `PRAXIS_STATE_DIR`-aware via `resolve_cache_file`) holding
   `{"premise": "<one line>"}`. Both must carry a non-empty premise string — a
   bare marker, an empty string, a boolean `true` and a malformed file are all
   rejected.

Anything else passes silently. A malformed payload fails open.

## Why `ask` and not a block

The gate cannot evaluate whether the approval premise still holds — that fact
lives in observations made between the approval and this call, which no hook can
see. What it can do is force the question to be answered out loud at the call
site. Both originating failures had the disqualifying observation already
recorded, in the agent's own words, in the same turn as the execution.

## The acknowledgement is an attestation, not a bypass

`# approval-premise:ack <one-line premise re-read>` asserts that the premise was
re-read and states what it now says. Attaching it without having done so is a
false attestation, and the rules treat that as the documented path by which a
gate becomes decorative.

**The statement is the acknowledgement, so the gate requires one.** A bare
marker, a blank premise, and a `{"premise": true}` ack file all say the field
was set and nothing about what the premise now says; each is rejected.

**The MCP acknowledgement is a file, not a tool argument, and it is consumed on
read.** An MCP call has no comment surface, and its arguments belong to the
server's schema: a synthetic `approval_premise_ack` field is rejected outright
by any server that validates its input, so the quiet path it described was
unreachable at runtime for exactly the tools that validate most strictly. The
file is hook-owned, session-keyed like every other praxis cache entry, and
claimed with an atomic `os.rename` before it is read — one acknowledgement
covers one call, so no shape of it disables the gate. The claim is what makes
that true under concurrency: reading and then unlinking lets two hook processes
for the same session both open the file before either removes it, and one
acknowledgement then passes two calls. The gate's own message prints the resolved path, because an
opt-out nobody can find is an opt-out that does not exist.
What the gate cannot check is whether the sentence is *true* — see
[Known ceiling](#known-ceiling).

**Each surface is parsed where it is declared**, never by searching the
serialized input. A substring scan accepts `# approval-premise:ack` sitting
inside an unrelated MCP field — a runbook quote, a description, a log line —
which no one wrote as an attestation, and which the caller cannot even see.

On the Bash surface "where it is declared" means the command's **first unquoted
comment**, not a substring of the command. The opener is located in the raw text with quote
state intact rather than in the token stream: `safe_tokenize` strips quote
delimiters, so after it `'#'` and a real comment opener are the same token and
`bash -c '<mutation>' '#' approval-premise:ack …` attests for a command it only
quotes. Without that,
`gh api -X POST repos/o/prod-svc/issues -f body='# approval-premise:ack ...'`
attests with its own request body — the mutation carries the words that excuse
it. Two further positions are refused for the same reason: a marker inside an
*earlier* comment (`# note # approval-premise:ack …`) is prose about the
marker, and a marker on an *earlier line* attests for that line rather than for
a mutation below it — the tokenizer ends a line with `;`, so a `;` after the
marker means a command follows.

## Known ceiling

The gate checks that an approval record **exists, names a justification, and
names this target**. It cannot check that the justification is **true**. Routing
an unverified value through a schema check converts it into something that reads
like independent confirmation — the same circle the *Own green check and SUT comment are not evidence* rule
([`ETHOS.md` → Rules praxis carries](../../../ETHOS.md#rules-praxis-carries)) describes. Reach is partial by construction, and this section
exists so a future reader does not mistake a passing gate for a verified premise.

## The message is the shared five-field block

The reason text is rendered by `hooks/_lib/block_message.py`, like every other
preflight gate, so the two questions live in the `Correct path` field rather
than in hand-rolled prose. `bypass_env` is `None` on purpose: the only way past
this gate is the acknowledgement, which is an attestation the agent writes after
re-reading, and an environment variable would let a session switch the gate off
for itself.

## Originating failures

- **PREMISE_DISSOLVED** — approval granted on "we have to run it to see whether
  the failing step passes". Before execution, a direct query showed the failing
  run had already recovered; that observation was written up in the same turn.
  The call fired anyway, on live customer data.
- **COHORT_INHERITED** — a three-axis blast radius measured on the first target
  of a cohort, inherited by two more without re-measurement. The third was a
  different failure mode whose deletion steps had never run, leaving two axes
  unmeasured for it. Observed, written down, and triggered three seconds later
  with no new approval surface in between.

## Registration

Two manifest entries (#1239): the `Bash` leg runs inside the `PreToolUse(Bash)`
dispatch group, the `mcp__.*` leg stays a standalone node.

```json
{
  "matcher": "mcp__.*",
  "hooks": [
    {
      "type": "command",
      "command": "$CLAUDE_PLUGIN_ROOT/hooks/preflight-gate/approval-premise-reread-gate/impl.py"
    }
  ]
}
```

## Input surface

Both classifiers were measured rather than guessed, against the 374 MCP tools
exposed in one session and an enumerated list of marker spellings.

**MCP leaf names are matched by token, not by substring.** Splitting the leaf on
`_` and `-` and intersecting with the verb set is a strict subset of substring
matching on that surface: it dropped eight read-only tools — `list_labels` via
"label", `s3_count_records` via "record", `figma_get_component_sets` and
`metrics_query_alert_preset` via "set", `shared_memory_read` via "share" — and
lost no true positive. Two false positives survive on purpose, each because
silencing it costs a real mutation: `mysql_resolve_user_connectors` is a query,
but dropping "resolve" loses a review-thread resolve; the `merge_readiness_*`
tools are local session state, but dropping "merge" loses `merge_pull_request`.
`airflow_import_errors` was a third until issue #1659: the leaf is now read
after removing the noun phrase `import_errors` (`_READONLY_LEAF_PHRASES` in
`_lib/_mutating_call.py`), so the verb "import" stays in the set,
`gitbook_git_import` still reads as a write, and so does a leaf that adds a verb
after the phrase (`airflow_import_errors_clear`).

**The verb set is this repository's write vocabulary, not a fresh reading.**
`pr-claim-mutation-gate/spec.md` already classifies `submit` / `resolve` /
`dismiss` / `merge` as GitHub MCP writes and `pipefail-advisory` adds `close` /
`reopen`. A verb this repository elsewhere calls a mutation must not read as
read-only here, so those — plus the irreversible operations verbs adjacent to
them (`approve`, `revoke`, `restore`, `truncate`, `purge`, `rollback`,
`deploy`, `publish`, `execute`, and their neighbours) — are in the set.

**A global flag before the verb is skipped with its value.** `kubectl --context
prod-apne2 get pods` and `kubectl --context get delete pod` are both misread
when the flag's value is taken for the subcommand — the first asks for nothing,
the second passes a delete as read-only. The value-taking and boolean global
flags are transcribed per binary from `kubectl options`, `git --help`,
`aws help`, `docker --help` and `gh --help`. A flag in neither set is
unrecognised: the verb's position is then unknowable, so the classifier gives
up and the gate asks. A future release adding a global flag lands there rather
than through the gate.

**The marker absorbs spacing and casing, but stops at named flags.** Accepted:
`--phase prod`, `--phase=prod`, `--phase  prod`, `--phase PROD`, `-p prod`,
`--profile prod`, `--env prod-apne2`, `--phase production-mirror`, and the
quoted forms a serialized MCP argument produces (`{"phase": "prod"}`).

Bare `production` is still deliberately **not** a marker. The read-only filter
below narrows the Bash branch but does not make it exhaustive, and a marker that
common would lean on the filter for every namespace query.

## The Bash branch does not scan a non-shell interpreter's own program

Issue #1428: a `python3 - <<'EOF'` call whose only effect was a string
replacement on a scratch file asked about a production target, because the
marker sat in the Python source. A regex over the whole command string cannot
tell an argument from a string literal quoted inside it.

So the Bash branch scans `_bash_marker_text(command)` rather than `command`.
The carve-out is deliberately narrow, because every attempt to bind a body or a
program to the command that owns it produced a bypass (issue #1449, three of
them). Text is dropped only when **all** of these hold:

- the whole command is a **single simple command** — one segment after
  `iter_command_starts`, ignoring a lone heredoc terminator, so no pipeline, no
  `&&`/`;` chain, no second command anywhere;
- that segment's `argv[0]` basename, after `strip_prefix`, is one of the
  interpreters (path prefix allowed: `/usr/bin/python3` counts);
- the command opens **at most one heredoc**, which is then that interpreter's
  own;
- no `$(` and no backtick appears in the shell text, and, when the single
  heredoc is **unquoted**, none appears in its body either.

What is dropped under those conditions is the heredoc body and the quoted
argument of `-c` / `-e`. In every other case the whole command is scanned.

Three exclusions from the carve-out are decisions, not omissions:

- **A shell is not an interpreter.** `sh -c` / `bash -c` / `zsh -c` take a real
  command as their program, so `sh -c 'kubectl --context prod-x delete pod p'`
  must keep asking.
- **A heredoc opened by anything else keeps its body in scope.** A
  `namespace: prod-a` inside a `kubectl apply -f - <<'EOF'` manifest is the
  call's actual target. Calling `strip_heredoc_bodies` on the whole command is
  the one-line version of this change and would silence exactly that call.
- **An unquoted body holding a substitution is kept whole.** bash expands
  `<<EOF` (unquoted) before the interpreter reads it, so
  `$(orgctl deploy --phase prod)` there runs as the shell's own call.
  Extracting just the substitution was tried and could not parse nesting past
  one level (`$(a $(b $(c)))`), so the whole body stays.

Two gaps are accepted:

- **An interpreter program that itself reaches production** —
  `subprocess.run([..., "--phase", "prod"])` in a Python heredoc — does not
  ask. Reading it would mean treating every string literal as an argument
  again, which is the false positive #1428 removed.
- **A compound command mixing an interpreter with anything else asks**, even
  when the marker only ever sat in the interpreter's program:
  `python3 -c "print('prod')" && ls`, or a scratch heredoc built through
  `$(date)`. This is a false positive by construction. The alternative is
  per-segment binding, which is what #1449's three bypasses came from — a
  `$(python3 -c …)` inside `kubectl --context` stripped the very argument the
  gate reads, and a body line shaped like `python3 <<EOF` (a valid Python
  bit-shift) was credited with a following `kubectl apply` manifest. One extra
  question costs less than a silenced production delete.

The MCP branch is unchanged and still scans the serialized `tool_input`: that
is JSON, not shell, and the quoted-form alternatives of `PROD_MARKER_RE` exist
for it.

## The Bash branch recognises read-only shapes, not mutating ones

Both branches now require a mutation. The MCP side asks whether the leaf name
names one; the Bash side asks the inverse — is this invocation *provably*
read-only? — and stays quiet only then.

The direction is the whole design. A mutation allowlist goes **silent** on the
call it exists to catch whenever the list is incomplete, and no list of shell
mutations is complete. Recognising read-only shapes instead makes an unknown
command fall through to `ask`: a gap costs one question, never a missed prod
mutation. That also keeps this out of the shell-parser corner-case spiral, since
the answer to "did I miss a form?" is a question rather than a hole.

Three properties carry it, each pinned by a test:

- **Every segment must be read-only, not just the first.** Segments come from
  `safe_tokenize` + `iter_command_starts`, so `kubectl get … | xargs kubectl
  delete` is two segments and the second one decides. A first-segment-only read
  is how a gate goes quiet on a deletion.
- **The subcommand is read by position, never by membership.** `gh` is
  noun-verb (`gh pr view`) while the rest are verb-first, so the position is
  per-binary. Scanning every token for a read-only word would pass `gh pr create
  --title view` and `git commit -m log`.
- **A state-changing redirect disqualifies the command** regardless of its
  verbs, via the existing `has_state_changing_redirect`. A redirect that
  writes no file (a descriptor duplication such as `2>&1` or `>&2`, or
  `/dev/null`) is removed first; `>&file` and `/dev/null.bak` still write and still count.
- **a substitution anywhere in the command** — `$(…)`, a backtick, `<(…)` or
  `>(…)`. The outer binary's name says nothing about what the shell runs
  inside: `echo "$(kubectl delete pod x -n prod-apne2)"` is an `echo` by every
  test the allowlist applies, and the delete still executes. Recognising the
  inner command means parsing it, so the allowlist declines the whole command
  instead. `$((…))` is arithmetic, not a substitution, and is exempt.

A binary is on the bare-name allowlist only when it is read-only under *every*
argument. `find`, `yq`, `sort`, `uniq` and `date` therefore are not: each writes
under a flag or a second positional (`find -delete`, `yq -i`, `sort -o`,
`uniq in out`, `date -s`), which makes its read-onlyness a property of the
arguments rather than of the command. Admitting one buys a quiet path in
exchange for the guarantee the allowlist exists to give. `sort` and `uniq` are
admitted the way `gh api` is, by their arguments: every flag must be a known
read-only one (no `-o`, `--output`, `--compress-program`, `-T`), and `uniq`
takes at most one operand, since a second is its output file. `find` is
admitted without a write primary (`-delete`, `-exec`, `-execdir`, `-ok`,
`-okdir`, `-fprint`, `-fprint0`, `-fprintf`, `-fls`); that is a denylist,
because find's tests are open-ended while its write primaries are a closed set
in both the BSD and GNU manuals. `sed` is admitted only with the flags `-n`,
`-E`, `-r`, `-u` and `-e`, and only when every script is a single print,
delete, quit or `=` command with an optional line address, or a substitution
whose flags are among `g`, `I`, `i`, `p` and digits. `-i`, `-f`, the `w`
command and the `w` and `e` substitution flags write or run something, and a
`;`-joined script is not parsed.

A segment that runs nothing is read-only: variable assignments alone (`S=1`),
shell keywords alone (`do`, `done`), a `for NAME in WORDS` header, the builtins
`true`, `false`, `:` and `set` with option flags only, and `cd` with at most
one operand, which moves only the shell's working directory. The words of a
`for` header are literals because a substitution anywhere refuses the whole
command first.

`git tag`, `remote`, `worktree` and `config` are absent from the allowlist on
purpose: each has a write form one flag away (`git remote add`). `git branch`
is admitted only bare or with listing flags (`--show-current`, `-a`, `-r`,
`-v`, `-vv`, `--no-color`); any operand creates, renames or deletes a branch.
Every admitted `git` subcommand refuses `--output`, which writes a file for
`log`, `diff` and `show`, and `git grep` also refuses `-O` and
`--open-files-in-pager`, which run their value as a pager command. git accepts
any unambiguous prefix of a long option, so `--outp` and `--open` are refused
too.
`gh api` and `aws` are admitted only in their query shapes. `aws` needs a
`describe-` / `get-` / `list-` style verb. `gh api` is classified token by
token against the complete flag list from `gh api --help`, because it reaches
every verb the service has and a write is one flag away:

- the **effective method** decides, and it is computed before the body flags
  are judged: an explicit `-X` / `--method` wins, otherwise a body flag
  (`-f` / `--raw-field`, `-F` / `--field`, `--input`) implies POST and a call
  with neither is a GET;
- a body flag is therefore not decisive on its own — `gh api --method GET
  search/issues -f q=...` sends those fields as query parameters, exactly as
  `gh api --help` describes, and asking for approval on it is a false positive;
- long options accept `--name=value` and short ones an attached value
  (`-ftitle=x`, `-XPOST`), so every token is split before it is classified;
- **an unrecognised flag returns not-read-only.** The list is closed on purpose:
  a flag added by a future gh release must fall through to `ask`, not through
  the gate.

## A local write is not a production call

Issue #1634: over 14 days on one install the gate asked 29 times, and 26 of
those calls reached nothing in production. They were local `git commit` /
`git merge --no-commit`, `cmp`, `grep`, `ls`, and reads redirected into a
scratch file, and they asked because a directory, a file, a branch or a commit
message held `prod`. "Not provably read-only" was standing in for "acts on
production", and a local write is the first.

So after the whole command has carried a marker and failed the read-only test,
`_bash_reaches_prod` splits it into segments and sorts each one:

- **read-only**: the shared `_segment_is_readonly`. A redirect into a file
  is a write on this machine, so it does not move a read-only segment out of
  this class here. That keeps `echo x > prod-x/f` quiet while `tee` and `cp`
  to the same path ask: reads redirected into scratch files were the largest
  share of the false asks, and the shared classifier does not say which
  redirect targets already exist;
- **local**: writes that stay on this machine, cannot start another program,
  and cannot overwrite an arbitrary path: `cmp`, `mkdir`, `touch`, `mktemp`, and
  the git subcommands that write only the local repository (`add`, `commit`,
  `merge`, `fetch`, `pull`, `checkout`, `switch`, `restore`, `reset`,
  `stash`, `branch`, `tag`, `worktree`, ...). `git reset --hard` and
  `git restore` stay local: they discard uncommitted work, but only inside
  the repository, while `cp` / `tee` / `ln` write to any path;
- **remote**: everything else, including any binary the gate does not know.

What a git call runs is set by more than its subcommand: global options
(`-c`, `--config-env`, `--exec-path`, `--git-dir`, ...), the environment
(`GIT_SSH_COMMAND`, `GIT_CONFIG_*`, `HOME`, `XDG_CONFIG_HOME`, `PAGER`, ...),
and config written by an earlier `git config` in the same command
(`core.hooksPath`, `core.sshCommand`). Three review rounds each found another
way in, so the rule is closed rather than listed. A git segment is local only
when all of these hold:

- its global part (before the subcommand) is nothing or `-C <dir>`;
- its own options name no `--upload-pack` and no `--unsafe-paths` (which lets
  `git apply` write outside the repository), in full or as any unambiguous
  prefix, which the subcommand's option parser accepts (`--upload=cmd`);
- the command contains no variable assignment anywhere (`VAR=x`, `VAR+=x`,
  after `env`, `export` or `declare`, or on its own);
- every other non-read-only git segment in the command is local too, so a
  `git config core.hooksPath ...` takes the `git commit` after it along.

After the subcommand `-c` is the subcommand's own flag (`git switch -c
<branch>`) and stays local. A repository's own hooks can still run a program
on `git commit`, and `git merge -s <name>` runs `git-merge-<name>` from the
PATH; `main` is quiet on a `git commit` without a marker as well, so that
reach is not new here.

The gate asks only when a remote segment exists **and** the first segment
naming production sits in that remote segment, in its pipeline, or before it.
The "before" matters: `kubectl --context prod-x get pods && kubectl delete pod
x` deletes in whatever context is current, and a `cd /srv/prod-infra` or a
`K=prod-x` assignment carries the target into the segment after it. A marker
that only *follows* every remote segment names something the call has already
finished acting on (`python3 gen.py; mkdir -p prod/plan`).

A segment names production when the marker matches its joined tokens, or when
one of its tokens is `prod` (any case), alone or as the value after its last
`=`: the tokenizer drops quotes, so `--context "prod"`, `--stage="prod"` and
`ENV="prod"` reach the segment as `prod`, `--stage=prod` and `ENV=prod`, which
the quoted-form alternative was written for and no longer sees.

Out of the local list on purpose: `rm`, `mv`, `cp`, `tee`, `ln` and
`git clean` (each can destroy a file in place, and a network mount does not
announce itself in its path), `git push` / `remote` / `config` / `submodule`
(they reach or configure elsewhere), and `git rebase` (`--exec` runs a command
per commit).

The split falls back to the old whole-command answer (ask) wherever it cannot
see the order of execution, unless every command the shell would run is
read-only or local (see
[Loops and substitutions whose every command is local](#loops-and-substitutions-whose-every-command-is-local-issue-1762)):

- a substitution or a heredoc anywhere: the tokenizer blanks heredoc bodies
  and keeps a substitution inside one word, so the command the shell runs
  there is not a segment;
- a loop, a function, a trap or a coprocess (`for`, `while`, `until`,
  `select`, `do`, `function`, `trap`, `coproc`, `name()`, `name(){`, a lone
  `()`, `name ( )`), read from every token rather than a segment's first, so
  `builtin trap`, a function defined inside `{ ...; }` and an `if` body are
  seen: a loop body runs again after the segment that follows it, a function
  body where it is called, a trap body at exit;
- a background `&`: the backgrounded segment is still running when the next
  one starts;
- a `/dev/tcp/` or `/dev/udp/` path anywhere: bash opens it as a socket, so
  a redirect into it (`echo x > /dev/tcp/<host>/<port>`) is a network write,
  not a file write on this machine;
- a marker that no segment carries: it sat in text the tokenizer dropped,
  such as a trailing comment.

Measured on the 29 inputs (local replay, not committed): main asks 29,
this branch asks 13. The prod writes among them still ask: a preview deploy,
a `kubectl create configmap` / `apply` against a production context, and a
load script under a `prod-load/` path. What still asks without a production
target is mostly the fallback (substitution, heredoc) and unknown binaries
run with `--env prod`; an `aws <service> describe-*` call asks because the
shared classifier admits only `aws sts` as read-only.

One accepted loss, measured on a wider local corpus: a write whose own target
the marker cannot see (`kubectl --context ops-prod exec ...`, where `prod`
ends the context name rather than starting a word) used to ask when some
*later* text in the same command happened to carry `prod-`, such as another
gate's ack comment. It is now quiet, as the same write already was on its own.
Recognising `prod` at the end of a `--context` / `--cluster` value would close
that, but on the same corpus it added several hundred asks on read-only
`kubectl exec` and scripted reads, which is the noise this change removes, so
it is left to a separate decision.

## Prose, read-only query payloads and `--help` (issue #1659)

Over 8 days on one install this gate asked 1,078 times, most of them on calls
that act on nothing in production. A replay of the 24 distinct calls still
stored in session history (local, not committed) found three shapes the split
above did not cover:

- **A prose option value.** A local tracker's `--reason '... prod-19129 ...'`
  or `--evidence '... prod-53e5c54 ...'` quotes a production name in a
  sentence. A token is prose when it holds whitespace and is the value of one
  of a closed set of text options (`-m`, `--message`, `--body`, `--title`,
  `--reason`, `--evidence`, `--note`, `--notes`, `--description`,
  `--comment`, `--summary`, `--text`, `--question`, `--recommend`,
  `--choice`), as the next token or after `=`. A program value (`-c`, `-e`,
  `--command`, `ssh host '<cmd>'`) and a target value (`--context`,
  `--profile`, `--env`) are not on the list, and a value without whitespace
  still counts, because a target identifier holds none.
- **A read-only query payload.** `lh.py lakehouse_query
  '{"phase":"prod","query":"SELECT ..."}'` names production as where to read.
  A JSON-object token is dropped when its keys are all in `query`, `sql`,
  `statement`, `phase`, `limit`, `max_rows`, `catalog`, `schema`,
  `database`, no value is nested, and every query field is one read-only SQL
  statement: after removing literals, quoted identifiers and comments it
  starts with `SELECT`, `WITH`, `SHOW`, `DESCRIBE`, `DESC`, `EXPLAIN` or
  `VALUES`, has no `;`-separated second statement, and contains no write or
  session word (`INSERT`, `UPDATE`, `DELETE`, `MERGE`, `DROP`, `CREATE`,
  `INTO`, `ANALYZE`, `SET`, `CALL`, ...; the full list is
  `_SQL_WRITE_WORD_RE`), and calls no function that acts on the server
  (`pg_*` such as `pg_terminate_backend`, `set_config`, `nextval`, `setval`,
  `lo_*`, `dblink*`, `SYSTEM$*`, `dbms_*`, `xp_*`, `sp_*`, `sleep`, ...; the
  full list is `_SQL_ACTING_CALL_RE`, denied by name family, so `count(*)`
  still reads). An unterminated literal keeps the token. The payload
  is kept when another word of the segment carries a write verb from the MCP
  verb set (`lh.py lakehouse_delete '{"query": "SELECT 1"}'`).
- **`--help`.** `<cli> [word ...] --help`, with `--help` last and only bare
  words before it, is local: no flag can take `--help` as its value and no
  other option rides along. The program must be a CLI: a shell, interpreter or
  launcher (`bash`, `python3`, `node`, `env`, `npx`, `make`, ...; the list is
  `_RUNNER_BINARIES`) or a file with a script suffix (`.sh`, `.py`, ...) hands
  `--help` to code that may ignore it, so `kubectl --context prod-x get pods
  && bash deploy.sh --help` asks. A compiled CLI that ignores `--help` and acts
  is the case this still trusts.

The dropped tokens only stop *naming* production. A segment whose remaining
tokens still carry the marker asks as before, and a command whose marker sits
only in dropped tokens is quiet, unless a pipe (`|` or `|&`) feeds a segment
that carries the marker into a later member that is neither read-only nor
local: `lh.py lakehouse_query '{"phase":"prod",...}' | kubectl apply -f -`
applies production data and asks, while `| tee out.txt` saves it here and
stays quiet. The fallbacks above (substitution, heredoc,
loop, background) still run first. One consequence is accepted: a git call
the closed git-local rule calls remote (`HOME=/tmp/h git commit ...`, a
`--git-dir`, a `GIT_CONFIG_*` program) whose only marker is a prose commit
message (`-m 'fix prod-x'`) is now quiet. The message names no target; the
git-local cases in the suite carry a one-word `-m fix-prod-x` instead.

The shared read-only classifier also gained two kubectl forms:
`kubectl config view|get-contexts|get-clusters|get-users|current-context` and
`kubectl auth can-i|whoami`, each only when that word directly follows the
subcommand. `config use-context`, `config set-*` and `auth reconcile` still
fall through.

Replay of those 24 calls, main vs this branch: 22 asked on main, 11 still ask.
The 11 that stopped are the lakehouse SELECT payloads (3), tracker prose (5),
`kubectl config view`, a `--help` call and `airflow_import_errors`. What still
asks: `airflow_set_dag_paused` on prod, a preview deploy, an internal CLI run
with `--env prod`, a `gh api -X PATCH`, an `aws ecr describe-images` (the
shared classifier admits only `aws sts`), a loop over branch names holding
`prod`, and positional prose (`<tracker> add "<question naming prod>"`).
Positional prose is left asking on purpose: a positional sentence and a remote
program (`ssh host '<cmd>'`) have the same shape.

The message's first question now covers a call with no approval: such a call
says why it needs none (for example, that it only reads) instead of restating
an approval that was never given.

## Loops and substitutions whose every command is local (issue #1762)

The fallbacks above ask because order stops meaning anything inside a loop or
a substitution. Order only matters when a segment reaches beyond this machine.
So before falling back, the gate reads every command the shell would run, and
stays quiet when each one is read-only or local. On one install most of what
this gate still asked about read production in a loop
(`for r in ...; do aws iam list-role-policies --role-name $r ...; done`,
`for p in $(kubectl get pods -o name); do kubectl logs $p ...; done`).

The shape is closed. The gate is quiet only when all of these hold:

- **No heredoc and no `/dev/tcp` or `/dev/udp` path.** These keep the old
  answer: a heredoc body is input to a program whose reading the gate cannot
  check.
- **Every substitution can be extracted.** A walker that tracks single and
  double quotes and comments lifts each active `$( ... )` and backtick span,
  recursively, up to four levels, and puts one placeholder word in its place.
  Inside single quotes and comments both are text (a JMESPath `--query` value
  with backticks runs nothing), and an apostrophe in a comment opens no quote
  (`echo hi # don't` followed by a line with `$(...)` still has that
  substitution read).
  The walker refuses an unclosed span, a process substitution (`<(`, `>(`),
  ANSI-C quoting (`$'...'`, where `\'` is a quote character and a plain scan
  can read a running substitution as quoted text), a backslash inside a
  backtick body (bash removes it before `$`, so `` `echo \$(cmd)` `` runs
  `cmd`), and a fifth level.
- **Every line tokenizes.** The tokenizer drops a line it cannot parse; here
  that refuses (`safe_tokenize(..., strict=True)`), since the dropped line's
  command was never seen.
- **Every segment, in the command and in each substitution body, is one of:**
  a loop header or keyword (`for NAME in WORDS`, `do`, `done`, after leading
  keywords), an assignment, `export NAME=value`, a read-only or local segment
  by the rules above, or `aws <service> <read-op>` where the operation starts
  with `describe-`, `get-`, `list-`, `search-`, `query-` or `batch-get-` and
  directly follows the service. The shared classifier admits only `aws sts`;
  this gate reads the same prefix set for every service, because a read in
  production is not what it asks about.
- **No expanded word can change what a segment does.** A loop variable or a
  substitution's output reaches a command as words, which can carry a flag.
  An expanded word (`$...` or the placeholder) is allowed only as an argument
  of a command whose arguments cannot run a program or write elsewhere (`ls`,
  `cat`, `grep`, `echo`, `printf`, `jq`, `cut`, `wc`, `diff`, `basename`,
  `uniq`, `cd`, `mkdir`, `touch`, ...; the list is `_EXPANSION_SAFE`), or
  after the verb of `git`, `gh`, `kubectl`, `aws` or `docker`. Before the
  verb it could become the verb (`kubectl --context $c get` with
  `c='x delete'`). `gh api` (`-X DELETE`) and `git grep` (`-O <program>`)
  refuse an expanded word anywhere; `rg` (`--pre`), `find` (`-exec`), `sort`
  (`--compress-program`) and `sed` (the `e` command) are not in the list. An
  expanded command word (`$c delete ...`) refuses. A `git` subcommand that is
  local rather than read-only (`fetch`, `apply`, `commit`, ...) refuses an
  expanded word too: the local rule checks `--upload-pack` and
  `--unsafe-paths` only in literal words.
- **Every name the command sets is inert.** A `for` variable, a bare or
  prefix assignment and an `export` argument may set only a lower-case or
  one-letter name (a script's own variable) or one of `AWS_PROFILE`,
  `AWS_REGION`, `AWS_DEFAULT_REGION`, `KUBECONFIG`, which choose where a read
  goes as `--profile` and `--kubeconfig` already do. `PATH`,
  `GIT_EXTERNAL_DIFF`, a pager, `BASH_ENV` or `LD_PRELOAD` can make a
  read-only command run a program, so setting them refuses. A wrapper word
  that `strip_prefix` peels (`env`, `sudo`, `nice`, ...) must be literal and
  must not be `-S` / `--split-string`, since `env -S "<text>"` runs that
  text as the command.

Anything else keeps the old fallback, which asks. A function definition
(`f()`, `f ( )`, `function f`), `case`, `trap`, `coproc` and `select` refuse
wherever they appear: a function body sits in its definition's arguments, so
`mkdir () { kubectl delete ...; }` would otherwise read as a `mkdir`, and a
`case` pattern reads as the command word (`case ls in ls) kubectl delete`).
`eval`, `xargs`, `while read` and a call to a function are not read-only or
local, so they ask too. Any exception in this check refuses rather than
reaching the fail-open wrapper.

Accepted ceilings, unchanged from `main`: the shared read-only classifier,
which runs before this gate's own checks, reads `$var` as a literal word,
drops a line it cannot parse, and peels prefix assignments and wrapper
options (`GIT_PAGER=<program> git log`, `env -S '<command>' ls`). Such a
command with nothing else in it is
quiet on `main` and on this branch; the suite pins these shapes with a local
first segment so they reach the check above. A redirect into a file counts
as local here as in the split above, so a loop writing `> /mnt/<share>/f`
into a network mount is quiet, as `echo x > /mnt/<share>/f; mkdir y` already
is on `main`.

Replay over local session history (66,548 distinct Bash commands, not
committed): main asks 560, this branch asks 527. All 33 that stopped were read
by hand: `aws` describe, list and batch-get calls (20 of them depend on the
`aws` read rule), `kubectl get`, `logs` and `auth can-i`, `gh` reads, `git`
reads and local file reads in loops or substitutions. None writes to
production. No call moved from quiet to ask. What still asks in these shapes:
heredocs, internal CLIs run with a production flag, interpreters and scripts,
`date`, `curl`, a loop that redirects after `done`, and a `git` call after a
variable assignment (the closed git-local rule above).

## Operator notes

- **A name you create can carry the marker.** `\bprod-` also matches inside a
  branch, worktree directory or file name. A local write that names it is
  quiet (`git worktree add ../wt-prod-ops <sha>`, `git commit` inside it), but
  a call that reaches elsewhere still asks although nothing reaches
  production: `git push origin issue-12-prod-flag` asks, while
  `git push origin issue-12-flag` passes. Keep `prod-` out of names you
  create, and name a production ref's commit by SHA.
- **Read-only shapes stay quiet even when they name production**
  (`git -C ../wt-prod-ops status`, `kubectl --context prod-x get pods`). A
  report of a read-only call that asked is worth a replay against the current
  `impl.py` before it is filed: the shape is either missing from the
  allowlist above or carries a substitution or a writing redirect.

## Not yet done

- The blast-radius axis in the message is prose. Making it a required structured
  field is the part of issue #1043 that would actually mechanize; this draft only
  asks the question.
