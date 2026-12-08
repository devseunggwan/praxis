#!/usr/bin/env python3
"""PreToolUse guard: an irreversible production call re-reads its approval premise.

Two failures this gate exists for, both observed in one session minutes apart
(issue #1043), neither reachable by any existing hook:

1. PREMISE_DISSOLVED — approval was granted on a stated justification ("we have
   to run it to see whether the failing step passes"). Between the approval and
   the execution, a direct query showed the premise no longer held, and that
   observation was written up in the same turn. The call fired anyway.

2. COHORT_INHERITED — a blast radius measured empirically on the first target of
   a cohort was inherited by the rest without re-measurement. The third target
   was a different failure mode whose deletion steps had never executed, so two
   of the three axes were unmeasured for it.

Detection: fires on a mutating call (MCP tool classified as a mutation, or a
Bash segment invoking one of the mutating wrappers) whose arguments carry a
production phase marker. On a match it emits permissionDecision "ask" carrying
the two questions, rather than a hard block — the gate cannot decide whether the
premise still holds; only the operator can, and forcing that decision to be made
out loud at the call site is the whole mechanism.

Known ceiling, stated here rather than discovered later: this gate checks that an
approval record exists, names a justification, and names THIS target. It cannot
check that the justification is TRUE. Routing a guess through a schema check
converts it into something that reads like independent confirmation, which is its
own documented failure mode — see `Own-greencheck and SUT-comment are not
evidence` in the rules. The reach here is partial by construction.

Opt-out: embed `# approval-premise:ack <one-line premise re-read>` in the Bash
command. An MCP call carries no comment surface and its arguments are the
server's schema to define, so its acknowledgement is written to a hook-owned
file instead, whose path the gate's own message prints, and consumed by
the next call that would
otherwise be asked about. The marker is not a bypass token — it asserts that the
premise was re-read and states what it now says. Attaching it without having
done so is a false attestation.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path as _Path

sys.path.insert(0, str(_Path(__file__).resolve().parent.parent.parent / "_lib"))
from _hook_io import emit_decision  # type: ignore[import-not-found]  # noqa: E402
from _paths import resolve_cache_file  # type: ignore[import-not-found]  # noqa: E402
from _hook_runtime import fail_open  # type: ignore[import-not-found]  # noqa: E402
from _payload import read_payload  # type: ignore[import-not-found]  # noqa: E402
from block_message import format_block  # type: ignore[import-not-found]  # noqa: E402
from _mutating_call import (  # type: ignore[import-not-found]  # noqa: E402
    _AWS_READ_PREFIXES,
    _NONWRITING_REDIRECT_RE,
    MUTATING_MCP_VERBS,
    _SUBSTITUTION_RE,
    drop_prose_values,
    _segment_is_readonly,
    _is_inert_segment,
    _subcommand,
    bash_is_readonly,
    mcp_is_mutating,
)
from _hook_utils import (  # type: ignore[import-not-found]  # noqa: E402
    SHELL_KEYWORDS,
    SHELL_SEPARATORS,
    _closing_backtick,
    heredoc_sources,
    iter_command_starts,
    safe_tokenize,
    strip_heredoc_bodies,
    strip_prefix,
)

ACK_MARKER = "# approval-premise:ack"

# How to attest for a call that has no comment surface. The message prints the
# resolved path rather than the procedure: an opt-out nobody can find is an
# opt-out that does not exist.
def _ack_hint(path: str) -> str:
    return (
        "this call has no comment surface, so the acknowledgement goes in a "
        f"file: write {{\"premise\": \"<one line>\"}} to {path} and re-issue. "
        "It is consumed on read -- one acknowledgement covers one call."
    )

# The acknowledgement is an attestation that the premise was re-read and a
# statement of what it now says, so the statement is the part that matters: a
# bare marker attests nothing. Each surface is parsed only where it is declared
# -- the comment in the Bash command, the argument in the MCP input -- because a
# substring search over serialized input accepts the marker sitting inside an
# unrelated field, which no one wrote as an attestation.
ACK_WORD = ACK_MARKER.split("#", 1)[1].strip()

# A production phase marker arrives as a flag value, an MCP argument, or a
# quoted identifier. The named flags absorb the spacing and casing variants a
# literal list cannot (`--phase=prod`, `--phase  prod`, `-p PROD`); the quoted
# forms catch a serialized MCP argument.
#
# Bare `production` is deliberately absent. The read-only filter below narrows
# the Bash branch but is not exhaustive, so a marker that common on read-only
# commands (`kubectl get pods -n production`) would lean on the filter for
# every namespace query and turn this gate into the noise it exists to replace.
PROD_MARKER_RE = re.compile(
    r"""(?ix)
      (?: --phase | --profile | --env(?:ironment)? | -p ) \s*[=\s]\s* prod\w*
    | \bphase \s*=\s* ["']? prod \b
    | ["'] prod ["']
    | \bprod-
    """
)


def _carries_prod_marker(blob: str) -> bool:
    return PROD_MARKER_RE.search(blob) is not None


# Languages whose inline program is data to the shell. A shell is absent on
# purpose: `sh -c 'kubectl --context prod-x delete pod p'` names a production
# target in its program, so dropping that program would silence the one call
# this gate exists for.
_INTERPRETERS = frozenset((
    "python", "python2", "python3", "node", "nodejs", "deno", "bun",
    "perl", "ruby", "php", "Rscript", "osascript", "jq",
))

# `python -c "..."` / `node -e "..."` — the quoted program, so that a `prod`
# literal printed by the script is not read as the shell's own argument. A path
# prefix (`/usr/bin/python3`) is the same interpreter, as the heredoc opener
# check already treats it.
_INLINE_PROGRAM_RE = re.compile(
    r"""(?<![A-Za-z0-9_./-])(?:[^\s'"/]*/)*(?:%s)(?:[0-9.]*)\s+(?:-\w+\s+)*-[ce]\s+
        (?P<prog>'(?:[^']*)'|"(?:\\.|[^"\\])*")"""
    % "|".join(sorted(_INTERPRETERS)),
    re.VERBOSE,
)


# A `$(…)` or backtick run anywhere the shell reads: the shell runs its
# contents, so nothing around it is program text any more.
_SHELL_RUNS_RE = re.compile(r"\$\(|`")


def _strip_inline_programs(text: str) -> str:
    return _INLINE_PROGRAM_RE.sub(lambda m: m.group(0).replace(m.group("prog"), ""), text)


def _lone_interpreter(command: str, delimiters: frozenset[str]) -> bool:
    """True when the whole command is one simple call to an interpreter.

    Anything else — a pipeline, an `&&` chain, a substitution running a second
    command — keeps all of its text, because binding a body or a program to
    the command that owns it needs an analysis this gate does not have and
    every earlier attempt at one produced a bypass (issue #1449): a `$(python3
    -c …)` inside `kubectl --context` stripped the argument the gate exists to
    read, and a heredoc body line shaped like `python3 <<EOF` was credited
    with a `kubectl apply` manifest.
    """
    # A heredoc terminator survives `strip_heredoc_bodies` on its own line, so
    # the tokenizer reads it as a second command; it is punctuation, not one.
    segments = [seg for seg in iter_command_starts(safe_tokenize(command))
                if not (len(seg) == 1 and seg[0] in delimiters)]
    if len(segments) != 1:
        return False
    argv = strip_prefix(segments[0])
    return bool(argv) and argv[0].rsplit("/", 1)[-1] in _INTERPRETERS


def _bash_marker_text(command: str) -> str:
    """The part of `command` that can name the command's own target.

    A prod marker inside a non-shell interpreter's program is a string literal
    in another language, not an argument to anything the shell runs — issue
    #1428, where `python3 - <<'EOF'` rewriting a scratch file asked about a
    production target. The exclusion is deliberately narrow: only a command
    that is nothing but that interpreter call drops any text, and only its own
    single heredoc and inline `-c`/`-e` program. Everything else is kept.

    An unquoted heredoc body holding a substitution is kept whole: bash runs
    it before the interpreter ever sees the body, so that text is the shell's
    own call, and extracting only the substitution missed a nesting the
    extractor could not parse.
    """
    sources = heredoc_sources(command)
    if not _lone_interpreter(command, frozenset(delim for delim, _b, _q in sources)):
        return command
    if len(sources) > 1:
        return command  # a second heredoc is not this interpreter's program
    shell_text = strip_heredoc_bodies(command)
    if _SHELL_RUNS_RE.search(shell_text):
        return command  # the shell runs part of the argument text
    stripped = _strip_inline_programs(shell_text)
    if sources:
        _delim, body, quoted = sources[0]
        if not quoted and _SHELL_RUNS_RE.search(body):
            return command
    return stripped


# Writes that land on this machine, cannot start another program, and cannot
# overwrite an arbitrary path. A production call reaches something else, so a
# command made only of these and read-only segments has no production target,
# whatever its paths are named: `git commit -m "... prod-x ..."`, `git merge
# origin/prod`, `cmp a prod-load/b` (issue #1634). `rm`, `mv`, `cp`, `tee` and
# `ln` stay out: each can destroy a file in place, and a network mount does not
# announce itself in the path.
_LOCAL_BINARIES = frozenset(("cmp", "mkdir", "touch", "mktemp"))

# git subcommands that write only the local repository. `push`, `remote`,
# `config`, `submodule` and `send-email` reach elsewhere or configure what
# does; `rebase` is out because `--exec` runs a command per commit, and
# `clean` because it deletes untracked files the way `rm` does.
_LOCAL_GIT = frozenset((
    "add", "am", "apply", "branch", "checkout", "cherry-pick",
    "commit", "fetch", "init", "merge", "merge-base", "mv", "pull", "reset",
    "restore", "revert", "rm", "stash", "switch", "tag", "worktree",
))

# What git runs is set by more than its subcommand: global options before the
# subcommand (`-c`, `--config-env`, `--exec-path`, `--git-dir`, ...), the
# environment (`GIT_SSH_COMMAND`, `GIT_CONFIG_*`, `HOME`, `XDG_CONFIG_HOME`,
# `PAGER`, ...), and config written by an earlier `git config` in the same
# command (`core.hooksPath`, `core.sshCommand`). Listing the ways in one at a
# time kept missing the next one, so the rule is closed instead: a git segment
# is local only when its global part is at most `-C <dir>`, its own options
# do not name `--upload-pack` or `--unsafe-paths` (which lets `git apply`
# write outside the repository), in full or as any unambiguous prefix the
# subcommand's option parser accepts, and the command contains no variable
# assignment and no git segment that is not local.
_GIT_RUNS_PROGRAM = ("--upload-pack", "--unsafe-paths")

# `VAR=x`, `VAR+=x`, and the same after `env`, `export`, `declare`.
_ASSIGNMENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\+?=")

# Segments that make the order of the command meaningless: a loop body runs
# again after the segment that follows it, a function body runs where it is
# called, a trap runs at a signal or at exit, and a coprocess runs alongside
# what follows. Read from every token, not only a segment's first one, so a
# `builtin trap`, a `{ f() { ...; }; }` group or an `if` body is still seen.
_REORDERING = frozenset((
    "for", "while", "until", "select", "do", "function", "trap", "coproc",
))
# `f()`, `f(){`, and the `()` of `f () {`.
_FUNCTION_DEF_RE = re.compile(r"[^\s=()]*\(\)\{?")

# Bash opens these paths as sockets, so a redirect into one sends data to
# another host rather than writing a file on this machine.
_NETWORK_REDIRECT_RE = re.compile(r"/dev/(?:tcp|udp)/")


def _abbreviates(tokens: list[str], flags: tuple[str, ...]) -> bool:
    """A subcommand's parse-options accepts any unambiguous prefix of a long
    option, so `--upload=cmd` is `--upload-pack=cmd`."""
    names = (tok.split("=", 1)[0] for tok in tokens)
    return any(name.startswith("--") and len(name) > 2 and flag.startswith(name)
               for name in names for flag in flags)


def _git_is_local(argv: list[str]) -> bool:
    sub = _subcommand("git", argv)
    if sub not in _LOCAL_GIT:
        return False
    # The last occurrence bounds the global part: a value spelled like the
    # subcommand (`git -C commit -c ... commit`) then still counts as global.
    last = len(argv) - 1 - argv[::-1].index(sub)
    global_part = argv[1:last]
    i = 0
    while i < len(global_part):
        if global_part[i] != "-C":
            return False
        i += 2
    return not _abbreviates(argv[last + 1:], _GIT_RUNS_PROGRAM)


def _is_git(argv: list[str]) -> bool:
    argv = strip_prefix(argv)
    return bool(argv) and argv[0].rsplit("/", 1)[-1] == "git"


def _git_reconfigured(segments: list[list[str]]) -> bool:
    """True when something in the command can change what a git call runs."""
    if any(_ASSIGNMENT_RE.match(tok) for seg in segments for tok in seg):
        return True
    return any(_is_git(seg) and not _segment_is_readonly(seg)
               and not _git_is_local(strip_prefix(seg)) for seg in segments)


def _reorders(segments: list[list[str]],
              keywords: frozenset[str] = _REORDERING) -> bool:
    # `f ( ) {` reaches the tokenizer as separate `(` and `)` tokens.
    return any(tok in keywords or _FUNCTION_DEF_RE.fullmatch(tok)
               or (tok == "(" and seg[i + 1:i + 2] == [")"])
               for seg in segments for i, tok in enumerate(seg))


# What still refuses when every command is local: a function body sits in its
# definition's arguments (`mkdir () { kubectl delete ...; }` reads as a
# `mkdir`), a `case` pattern reads as the command word
# (`case ls in ls) kubectl delete ...`), and a trap, coprocess or `select`
# body runs out of line. A loop's body is ordinary segments, read like any
# other.
_DEFINES_CODE = (_REORDERING - {"for", "while", "until", "do"}) | {"case"}


def _segment_is_local(argv: list[str], git_reconfigured: bool = False) -> bool:
    if _segment_is_readonly(argv):
        return True
    argv = strip_prefix(argv)
    if not argv:
        return False
    binary = argv[0].rsplit("/", 1)[-1]
    if binary in _LOCAL_BINARIES or _help_only(argv):
        return True
    return binary == "git" and not git_reconfigured and _git_is_local(argv)


_BARE_WORD_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]*")
# Programs that run another program or a script: `bash deploy-prod.sh --help`
# runs the script and hands it `--help`, which the script may ignore.
_RUNNER_BINARIES = frozenset((
    "sh", "bash", "zsh", "dash", "ksh", "fish", "python", "python3", "node",
    "deno", "bun", "ruby", "perl", "php", "env", "sudo", "doas", "xargs",
    "exec", "nohup", "time", "timeout", "nice", "make", "npx", "uvx", "uv",
    "pnpm", "npm", "yarn", "poetry", "pipx", "go", "cargo", "java", "dotnet",
))
_SCRIPT_SUFFIX_RE = re.compile(r"\.(?:sh|bash|zsh|py|js|mjs|cjs|ts|rb|pl|php)$")


def _help_only(argv: list[str]) -> bool:
    """`<cli> [word ...] --help`: the call prints usage and acts on nothing.

    Closed shape: `--help` is the last token and every token before it is a
    bare word, so no flag can take `--help` as its value (`--message --help`)
    and no other option rides along. The program must be a CLI, not a
    runner or a script: either of those passes `--help` on to code that may
    not read it. A compiled CLI that ignores `--help` is the shape this
    still trusts (spec: Prose, read-only query payloads and `--help`).
    """
    binary = argv[0].rsplit("/", 1)[-1] if argv else ""
    if binary in _RUNNER_BINARIES or binary.startswith("python") \
            or _SCRIPT_SUFFIX_RE.search(binary):
        return False
    return (len(argv) >= 2 and argv[-1] == "--help"
            and all(_BARE_WORD_RE.fullmatch(tok) for tok in argv[1:-1]))

# A JSON argument that is nothing but a read-only SQL query and where to run
# it -- `lh.py lakehouse_query '{"phase":"prod","query":"SELECT ..."}'`. Its
# `phase` names production, but what it does there is read (issue #1659:
# every such call on one install asked). Closed key set; any other key, a
# nested value, or a query that is not one read-only statement keeps the
# token in scope.
_QUERY_FIELDS = ("query", "sql", "statement")
_QUERY_PAYLOAD_KEYS = frozenset(_QUERY_FIELDS + (
    "phase", "limit", "max_rows", "catalog", "schema", "database",
))
# Literals, quoted identifiers and comments, removed before the keyword scan
# so `WHERE note = 'drop'` is not a write and `-- delete` is not either.
_SQL_NOISE_RE = re.compile(
    r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"|`[^`]*`|--[^\n]*|/\*.*?\*/", re.S)
_SQL_READ_START_RE = re.compile(
    r"\s*\(*\s*(?:select|with|show|describe|desc|explain|values)\b", re.I)
# Any of these anywhere keeps the ask: a write statement, `SELECT ... INTO`,
# `EXPLAIN ANALYZE` (which runs the statement), a session change, or a
# `WITH ... DELETE`. A column with one of these names costs one question.
_SQL_WRITE_WORD_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:insert|update|delete|merge|upsert|replace|drop|create"
    r"|alter|truncate|grant|revoke|deny|call|exec|execute|copy|unload|vacuum"
    r"|optimize|refresh|analyze|set|reset|use|commit|rollback|lock|into"
    r"|prepare|deallocate|load|comment|rename|kill|attach|detach|install"
    r"|pragma)(?![A-Za-z0-9_])", re.I)


# Functions a SELECT can call to act on the server: end or cancel sessions,
# change settings, take locks, move sequences, read or write server files,
# reach another database, or run a vendor system procedure. Denied by name
# family; any other function call (`count(*)`, `date_trunc(...)`) reads.
_SQL_ACTING_CALL_RE = re.compile(
    r"(?<![A-Za-z0-9_$])(?:pg_\w+|set_config|nextval|setval|lo_\w+|dblink\w*"
    r"|system\$\w+|sys_\w+|xp_\w+|sp_\w+|dbms_\w+|utl_\w+|sleep|benchmark"
    r"|load_file|query_to_xml)\s*\(", re.I)


def _sql_is_readonly(sql: str) -> bool:
    text = _SQL_NOISE_RE.sub(" ", sql)
    if "'" in text or '"' in text or "`" in text or "/*" in text:
        return False  # an unterminated literal: the scan cannot place it
    statements = [s for s in text.split(";") if s.strip()]
    return (len(statements) == 1
            and _SQL_READ_START_RE.match(statements[0]) is not None
            and _SQL_WRITE_WORD_RE.search(statements[0]) is None
            and _SQL_ACTING_CALL_RE.search(statements[0]) is None)


def _is_readonly_query_payload(tok: str) -> bool:
    if not tok.lstrip().startswith("{"):
        return False
    try:
        payload = json.loads(tok)
    except ValueError:
        return False
    if not isinstance(payload, dict) or not payload:
        return False
    if not set(payload) <= _QUERY_PAYLOAD_KEYS:
        return False
    if any(isinstance(v, (dict, list)) for v in payload.values()):
        return False
    queries = [payload[k] for k in _QUERY_FIELDS if k in payload]
    return bool(queries) and all(isinstance(q, str) and _sql_is_readonly(q)
                                 for q in queries)


def _names_write_verb(tok: str) -> bool:
    return bool(set(re.split(r"[_\-]", tok.lower())) & MUTATING_MCP_VERBS)


def _target_tokens(argv: list[str]) -> list[str]:
    """argv without the tokens that cannot name what the call acts on.

    Dropped: a prose option value, and a read-only query payload -- the
    latter only while no other word of the segment names a write verb, so
    `lh.py lakehouse_delete '{"query": "SELECT 1", ...}'` keeps its payload.
    """
    keep = drop_prose_values(argv)
    payloads = [tok for tok in keep if _is_readonly_query_payload(tok)]
    if not payloads:
        return keep
    words = [tok for tok in keep
             if tok not in payloads and not tok.startswith("-")]
    if any(_names_write_verb(tok) for tok in words):
        return keep
    return [tok for tok in keep if tok not in payloads]


def _segment_names_prod(argv: list[str]) -> bool:
    # The tokenizer drops quotes, so `--context "prod"` arrives as a bare
    # `prod` token and `--stage="prod"` / `ENV="prod"` as `...=prod`; the
    # quoted-form alternative of the marker would miss both.
    return (_carries_prod_marker(" ".join(argv))
            or any(tok.rsplit("=", 1)[-1].lower() == "prod" for tok in argv))


def _segments_with_pipes(tokens: list[str]) -> list[tuple[list[str], bool]]:
    """Each command segment, and whether a `|` or `|&` feeds it into the
    next one."""
    out: list[tuple[list[str], bool]] = []
    start = 0
    for i, tok in enumerate(tokens):
        if tok in SHELL_SEPARATORS or tok == "|&":
            if start < i:
                out.append((tokens[start:i], tok in ("|", "|&")))
            start = i + 1
    if start < len(tokens):
        out.append((tokens[start:], False))
    return out


def _prod_output_reaches_remote(
        segments: list[tuple[list[str], bool]], git_reconfigured: bool) -> bool:
    """A production read piped into a later member that is not local.

    Dropping the read's payload clears the read itself, not what its output
    feeds: `lh.py query '{"phase":"prod",...}' | kubectl apply -f -` applies
    production data. A local consumer (`| tee out.txt`) stays quiet.
    """
    for i, (seg, piped) in enumerate(segments):
        if not piped or not _segment_names_prod(seg):
            continue
        j = i + 1
        while j < len(segments):
            consumer = segments[j][0]
            sink = strip_prefix(consumer)[:1] == ["tee"]  # saves the output here
            if not sink and not _segment_is_local(consumer, git_reconfigured):
                return True
            if not segments[j][1]:
                break
            j += 1
    return False


# --- Every command local: the closed shape for loops and `$(...)` ---------
#
# A loop or a substitution makes the order of segments meaningless, so the
# split below cannot tell whether the marker names a remote segment's target.
# Order only matters when a remote segment exists. When every command the
# shell would run, inside each loop body and each substitution included, is
# read-only or local, nothing reaches production wherever the marker sits.
# The shape is closed: a command not recognised as read-only or local, a
# substitution the walker cannot extract, a line the tokenizer cannot parse,
# or an expansion where it could change what a command does keeps the ask.

_SUBST_WORD = "__praxis_subst__"
_MAX_SUBST_DEPTH = 4
# bash reads `#` as a comment only at the start of a word.
_WORD_BREAK = " \t\n;|&()<>"


def _comment_at(text: str, i: int) -> bool:
    return text[i] == "#" and (i == 0 or text[i - 1] in _WORD_BREAK)


def _line_end(text: str, i: int) -> int:
    end = text.find("\n", i)
    return len(text) if end == -1 else end


def _span_end(text: str, start: int) -> int | None:
    """Index of the `)` closing a `$(` whose body starts at `start`, or None.

    Quote-, comment- and nesting-aware like the shell, so `)` inside a quoted
    string or a comment does not close the span, and an apostrophe inside a
    comment does not open a quote."""
    depth, i, n = 1, start, len(text)
    in_double = False
    while i < n:
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if text.startswith("$(", i):
            inner = _span_end(text, i + 2)
            if inner is None:
                return None
            i = inner + 1
            continue
        if ch == "`":
            close = _closing_backtick(text, i + 1)
            if close is None:
                return None
            i = close + 1
            continue
        if in_double:
            in_double = ch != '"'
        elif ch == "'":
            close = text.find("'", i + 1)
            if close == -1:
                return None
            i = close
        elif ch == '"':
            in_double = True
        elif _comment_at(text, i):
            i = _line_end(text, i)
            continue
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if not depth:
                return i
        i += 1
    return None


def _split_substitutions(text: str) -> tuple[str, list[str]] | None:
    """`text` with each active `$( ... )` / backtick span replaced by one
    word, and the inner text of those spans; None when one cannot be closed,
    a process substitution runs, or the quoting is one this walker does not
    model. Inside single quotes and comments both are text."""
    out: list[str] = []
    spans: list[str] = []
    i, n = 0, len(text)
    in_single = in_double = False
    while i < n:
        ch = text[i]
        if in_single:
            in_single = ch != "'"
            out.append(ch)
            i += 1
            continue
        if ch == "\\":
            out.append(text[i:i + 2])
            i += 2
            continue
        if not in_double and _comment_at(text, i):
            end = _line_end(text, i)
            out.append(text[i:end])
            i = end
            continue
        if ch == "'" and not in_double:
            in_single = True
        elif ch == '"':
            in_double = not in_double
        elif text.startswith(("<(", ">(", "$'"), i):
            return None
        elif text.startswith("$(", i) or ch == "`":
            start = i + (2 if ch == "$" else 1)
            end = (_span_end(text, start) if ch == "$"
                   else _closing_backtick(text, start))
            if end is None:
                return None
            if ch == "`" and "\\" in text[start:end]:
                return None  # bash removes `\` before `$`, `` ` `` or `\` in a backtick body
            spans.append(text[start:end])
            out.append(_SUBST_WORD)
            i = end + 1
            continue
        out.append(ch)
        i += 1
    return "".join(out), spans


def _command_texts(command: str, depth: int = 0) -> list[str] | None:
    """`command` and every substitution body it runs, or None when one of
    them cannot be extracted."""
    split = _split_substitutions(command)
    if split is None:
        return None
    outer, spans = split
    if spans and depth >= _MAX_SUBST_DEPTH:
        return None
    texts = [outer]
    for span in spans:
        inner = _command_texts(span, depth + 1)
        if inner is None:
            return None
        texts.extend(inner)
    return texts


# Binaries whose arguments cannot make them run a program or write anywhere
# but this machine, so an expanded argument (`$var`, a substitution's output)
# is as harmless as a literal one. `rg` (`--pre`), `find` (`-exec`), `sort`
# (`--compress-program`) and `sed` (the `e` command) are absent: an expanded
# word can carry the flag that runs a program.
_EXPANSION_SAFE = frozenset((
    "ls", "cat", "head", "tail", "wc", "grep", "egrep", "fgrep", "echo",
    "printf", "jq", "cut", "tr", "column", "diff", "file", "stat", "du", "df",
    "which", "type", "pwd", "basename", "dirname", "realpath", "true",
    "false", ":", "uniq", "cd", "cmp", "mkdir", "touch", "mktemp",
))
# Verb-first CLIs: an expansion before the verb can become the verb or shift
# it (`kubectl --context $(echo x delete) get`), one after it is a value.
# `gh api` (`-X DELETE`) and `git grep` (`-O <program>`) take an expanded
# flag that writes or runs something, so they refuse any expansion; so does a
# git subcommand that is local rather than read-only, since an expanded
# `--upload-pack=<program>` or `--unsafe-paths` gets past the literal check
# in `_git_is_local`.
_VERB_BINARIES = frozenset(("git", "gh", "kubectl", "aws", "docker"))


def _is_expanded(tok: str) -> bool:
    return "$" in tok or _SUBST_WORD in tok


# Names a loop, an assignment or `export` may set without changing what a
# later command runs. Closed: a lower-case or one-letter name is a script's
# own variable, and four names only choose which AWS profile, region or
# kube config a read uses, as `--profile` and `--kubeconfig` already do.
# Anything else (`PATH`, `GIT_EXTERNAL_DIFF`, `PAGER`, `BASH_ENV`,
# `LD_PRELOAD`, `DYLD_*`, ...) can make a read-only command run a program.
_TARGET_VARS = frozenset(("AWS_PROFILE", "AWS_REGION", "AWS_DEFAULT_REGION", "KUBECONFIG"))
_SCRIPT_VAR_RE = re.compile(r"[a-z_][a-z0-9_]*|[A-Z]")


def _sets_only_inert_names(argv: list[str]) -> bool:
    """Every name the segment assigns -- a `for` variable, a prefix or bare
    assignment, an `export` argument -- is a script variable or a target
    selector, and no peeled wrapper word can carry a command: `strip_prefix`
    drops `env -S "<command>"`, which env then runs."""
    rest = strip_prefix(argv)
    peeled = argv[:len(argv) - len(rest)]
    wrapper_words = [tok for tok in peeled if not _ASSIGNMENT_RE.match(tok)]
    if any(_is_expanded(tok) or tok.startswith(("-S", "--split-string"))
           for tok in wrapper_words):
        return False
    names = [tok.split("=", 1)[0].rstrip("+") for tok in peeled if _ASSIGNMENT_RE.match(tok)]
    if "for" in peeled:
        names.append(rest[0] if rest else "")
    if rest[:1] == ["export"]:
        names.extend(tok.split("=", 1)[0] for tok in rest[1:])
    return all(name in _TARGET_VARS or _SCRIPT_VAR_RE.fullmatch(name) for name in names)


def _is_header(argv: list[str]) -> bool:
    """Assignments, keywords, or a `for NAME in WORDS` header after leading
    keywords (`do for x in ...`): the words become values, checked where a
    command expands them."""
    i = 0
    while i < len(argv) and argv[i] in SHELL_KEYWORDS and argv[i] != "for":
        i += 1
    return i == len(argv) or _is_inert_segment(argv[i:])


def _verb_index(binary: str, argv: list[str], sub: str) -> int:
    """Where `_subcommand` found `sub`: an earlier token spelled the same may
    be a flag's value (`kubectl -n get ... get`)."""
    return next((i for i, tok in enumerate(argv)
                 if tok == sub and _subcommand(binary, argv[:i + 1]) == sub),
                len(argv))


def _expansions_are_inert(argv: list[str]) -> bool:
    if _is_header(argv):
        return True
    argv = strip_prefix(argv)
    expanded = [i for i, tok in enumerate(argv) if _is_expanded(tok)]
    if not expanded:
        return True
    if expanded[0] == 0:
        return False  # the command word itself is expanded
    binary = argv[0].rsplit("/", 1)[-1]
    if binary in _EXPANSION_SAFE:
        return True
    if binary not in _VERB_BINARIES:
        return False
    sub = _subcommand(binary, argv)
    if sub is None or (binary, sub) in (("gh", "api"), ("git", "grep")):
        return False
    if binary == "git" and not _segment_is_readonly(argv):
        return False
    return expanded[0] > _verb_index(binary, argv, sub)


# `aws <service> <read-op>`, the verb read as a query: the closed prefix set
# the shared classifier already names (`describe-`, `get-`, `list-`, ...).
# The shared classifier admits only `aws sts`; this gate reads the same shape
# for every service, because a read in production is not what it asks about.
# Global options must precede the service and the operation must follow it
# directly; `_expansions_are_inert` already refuses an expanded word before
# the service, which could carry another operation.
def _aws_reads(argv: list[str]) -> bool:
    argv = strip_prefix(argv)
    if not argv or argv[0].rsplit("/", 1)[-1] != "aws":
        return False
    service = _subcommand("aws", argv)
    if service is None:
        return False
    at = _verb_index("aws", argv, service)
    op = argv[at + 1] if at + 1 < len(argv) else ""
    return op.startswith(_AWS_READ_PREFIXES)


# `export NAME=value ...`: an assignment, as a bare `NAME=value` already is.
_EXPORT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:=.*)?", re.S)


def _is_export(argv: list[str]) -> bool:
    return (len(argv) >= 2 and argv[0] == "export"
            and all(_EXPORT_RE.fullmatch(tok) for tok in argv[1:]))


def _every_command_is_local(command: str) -> bool:
    """True when every command the shell would run -- each segment, each loop
    body, each substitution body -- is read-only or local, with no expanded
    word placed where it could change that.

    Any exception refuses: `main` is fail-open, so one escaping from here
    would release the call."""
    try:
        return _walk_every_command(command)
    except Exception:
        return False


def _walk_every_command(command: str) -> bool:
    texts = _command_texts(command)
    if texts is None:
        return False
    segments: list[list[str]] = []
    for text in texts:
        try:
            tokens = safe_tokenize(_NONWRITING_REDIRECT_RE.sub(" ", text), strict=True)
        except ValueError:
            return False  # a line the tokenizer cannot read hides its command
        segments.extend(seg for seg, _pipe in _segments_with_pipes(tokens))
    if not segments or _reorders(segments, _DEFINES_CODE):
        return False
    git_reconfigured = _git_reconfigured(segments)
    return all(
        _sets_only_inert_names(seg)
        and (_is_header(seg) or _is_export(seg)
             or (_expansions_are_inert(seg)
                 and (_segment_is_local(seg, git_reconfigured) or _aws_reads(seg))))
        for seg in segments)


def _bash_reaches_prod(command: str) -> bool:
    """True when a segment that reaches beyond this machine can act on the
    production target the command names.

    Called only after the whole command has carried a marker and failed the
    read-only test. A local write is not a production call (issue #1634: 26
    of 29 asks on one install were local commits, merges, compares and reads
    of a path with `prod` in it), so the gate asks only when a segment that
    is neither read-only nor local exists, and the marker sits in that
    segment, in its pipeline, or before it -- `kubectl --context prod-x get
    pods && kubectl delete pod x` deletes in whatever context is current, and
    a `cd` or assignment carries the target forward. A marker that only
    follows every such segment names something the call already finished
    acting on.

    Anything this split cannot see keeps the old whole-command answer: a
    substitution or heredoc (the tokenizer blanks bodies the shell runs or
    feeds), a loop, function, trap or coprocess (order stops meaning
    anything), a background `&` (the backgrounded segment is still running
    when the next one starts), a `/dev/tcp` or `/dev/udp` path (a redirect
    into it is a network write), and a marker that no segment carries (it sat
    in text the tokenizer dropped). Before that fallback, a command whose
    every command -- loop bodies and substitution bodies included -- is
    read-only or local is quiet (`_every_command_is_local`).
    """
    if heredoc_sources(command) or _NETWORK_REDIRECT_RE.search(command):
        return True
    if _every_command_is_local(command):
        return False
    if _SUBSTITUTION_RE.search(command):
        return True
    tokens = safe_tokenize(_NONWRITING_REDIRECT_RE.sub(" ", command))
    if "&" in tokens:
        return True
    segments = _segments_with_pipes(tokens)
    if not segments:
        return True
    if _reorders([seg for seg, _pipe in segments]):
        return True
    if not any(_segment_names_prod(seg) for seg, _p in segments):
        return True
    # The marker is in the tokens, but only inside prose or a read-only query
    # payload: nothing the call acts on is named production.
    named = [i for i, (seg, _p) in enumerate(segments)
             if _segment_names_prod(_target_tokens(seg))]
    git_reconfigured = _git_reconfigured([seg for seg, _p in segments])
    if _prod_output_reaches_remote(segments, git_reconfigured):
        return True
    if not named:
        return False
    remote = [i for i, (seg, _p) in enumerate(segments)
              if not _segment_is_local(seg, git_reconfigured)]
    if not remote:
        return False
    # A pipeline runs its members together, so a remote segment acts for the
    # whole pipeline it belongs to: extend it to the pipeline's last member.
    reach_end = 0
    for i in remote:
        end = i
        while end < len(segments) - 1 and segments[end][1]:
            end += 1
        reach_end = max(reach_end, end)
    return named[0] <= reach_end


# The two questions are the whole point of the gate, so they live in the
# `correct_path` field the shared renderer prints under "Do this instead".
_ANSWER_BOTH = (
    "answer both before this executes -- "
    "(1) PREMISE: if an approval covers this call, restate in one line the "
    "justification it was granted on, and say whether anything observed SINCE "
    "has made it false; if it has, this is not an approved action any more, so "
    "re-ask. If no approval was given, say instead why the call needs none -- "
    "for example that it only reads the production target. "
    "(2) TARGET: was the blast radius measured on THIS target, or inherited from "
    "another member of the same cohort? An enumeration measured on target A is "
    "not evidence about target B, and it covers the outward side-effect axis "
    "(mail, webhook, channel post, customer notification), not only the data "
    "surfaces."
)


def _message(tool_name: str, target: str, session_id: str = "") -> str:
    answer = _ANSWER_BOTH
    if tool_name.startswith("mcp__") and session_id:
        answer = f"{_ANSWER_BOTH} {_ack_hint(_ack_file(session_id))}"
    return format_block(
        rule_name="approval premise re-read",
        why="an approval covers the option, not an option whose premise has "
            f"since dissolved -- {tool_name} names a production target "
            f"({target or 'unnamed'})",
        correct_path=answer,
        # The acknowledgement comment is an attestation the agent writes after
        # actually re-reading, not an env-var bypass; an env var would let the
        # session disable the gate for itself.
        bypass_env=None,
        reference="hooks/preflight-gate/approval-premise-reread-gate/spec.md",
    )


_COMMENT_BOUNDARY = " \t;|&()<>"


def _first_unquoted_comment(command: str) -> int | None:
    """Index of the `#` that bash would read as opening the first comment.

    `safe_tokenize` strips quote delimiters, so after it a quoted `'#'` and a
    real comment opener are the same token -- which is why this walks the raw
    text instead. Quote state and the word boundary both have to hold: bash
    reads `#` as a comment only at the start of a word, and not at all inside
    quotes.
    """
    quote = ""
    i = 0
    while i < len(command):
        ch = command[i]
        if quote:
            if ch == "\\" and quote == '"':
                i += 2
                continue
            if ch == quote:
                quote = ""
            i += 1
            continue
        if ch == "\\":
            i += 2
            continue
        if ch in "'\"":
            quote = ch
            i += 1
            continue
        if ch == "#" and (i == 0 or command[i - 1] in _COMMENT_BOUNDARY):
            return i
        i += 1
    return None


def _bash_ack(command: str) -> bool:
    """True when the command's FIRST comment is the marker plus a premise.

    Position decides, not presence, and four positions are wrong. A quoted
    occurrence is data whether it is the whole marker (`-f body='# ...'`) or
    just the `#` (`bash -c '...' '#' approval-premise:ack`), so the opener is
    found in the raw text with quote state intact. A marker inside an *earlier*
    comment is prose about the marker. And a marker on an earlier line attests
    for that line, not for a mutation below it, so nothing may follow the
    comment's own line.
    """
    idx = _first_unquoted_comment(command)
    if idx is None:
        return False
    comment = command[idx + 1:]
    newline = comment.find("\n")
    if newline != -1:
        if command[idx + 1 + newline + 1:].strip():
            return False  # a command follows on a later line
        comment = comment[:newline]
    body = comment.strip()
    if not body.startswith(ACK_WORD):
        return False
    premise = body[len(ACK_WORD):]
    if premise and not premise[:1].isspace():
        return False  # the marker ran into a longer word
    return bool(premise.strip())


def _ack_file(session_id: str) -> str:
    return resolve_cache_file(f"approval-premise-ack-{session_id}.json",
                              session_id=session_id)


def _mcp_ack(session_id: str) -> bool:
    """True when this session left a premise in the hook-owned ack file.

    An MCP call has no comment surface, and its arguments belong to the
    server's schema: a synthetic `approval_premise_ack` field is rejected
    outright by a server that validates its input, so the quiet path it
    described was not reachable at runtime for any such tool.

    The file is *claimed* before it is read, by renaming it to a pid-unique
    path. Reading and then unlinking loses the race two concurrent hook
    processes for one session can run: both open the file before either
    unlinks, and one acknowledgement passes two calls. `os.rename` is atomic,
    so exactly one process gets the file and the other sees it gone.
    """
    if not session_id:
        return False
    path = _ack_file(session_id)
    claim = f"{path}.claim-{os.getpid()}"
    try:
        os.rename(path, claim)
    except OSError:
        return False  # absent, or another process claimed it first
    try:
        with open(claim, encoding="utf-8") as fh:
            premise = (json.load(fh) or {}).get("premise")
    except Exception:
        return False  # unreadable or malformed: the gate asks
    finally:
        try:
            os.unlink(claim)
        except OSError:
            pass
    return isinstance(premise, str) and bool(premise.strip())


@fail_open
def main() -> int:
    payload = read_payload()
    if payload is None:
        return 0  # fail open — a malformed payload must not block the session

    session_id = str(payload.get("session_id") or "")
    tool_name = payload.get("tool_name", "") or ""
    tool_input = payload.get("tool_input", {}) or {}
    blob = json.dumps(tool_input, ensure_ascii=False)

    if tool_name == "Bash":
        command = tool_input.get("command", "") or ""
        if _bash_ack(command):
            return 0
        if not _carries_prod_marker(_bash_marker_text(command)):
            return 0
        if bash_is_readonly(command):
            return 0
        if not _bash_reaches_prod(command):
            return 0
        target = command.strip().splitlines()[0][:120]
    elif mcp_is_mutating(tool_name):
        # Marker first: the ack file is consumed on read, so testing it before
        # this would let an unrelated non-production mutation eat the premise
        # written for the production call that is about to be re-issued.
        if not _carries_prod_marker(blob):
            return 0
        if _mcp_ack(session_id):
            return 0
        target = str(tool_input.get("dag_id") or tool_input.get("conf") or "")[:120]
    else:
        return 0

    emit_decision("ask", _message(tool_name, target, session_id))
    return 0


if __name__ == "__main__":
    sys.exit(main())
