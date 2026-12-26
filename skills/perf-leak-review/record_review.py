#!/usr/bin/env python3
"""Record a perf-leak-review run against one PR head, for the merge gate (issue #1667).

  record_review.py prepare --pr <PR URL> [--in <checkout>]
      Fetch the PR's head sha and diff (`gh pr diff`), write the diff under the
      praxis state dir, and print its path. Review that diff with the skill.
      When GitHub refuses the diff as too_large, `--in` names a checkout at the
      PR head and the diff is built there instead: `<base>` is fetched from
      the PR's base repository and diffed as `<base tip>...<head>`.

  record_review.py commit --pr <PR URL> --envelope <file> [--in <checkout>]
      Re-read the head and the diff and refuse if either moved since
      `prepare` (an `index` line still matches when GitHub abbreviated its
      blob ids to another length); validate the envelope
      with validate_findings.py; write the
      record the merge-gate `perfleak` check looks up; print one
      verification-anchor row.

  record_review.py run --pr <PR URL> --repo <checkout> [--profile <name>] [--timeout <s>]
      `prepare`, then run the reviewer as a Hermes one-shot session
      (`hermes -p <profile> chat -Q --oneshot --query-file <prompt>`) over the
      checkout, which must be clean at the PR head; take the one envelope from
      its stdout; for an empty envelope, confirm from that profile's
      state.db that it read the diff and every changed code file (test
      files excluded); then
      `commit`. The record is the one `commit` writes. The checkout also
      serves as `--in` when GitHub refuses the diff as too_large.

The record says the review ran on this head. Its findings are candidates and
the gate never reads them as a verdict.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, NamedTuple

_SKILL_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(_SKILL_DIR.parent.parent / "hooks" / "_lib"))
sys.path.insert(0, str(_SKILL_DIR))
from _perf_leak_record import parse_pr_url, record_dir, record_path  # type: ignore[import-not-found]  # noqa: E402
from validate_findings import DEFECT_CLASSES  # noqa: E402

_VALIDATOR = _SKILL_DIR / "validate_findings.py"
_FENCE = re.compile(r"^\s*```(?:json)?\s*\n(?P<body>.*?)\n\s*```\s*$", re.S)
_CLASSES = tuple(DEFECT_CLASSES)
_BRIEF = _SKILL_DIR / "references" / "reviewer-brief.md"
# Changed files a perf/leak reviewer has nothing to read in
_NON_CODE = (".md", ".markdown", ".rst", ".txt", ".json", ".lock", ".csv", ".svg", ".png", ".jpg", ".gif", ".snap")
# Test files: the brief's read budget is the hunks' lifecycle sites, and reviewers skip tests
_TEST_DIRS = frozenset({"test", "tests", "__tests__", "spec"})
_TEST_NAME = re.compile(r"^(?:test_.+|conftest\.py|.+_(?:test|spec)\..+|.+\.(?:test|spec)\..+|.+Tests?\..+)$")
_SESSION_ID = re.compile(r"^session_id:\s*(\S+)\s*$", re.M)
# `index <old>..<new>[ <mode>]` header of one file's diff
_INDEX_LINE = re.compile(r"index (?P<old>[0-9a-f]+)\.\.(?P<new>[0-9a-f]+)(?P<rest>(?: .*)?)")
_MIN_ABBREV = 7  # git's default abbreviation; shorter ids are not trusted to name one blob


class RecordError(Exception):
    pass


def _gh(args: list[str]) -> str:
    result = subprocess.run(["gh", *args], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RecordError(f"gh {' '.join(args[:2])} failed: {result.stderr.strip()}")
    return result.stdout


def _git(checkout: str, args: list[str]) -> str:
    # A fetch that needs credentials fails instead of waiting on a prompt no one answers
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    result = subprocess.run(["git", "-C", checkout, *args], capture_output=True, text=True, check=False, env=env)
    if result.returncode != 0:
        raise RecordError(f"git {' '.join(args[:2])} failed in {checkout}: {result.stderr.strip()}")
    return result.stdout


def _local_diff(checkout: str, url: str, base: str, head: str) -> str:
    """The PR diff from a local checkout at `head`: the merge-base diff `gh pr diff` returns.

    The files and every added and removed line match GitHub's; blob abbreviations
    in `index` lines and hunk-header context may differ, and both steps build the
    diff the same way, so `commit` still compares like with like.

    The base is fetched from the PR's own base repository, not the checkout's
    `origin`: in a fork clone `origin/<base>` is the fork's branch, and a
    single-branch clone may not track `<base>` at all.
    """
    if _git(checkout, ["rev-parse", "HEAD"]).strip() != head:
        raise RecordError(f"{checkout} is not checked out at the PR head {head[:7]}")
    host, owner, repo, _ = parse_pr_url(url) or ("", "", "", "")
    clone_url = _gh(["api", "--hostname", host, f"repos/{owner}/{repo}", "--jq", ".clone_url"]).strip()
    _git(checkout, ["fetch", "-q", "--no-tags", clone_url, f"refs/heads/{base}"])
    base_sha = _git(checkout, ["rev-parse", "--verify", "FETCH_HEAD^{commit}"]).strip()
    # Fixed format whatever the user's git config says: `_code_files` and
    # `_header_path` parse plain `diff --git a/<p> b/<p>` headers.
    return _git(checkout, ["diff", "--no-color", "--no-ext-diff", "--no-textconv", "--no-relative",
                           "--src-prefix=a/", "--dst-prefix=b/", f"{base_sha}...{head}"])


def _live(pr: str, checkout: str | None = None) -> tuple[str, str, str]:
    """(canonical url, head sha, diff) of the PR as GitHub has it now."""
    url, head, base = _gh(["pr", "view", pr, "--json", "url,headRefOid,baseRefName",
                           "-q", '.url + " " + .headRefOid + " " + .baseRefName']).split()
    try:
        diff = _gh(["pr", "diff", pr])
    except RecordError as exc:
        # GitHub refuses diffs over its size cap; a checkout at the same head gives the same diff
        if "too_large" not in str(exc):
            raise
        if checkout is None:
            raise RecordError(f"{exc}; pass --in <checkout at the PR head> to diff it locally") from exc
        diff = _local_diff(checkout, url, base, head)
    if not diff.strip():
        raise RecordError(f"{url} has an empty diff; there is nothing to review")
    return url, head, diff


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _same_blob(a: str, b: str) -> bool:
    # Two abbreviations name one blob when the shorter one starts the longer one
    short, long = sorted((a, b), key=len)
    return len(short) >= _MIN_ABBREV and long.startswith(short)


def _same_line(a: str, b: str) -> bool:
    if a == b:
        return True
    ia, ib = _INDEX_LINE.fullmatch(a), _INDEX_LINE.fullmatch(b)
    return bool(ia and ib and ia["rest"] == ib["rest"]
                and _same_blob(ia["old"], ib["old"]) and _same_blob(ia["new"], ib["new"]))


def _same_diff(prepared: str, live: str) -> bool:
    """True when `live` is the prepared diff, re-rendered.

    GitHub abbreviates `index` blob ids to 8 characters on one call and 9 on
    the next at the same head, so those lines match when one id starts the
    other. Every other line must match byte for byte.
    """
    a, b = prepared.split("\n"), live.split("\n")
    return len(a) == len(b) and all(_same_line(x, y) for x, y in zip(a, b))


def _paths(url: str, head: str) -> tuple[str, str, str]:
    record = record_path(url, head)
    if record is None:
        raise RecordError(f"not a PR URL with a 40-char head: {url} {head}")
    return record, record_path(url, head, ".diff") or "", record_path(url, head, ".pending.json") or ""


def _publish(path: str, text: str) -> None:
    """Write `text` to `path` through a same-directory temp file, so a failed write leaves no record."""
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        Path(tmp).write_text(text)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _prepare(pr: str, checkout: str | None = None) -> tuple[str, str, str, str]:
    """(canonical url, head, diff path, diff) after writing the diff and its pending marker."""
    url, head, diff = _live(pr, checkout)
    _, diff_path, pending_path = _paths(url, head)
    os.makedirs(record_dir(), exist_ok=True)
    _publish(diff_path, diff)
    _publish(pending_path, json.dumps({"url": url, "head": head, "diff_sha256": _sha256(diff)}))
    return url, head, diff_path, diff


def prepare(pr: str, checkout: str | None = None) -> str:
    _, head, diff_path, _ = _prepare(pr, checkout)
    return f"head {head}\ndiff {diff_path}\n"


def _envelope(path: str) -> dict:
    raw = Path(path).read_text()
    fenced = _FENCE.match(raw)
    text = fenced["body"] if fenced else raw
    result = subprocess.run([sys.executable, str(_VALIDATOR)], input=text, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RecordError("envelope rejected by validate_findings.py:\n" + (result.stdout + result.stderr).strip())
    return json.loads(text)


def _row(head: str, envelope: dict) -> str:
    findings = envelope.get("findings", [])
    counts = " ".join(f"{c}:{sum(1 for f in findings if f.get('class') == c)}" for c in _CLASSES)
    where = "listed under Open items" if findings else "none"
    return (f"| P | perf-leak-review on `{head[:7]}`: {len(findings)} candidate(s) ({counts}); "
            f"candidates {where}, read-only reviewer, not verified by execution | PASS(mock) |")


def commit(pr: str, envelope_path: str, reviewed_head: str | None = None, checkout: str | None = None) -> str:
    url, head, diff = _live(pr, checkout)
    if reviewed_head is not None and head != reviewed_head:
        raise RecordError(f"{url} moved from {reviewed_head[:7]} to {head[:7]} during the review; run again")
    record, diff_path, pending_path = _paths(url, head)
    if not os.path.isfile(pending_path) or not os.path.isfile(diff_path):
        raise RecordError(f"no `prepare` for {url} at head {head[:7]}; the head may have moved, run prepare again")
    pending = json.loads(Path(pending_path).read_text())
    # bytes, not read_text: universal newlines would turn a `\r\n` the diff carries into `\n`
    prepared = Path(diff_path).read_bytes().decode()
    # The digest pins the file the reviewer read; the line comparison tolerates GitHub re-rendering it
    if pending.get("diff_sha256") != _sha256(prepared) or not _same_diff(prepared, diff):
        raise RecordError(f"the diff of {url} changed since prepare; run prepare again")
    envelope = _envelope(envelope_path)
    _publish(record, json.dumps({
        "url": url, "head": head, "diff_sha256": pending["diff_sha256"],
        "recorded_at": int(time.time()), "envelope": envelope,
    }, indent=2))
    return f"record {record}\n{_row(head, envelope)}\n"


class _ChangedFile(NamedTuple):
    path: str
    first_line: int
    last_line: int


def _code_files(diff: str) -> list[_ChangedFile]:
    """Changed files the reviewer must read in full: not deleted, not binary, not docs, data or tests."""
    lines = diff.splitlines()
    starts = [n for n, line in enumerate(lines) if line.startswith("diff --git ")]
    files: list[_ChangedFile] = []
    for first, end in zip(starts, [*starts[1:], len(lines)]):
        path = _section_path(lines[first:end])
        if path and not path.lower().endswith(_NON_CODE) and not _is_test(path):
            files.append(_ChangedFile(path, first + 1, end))
    return files


def _is_test(path: str) -> bool:
    *dirs, name = path.split("/")
    return any(d.lower() in _TEST_DIRS for d in dirs) or bool(_TEST_NAME.match(name))


def _section_path(section: list[str]) -> str | None:
    """The readable file one file's diff leaves behind, or None when it is deleted or binary."""
    path = _header_path(section[0])
    for line in section[1:]:
        if line.startswith("@@"):  # extended headers end at the first hunk
            break
        if line.startswith(("deleted file mode", "Binary files ", "GIT binary patch")):
            return None
        if line.startswith(("rename to ", "copy to ")):
            path = _git_path(line.split(" to ", 1)[1])
    return path


def _git_path(token: str) -> str:
    """A path as git prints it, decoding the C-quoted form ("tab\\there", octal UTF-8 bytes)."""
    if len(token) < 2 or not (token.startswith('"') and token.endswith('"')):
        return token
    # unicode_escape reads raw bytes as latin-1, so octal escapes and raw UTF-8 both come back as bytes
    return token[1:-1].encode("utf-8").decode("unicode_escape").encode("latin-1").decode("utf-8")


def _header_path(header: str) -> str:
    """The b-side path of a `diff --git` header."""
    rest = header[len("diff --git "):]
    start = rest.rfind(' "b/')
    if rest.endswith('"') and start >= 0:
        return _git_path(rest[start + 1:])[2:]
    return _unquoted_header_path(rest)


def _unquoted_header_path(rest: str) -> str:
    """`a/<p> b/<p>`: split at the middle when both sides match, since <p> itself may contain " b/"."""
    middle = len(rest) // 2
    if len(rest) % 2 and rest[middle] == " " and rest[2:middle] == rest[middle + 3:]:
        return rest[middle + 3:]
    return rest.rsplit(" b/", 1)[-1]  # sides differ (a rename): `rename to` overrides this guess


def _require_clean_head(repo: str, head: str) -> None:
    """The reviewer reads the working tree, so it must be the PR head and nothing else."""
    if _git(repo, ["rev-parse", "HEAD"]).strip() != head:
        raise RecordError(f"{repo} is not checked out at the PR head {head[:7]}")
    if _git(repo, ["status", "--porcelain", "--untracked-files=no"]).strip():
        raise RecordError(f"{repo} has uncommitted changes; the reviewer would read them instead of the PR head")


def _prompt(diff_path: str, diff: str, repo: str, files: list[_ChangedFile]) -> str:
    required = "\n".join(f"{n}. {os.path.join(repo, f.path)} (diff lines {f.first_line}-{f.last_line})"
                         for n, f in enumerate(files, 1)) or "(none: the diff changes no code file)"
    return (f"Read the brief at {_BRIEF} and follow it exactly: read-only, read and search tools only.\n\n"
            f"--diff {diff_path}\n--repo {repo}\n\n"
            f"The diff has {len(diff.splitlines())} lines. Page it with offsets to its last line.\n\n"
            f"REQUIRED reading (read_file each, full file):\n{required}\n\n"
            "Return only the JSON envelope the brief specifies, with no prose or fence around it.\n")


def _run_reviewer(profile: str, prompt_path: str, timeout: int) -> tuple[str, str]:
    """(stdout, stderr) of the one-shot reviewer; `-Q` prints `session_id: <id>` on stderr."""
    argv = ["hermes", "-p", profile, "chat", "-Q", "--oneshot", "--query-file", prompt_path]
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise RecordError(f"the reviewer did not finish within {timeout}s") from exc
    if result.returncode != 0:
        raise RecordError(f"the reviewer exited {result.returncode}: {result.stderr.strip()[-500:]}")
    return result.stdout, result.stderr


def _extract_envelope(out: str) -> dict[str, Any]:
    """The one JSON object with a `findings` key in the reviewer's stdout (bare or fenced)."""
    decoder = json.JSONDecoder()
    found = []
    start = out.find("{")
    while start >= 0:
        try:
            value, end = decoder.raw_decode(out, start)
        except ValueError:
            start = out.find("{", start + 1)
            continue
        if isinstance(value, dict) and "findings" in value:
            found.append(value)
        start = out.find("{", end)  # past this object, so a second envelope on the same line is seen too
    if len(found) != 1:
        raise RecordError(f"expected exactly one envelope in the reviewer output, found {len(found)}")
    return found[0]


def _state_db(profile: str) -> Path:
    home = os.environ.get("HERMES_HOME")
    root = Path(home) if home else Path.home() / ".hermes"
    if root.parent.name == "profiles":  # a profile's own HERMES_HOME
        root = root.parent.parent
    return root / "state.db" if profile == "default" else root / "profiles" / profile / "state.db"


_MAX_LINEAGE = 50  # compression segments walked back from the printed session


def _read_paths(db: Path, session_id: str) -> set[str]:
    """Real paths the reviewer read successfully, across the session and the segments it was compressed from."""
    uri = f"file:{db}?mode=ro"
    with contextlib.closing(sqlite3.connect(uri, uri=True)) as con:
        sessions = _lineage(con, session_id)
        marks = ",".join("?" * len(sessions))
        calls = con.execute(f"select tool_calls from messages where session_id in ({marks}) and tool_calls is not null",
                            sessions).fetchall()
        succeeded = {call_id for call_id, content in con.execute(
            f"select tool_call_id, content from messages where session_id in ({marks}) and role = 'tool'", sessions)
            if call_id and not _is_error_result(content)}
    return {os.path.realpath(os.path.expanduser(path)) for (raw,) in calls
            for call_id, path in _read_file_calls(raw) if path and call_id in succeeded}


def _lineage(con: sqlite3.Connection, session_id: str) -> list[str]:
    """The session and its parents: Hermes continues a compressed session under a new id."""
    chain = [session_id]
    while len(chain) < _MAX_LINEAGE:
        row = con.execute("select parent_session_id from sessions where id = ?", (chain[-1],)).fetchone()
        if not row or not row[0] or row[0] in chain:
            break
        chain.append(row[0])
    return chain


def _is_error_result(content: str | None) -> bool:
    """A tool result Hermes stored as a failure: a JSON object with `error`, or `success: false`."""
    try:
        result = json.loads(content or "")
    except ValueError:
        return False
    return isinstance(result, dict) and (bool(result.get("error")) or result.get("success") is False)


def _read_file_calls(raw: str) -> list[tuple[str, str]]:
    """(call id, path) of each read_file call in one tool_calls cell; [] when the cell is not that shape."""
    try:
        calls = [(call.get("id") or call.get("call_id") or "", call.get("function") or {}) for call in json.loads(raw)]
    except (ValueError, TypeError, AttributeError):
        return []
    return [(call_id, _call_path(fn)) for call_id, fn in calls if fn.get("name") == "read_file"]


def _call_path(function: dict[str, Any]) -> str:
    """`path` of one call; arguments are a JSON string as Hermes stores them, or already an object."""
    args = function.get("arguments") or {}
    try:
        parsed = json.loads(args) if isinstance(args, str) else args
        return str(parsed.get("path") or "")
    except (ValueError, AttributeError):
        return ""


def _require_coverage(session_log: str, profile: str, required: list[str], out_path: str) -> None:
    """An empty envelope counts only when the reviewer opened the diff and every changed code file."""
    session = _SESSION_ID.findall(session_log)
    db = _state_db(profile)
    if not session or not db.is_file():
        raise RecordError(f"empty envelope, and its reads cannot be checked (session id or {db} missing); "
                          f"reviewer output: {out_path}")
    try:
        read = _read_paths(db, session[-1])
    except sqlite3.Error as exc:
        raise RecordError(f"empty envelope, and {db} could not be read: {exc}") from exc
    missing = [p for p in required if os.path.realpath(p) not in read]
    if missing:
        raise RecordError("empty envelope from a reviewer that never opened: " + ", ".join(missing)
                          + f"; run again, or review by hand and use `commit`. Reviewer output: {out_path}")


def run(pr: str, repo: str, profile: str, timeout: int) -> str:
    repo = os.path.realpath(repo)
    url, head, diff_path, diff = _prepare(pr, repo)
    _require_clean_head(repo, head)
    files = _code_files(diff)
    stem = diff_path[: -len(".diff")]
    prompt_path, out_path, envelope_path = (f"{stem}.prompt.txt", f"{stem}.reviewer.out", f"{stem}.envelope.json")
    _publish(prompt_path, _prompt(diff_path, diff, repo, files))
    out, err = _run_reviewer(profile, prompt_path, timeout)
    _publish(out_path, out + "\n--- stderr ---\n" + err)
    envelope = _extract_envelope(out)
    if not envelope.get("findings"):
        _require_coverage(out + "\n" + err, profile, [diff_path, *(os.path.join(repo, f.path) for f in files)],
                          out_path)
    _publish(envelope_path, json.dumps(envelope))
    return commit(url, envelope_path, reviewed_head=head, checkout=repo)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="step", required=True)
    p_prepare = sub.add_parser("prepare")
    p_prepare.add_argument("--pr", required=True)
    p_prepare.add_argument("--in", dest="checkout", help="checkout at the PR head; used only when GitHub refuses the diff as too_large")
    p_commit = sub.add_parser("commit")
    p_commit.add_argument("--pr", required=True)
    p_commit.add_argument("--envelope", required=True)
    p_commit.add_argument("--in", dest="checkout", help="same checkout as prepare --in")
    p_run = sub.add_parser("run")
    p_run.add_argument("--pr", required=True)
    p_run.add_argument("--repo", required=True,
                       help="clean checkout at the PR head; the reviewer reads it, and it serves as --in")
    p_run.add_argument("--profile", default="default", help="Hermes profile the one-shot reviewer runs in")
    p_run.add_argument("--timeout", type=int, default=1800, help="seconds to wait for the reviewer")
    args = parser.parse_args(argv)
    if parse_pr_url(args.pr) is None:
        print(f"record_review: --pr must be a PR URL (https://<host>/<owner>/<repo>/pull/<N>): {args.pr}", file=sys.stderr)
        return 1
    try:
        if args.step == "prepare":
            out = prepare(args.pr, args.checkout)
        elif args.step == "commit":
            out = commit(args.pr, args.envelope, checkout=args.checkout)
        else:
            out = run(args.pr, args.repo, args.profile, args.timeout)
    except (RecordError, OSError, ValueError) as exc:
        print(f"record_review: {exc}", file=sys.stderr)
        return 1
    sys.stdout.write(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
