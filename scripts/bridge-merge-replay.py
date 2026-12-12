#!/usr/bin/env python3
"""Replay one merge-approval shape through a praxis Hermes bridge, isolated.

Usage::

    scripts/bridge-merge-replay.py <scenario.json> [--bridge BRIDGE] [--python EXE]

``scenario.json`` is either a synthetic session::

    {"rows": [["user", "..."], ["assistant", "..."]],
     "command": "gh pr merge N --repo o/r --squash # side-effect:ack"}

or a copy of a recorded one::

    {"copy_session": "<session id>", "from_db": "<state.db>",
     "replace": {"<user text>": "<new text>"},   # optional
     "call_id": "<tool call id>",                # optional: stop at this merge call
     "override": {"<message id>": "<content>"}}  # optional: rewrite a row

which copies that session's active rows up to the chosen ``gh pr merge`` call
(the first terminal call the merge-gate itself reads as ``gh pr merge``, using
the gate's own tokenizer and check, when ``call_id`` is absent; get ids from
``messages.tool_calls``).

The script builds a scratch ``state.db`` (``HERMES_HOME``) and ``PRAXIS_HOME``
under a temp dir, appends the pending merge call as the last assistant row (as
Hermes persists it before the hook runs), pipes a ``pre_tool_call`` payload
into the bridge, and prints the action, the gates that answered and the
``Why:`` line. ``approve`` is the human approval prompt, ``block`` a gate
refusal, ``pass`` no prompt. The source database is opened read-only.

The bridge runs with this process's environment, not the configured hook
command's ``/usr/bin/env A=B`` prefix: export the same merge-gate variables
first (``PRAXIS_MERGE_ASK_TRAILER_REGEX`` and others). Put ``# side-effect:ack``
on a synthetic command, or ``side-effect-scan`` answers first and the merge
gate's verdict never shows.

``--bridge`` defaults to ``plugins/hermes/bridge.py`` in this checkout; pass
``main``'s copy and the branch's to compare. Exits 2 on a bad scenario, or a
bridge that exits nonzero or prints no JSON. Stdlib only.
"""
from __future__ import annotations

import argparse
import functools
import importlib.util
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEFAULT_BRIDGE = REPO / "plugins" / "hermes" / "bridge.py"
COLS = "session_id, role, content, tool_call_id, tool_calls, tool_name, display_metadata, display_kind"


class ScenarioError(Exception):
    pass


def call_row(call_id: str, command: str) -> str:
    return json.dumps([{"id": call_id, "type": "function",
                        "function": {"name": "terminal", "arguments": json.dumps({"command": command})}}])


@functools.cache
def _merge_detector():
    """The merge-gate's own pieces: its tokenizer, segment walk and `gh pr merge` test.

    Loaded from this checkout so the replay picks exactly the calls the gate
    itself treats as merges (quotes, escapes, `VAR=value` prefixes, gh global
    flags included), instead of a second hand-written shell reader.
    """
    lib = REPO / "hooks" / "_lib"
    if str(lib) not in sys.path:
        sys.path.insert(0, str(lib))
    import _shell_tokenize  # type: ignore[import-not-found]
    spec = importlib.util.spec_from_file_location(
        "_replay_merge_gate_approval", REPO / "hooks" / "preflight-gate" / "merge-gate" / "approval.py")
    if spec is None or spec.loader is None:
        raise ScenarioError("cannot load hooks/preflight-gate/merge-gate/approval.py")
    approval = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(approval)
    return _shell_tokenize.safe_tokenize, _shell_tokenize.iter_command_starts, approval.is_gh_pr_merge


def invokes_merge(command: str) -> bool:
    """True when the merge-gate would read ``command`` as running ``gh pr merge``."""
    tokenize, command_starts, is_merge = _merge_detector()
    tokens = tokenize(command)
    return bool(tokens) and any(is_merge(argv) for argv in command_starts(tokens))


def _call_command(call: dict) -> str | None:
    fn = call.get("function") or {}
    if fn.get("name") != "terminal":
        return None
    try:
        command = json.loads(fn.get("arguments") or "{}").get("command")
    except (json.JSONDecodeError, AttributeError):
        return None
    return command if isinstance(command, str) else None


def pick_call(tool_calls: str, want: str | None) -> dict | None:
    """The merge call of one assistant row: the one with id ``want``, else the
    first terminal call that runs ``gh pr merge``."""
    for call in json.loads(tool_calls) or []:
        if want and call.get("id") == want:
            return call
        if not want and invokes_merge(_call_command(call) or ""):
            return call
    return None


def _create(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE TABLE messages(id INTEGER PRIMARY KEY AUTOINCREMENT, session_id, role, content, "
                 "tool_call_id, tool_calls, tool_name, active DEFAULT 1, display_metadata, display_kind)")


def build(spec: dict, home: Path) -> tuple[str, str, str]:
    """Write the scratch state.db; -> (session id, pending call id, command)."""
    conn = sqlite3.connect(home / "state.db")
    try:
        _create(conn)
        if "rows" in spec:
            if not isinstance(spec.get("command"), str):
                raise ScenarioError("a `rows` scenario needs a `command` string")
            sid, call_id, command = "probe-session", "call_merge", spec["command"]
            for role, content in spec["rows"]:
                conn.execute("INSERT INTO messages(session_id, role, content) VALUES (?,?,?)",
                             (sid, role, content))
            conn.execute("INSERT INTO messages(session_id, role, content, tool_calls) VALUES (?,?,?,?)",
                         (sid, "assistant", "", call_row(call_id, command)))
        elif "copy_session" in spec and "from_db" in spec:
            sid, call_id, command = _copy_session(spec, conn)
        else:
            raise ScenarioError("scenario needs `rows` + `command`, or `copy_session` + `from_db`")
        conn.commit()
    finally:
        conn.close()
    return sid, call_id, command


def _copy_session(spec: dict, conn: sqlite3.Connection) -> tuple[str, str, str]:
    sid = spec["copy_session"]
    want = spec.get("call_id")
    override = {int(k): v for k, v in spec.get("override", {}).items()}
    src_path = Path(spec["from_db"]).expanduser()
    if not src_path.is_file():
        raise ScenarioError(f"no database at {src_path}")
    src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True)
    try:
        rows = src.execute(f"SELECT id, {COLS} FROM messages WHERE session_id=? AND active=1 ORDER BY id",
                           (sid,)).fetchall()
    finally:
        src.close()
    for row in rows:
        rid, r = row[0], list(row[1:])
        if rid in override:
            r[2] = override[rid]
        if r[1] == "user" and r[2] is not None:
            r[2] = spec.get("replace", {}).get(r[2].strip(), r[2])
        call = pick_call(r[4], want) if r[1] == "assistant" and r[4] else None
        if call:
            r[4] = json.dumps([call])  # only the replayed call is pending
        conn.execute(f"INSERT INTO messages({COLS}) VALUES (?,?,?,?,?,?,?,?)", r)
        if call:
            command = spec.get("command") or json.loads(call["function"]["arguments"])["command"]
            return sid, str(call["id"]), str(command)
    raise ScenarioError("merge call not found among the session's active rows (inactive after compaction?)")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("scenario", type=Path, help="scenario JSON file")
    ap.add_argument("--bridge", type=Path, default=DEFAULT_BRIDGE,
                    help="bridge.py to run (default: this checkout's plugins/hermes/bridge.py)")
    ap.add_argument("--python", default=sys.executable, help="interpreter that runs the bridge")
    a = ap.parse_args(argv)

    bridge = a.bridge.expanduser().resolve()
    if not bridge.is_file():
        print(f"error: no bridge at {bridge}", file=sys.stderr)
        return 2
    try:
        spec = json.loads(a.scenario.read_text(encoding="utf-8"))
        if not isinstance(spec, dict):
            raise ScenarioError("scenario must be a JSON object")
        home = Path(tempfile.mkdtemp(prefix="bridge-merge-replay-"))
        sid, call_id, command = build(spec, home)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, ScenarioError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    env = dict(os.environ, HERMES_HOME=str(home), PRAXIS_HOME=str(home / "praxis"))
    payload = {"hook_event_name": "pre_tool_call", "tool_name": "terminal", "tool_input": {"command": command},
               "session_id": sid, "cwd": str(home), "extra": {"tool_call_id": call_id}}
    try:
        proc = subprocess.run([a.python, str(bridge)], input=json.dumps(payload), capture_output=True,
                              text=True, env=env, cwd=str(home), timeout=90)
    except OSError as exc:  # an interpreter that cannot be launched
        print(f"error: cannot run {a.python}: {exc}", file=sys.stderr)
        return 2
    # A working bridge always prints one JSON line; Hermes turns a crash into a block.
    if proc.returncode != 0 or not proc.stdout.strip():
        print(f"error: bridge failed (rc={proc.returncode}): {proc.stderr.strip()[-300:]!r}",
              file=sys.stderr)
        return 2
    try:
        out = json.loads(proc.stdout.strip())
    except json.JSONDecodeError:
        print(f"error: bridge printed no JSON (rc={proc.returncode}): {proc.stdout[:300]!r}",
              file=sys.stderr)
        return 2
    msg = str(out.get("message", ""))
    why = re.search(r"Why: (.*?)\n", msg)
    asking = sorted(set(re.findall(r"\[praxis:([a-z0-9-]+)\]", msg)))
    print(f"command: {command}")
    print(f"action:  {out.get('action', 'pass')}")
    print(f"asking:  {asking}")
    print(f"why:     {why.group(1) if why else msg[:300]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
