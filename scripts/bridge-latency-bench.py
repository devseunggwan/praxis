#!/usr/bin/env python3
"""Time the praxis Hermes bridge on an isolated copy of a Hermes ``state.db``.

Usage::

    scripts/bridge-latency-bench.py [--db PATH] [--praxis-root DIR] [--reps N]
                                    [--python EXE] [--work DIR] [--only NAME ...]

``--db`` defaults to ``$HERMES_HOME/state.db``; with neither set the script
exits 2 instead of guessing a home path. The database is copied once with the
SQLite backup API (a consistent copy of a live WAL database) into ``--work``
(default: a new temp dir), and the bridge runs with ``HERMES_HOME`` and
``PRAXIS_HOME`` pointed there, so no real session's self-check records,
counters or transcripts are touched. ``--praxis-root`` defaults to the checkout
this script lives in.

Prints:

1. whole-bridge wall time per payload for an empty, the median and the largest
   session (a subprocess per call, as Hermes runs it), and
2. in-process ``_hermes.sync_transcript`` / ``session_cwd`` time for the median
   and the largest session (the per-call costs that grow with session length).

Numbers are noisy under machine load: report median and max, not one run.
Exits 1 when a bridge run exits nonzero or prints nothing (no sample is
recorded for it), 2 on bad input. Stdlib only.
"""
from __future__ import annotations

import argparse
import functools
import importlib.util
import json
import os
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import ModuleType
from typing import Callable

REPO = Path(__file__).resolve().parents[1]
PAYLOADS: dict[str, tuple[str, dict]] = {
    "terminal ls": ("terminal", {"command": "ls -la"}),
    "terminal git commit": ("terminal", {"command": "git commit -m 'fix: x'"}),
    "terminal gh pr merge": ("terminal", {"command": "gh pr merge 1 --repo o/r --squash"}),
    "write_file": ("write_file", {"path": "x.md", "content": "hello"}),
    "clarify": ("clarify", {"questions": [{"question": "Pick?", "choices": ["a", "b"]}]}),
    "mcp": ("mcp__srv__tool", {"sql": "select 1"}),
}
EMPTY_SESSION = "bench-throwaway-0000"


class BridgeError(Exception):
    """The bridge exited nonzero or printed nothing."""


def default_db() -> Path | None:
    home = os.environ.get("HERMES_HOME")
    return Path(home).expanduser() / "state.db" if home else None


def prepare(src: Path, work: Path) -> Path:
    """Copy ``src`` into ``work/hermes/state.db`` (once) and create ``work/praxis``."""
    (work / "hermes").mkdir(parents=True, exist_ok=True)
    (work / "praxis").mkdir(parents=True, exist_ok=True)
    dst = work / "hermes" / "state.db"
    if not dst.exists():
        conn = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
        out = sqlite3.connect(dst)
        try:
            conn.backup(out)
        finally:
            out.close()
            conn.close()
    return dst


def pick_sessions(db: Path) -> dict[str, tuple[str, int]]:
    """Empty, median and largest session by active row count."""
    conn = sqlite3.connect(db)
    try:
        rows = conn.execute("SELECT session_id, count(*) FROM messages WHERE active = 1 "
                            "GROUP BY session_id ORDER BY 2").fetchall()
    finally:
        conn.close()
    if not rows:
        raise ValueError(f"no active messages in {db}")
    return {"empty": (EMPTY_SESSION, 0), "median": tuple(rows[len(rows) // 2]),
            "largest": tuple(rows[-1])}


def bridge_once(python: str, bridge: Path, work: Path, sid: str, tool: str,
                args: dict) -> tuple[float, str]:
    payload = {"hook_event_name": "pre_tool_call", "tool_name": tool, "tool_input": args,
               "session_id": sid, "cwd": str(work), "extra": {"tool_call_id": "bench"}}
    env = dict(os.environ, HERMES_HOME=str(work / "hermes"), PRAXIS_HOME=str(work / "praxis"))
    start = time.perf_counter()
    proc = subprocess.run([python, str(bridge)], input=json.dumps(payload), capture_output=True,
                          text=True, env=env, cwd=str(work), timeout=60)
    elapsed = time.perf_counter() - start
    # A working bridge always prints one JSON line (`{}` is a no-op allow).
    # Hermes turns a crash into a block, so a failed run is no `allow` sample.
    if proc.returncode != 0 or not proc.stdout.strip():
        raise BridgeError(f"bridge failed (rc={proc.returncode}): {proc.stderr.strip()[-300:]!r}")
    try:
        action = (json.loads(proc.stdout) or {}).get("action", "allow")
    except json.JSONDecodeError:
        action = "unparsed"
    return elapsed, str(action)


def load_hermes(root: Path) -> ModuleType:
    lib = root / "hooks" / "_lib"
    sys.path.insert(0, str(lib))
    spec = importlib.util.spec_from_file_location("_bench_hermes", lib / "_hermes.py")
    if spec is None or spec.loader is None:
        raise ImportError(str(lib / "_hermes.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def timed(fn: Callable[[], object], runs: int) -> list[float]:
    out = []
    for _ in range(runs):
        start = time.perf_counter()
        fn()
        out.append(time.perf_counter() - start)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", type=Path, default=None,
                    help="Hermes state.db to copy (default: $HERMES_HOME/state.db)")
    ap.add_argument("--praxis-root", type=Path, default=REPO,
                    help="praxis checkout whose plugins/hermes/bridge.py runs (default: this checkout)")
    ap.add_argument("--reps", type=int, default=5, help="bridge runs per payload (default 5)")
    ap.add_argument("--python", default=sys.executable, help="interpreter that runs the bridge")
    ap.add_argument("--work", type=Path, default=None, help="scratch dir (default: a new temp dir)")
    ap.add_argument("--only", action="append", choices=sorted(PAYLOADS), default=None,
                    help="time only this payload (repeatable)")
    a = ap.parse_args(argv)

    db = a.db or default_db()
    if db is None:
        print("error: pass --db or set HERMES_HOME", file=sys.stderr)
        return 2
    bridge = a.praxis_root.resolve() / "plugins" / "hermes" / "bridge.py"
    if not db.is_file():
        print(f"error: no database at {db}", file=sys.stderr)
        return 2
    if not bridge.is_file():
        print(f"error: no bridge at {bridge}", file=sys.stderr)
        return 2
    if a.reps < 1:
        print("error: --reps must be at least 1", file=sys.stderr)
        return 2
    work = (a.work or Path(tempfile.mkdtemp(prefix="praxis-bridge-bench-"))).resolve()
    try:
        picks = pick_sessions(prepare(db, work))
    except (sqlite3.Error, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    names = a.only or list(PAYLOADS)
    print(f"bridge={bridge} python={a.python} reps={a.reps} work={work}")
    for label, (sid, n) in picks.items():
        print(f"\n## session={label} active_rows={n}")
        for name in names:
            tool, args = PAYLOADS[name]
            try:
                res = [bridge_once(a.python, bridge, work, sid, tool, args) for _ in range(a.reps)]
            except BridgeError as exc:
                print(f"error: {name}: {exc}", file=sys.stderr)
                return 1
            ts = [r[0] for r in res]
            print(f"{name:22s} median={statistics.median(ts):.3f}s max={max(ts):.3f}s "
                  f"actions={sorted({r[1] for r in res})}")

    os.environ["HERMES_HOME"] = str(work / "hermes")
    os.environ["PRAXIS_HOME"] = str(work / "praxis")
    hermes = load_hermes(a.praxis_root.resolve())
    out = work / "praxis" / "cache" / "hermes-transcripts"
    db_copy = work / "hermes" / "state.db"
    print("\n## in-process components (7 runs)")
    for label in ("median", "largest"):
        sid, n = picks[label]
        parts: tuple[tuple[str, Callable[[], object]], ...] = (
            ("sync_transcript", functools.partial(hermes.sync_transcript, sid, out, db_copy)),
            ("session_cwd", functools.partial(hermes.session_cwd, sid, db_copy)),
        )
        for fname, fn in parts:
            ts = timed(fn, 7)
            print(f"{label} rows={n} {fname}: median={statistics.median(ts) * 1000:.1f}ms "
                  f"max={max(ts) * 1000:.1f}ms")
    return 0


if __name__ == "__main__":
    sys.exit(main())
