#!/usr/bin/env python3
"""Replay state.db sessions row by row through two copies of ``_hermes.sync_transcript``.

Usage::

    scripts/transcript-sync-replay.py <main hooks/_lib> <branch hooks/_lib> <state.db copy>
                                      [--last N] [--work DIR]

Get the main side with ``git archive origin/main hooks/_lib | tar -x -C <dir>``
and pass ``<dir>/hooks/_lib``. For every session in the database (opened
read-only): start from an empty copy of the ``messages`` table, insert the
session's rows one at a time in id order (all active), sync both sides after
each insert and compare the two transcripts byte for byte, then deactivate the
rows that are inactive in the source and sync once more.

Prints ``{sessions, syncs, equal, diff, appends, rebuilds, deact_sessions,
deact_equal}`` and, for the median and the largest session, per-sync time and
bytes written over the last ``--last`` syncs (default: ``$LAST`` or 30), counted
the same way on both sides: the appended tail when a sync kept the file's
inode, else the whole rebuilt file, plus the ``.state`` sidecar if present.
A session whose rows are all inactive is replayed too; its final sync must
match on both sides (both ``None`` or the same bytes).
A real database means thousands of syncs: run it in the background.
Exits 1 when any sync differs, 2 on bad input. Stdlib only.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import sqlite3
import statistics
import sys
import tempfile
import time
from pathlib import Path
from types import ModuleType


def load(name: str, lib: Path) -> ModuleType:
    """Import ``lib/_hermes.py`` as ``name`` with its own sibling modules.

    The siblings it imports (``_state_lock`` ...) are dropped from
    ``sys.modules`` afterwards, so the other side imports its own copies.
    """
    before = set(sys.modules)
    sys.path.insert(0, str(lib))
    try:
        spec = importlib.util.spec_from_file_location(name, lib / "_hermes.py")
        if spec is None or spec.loader is None:
            raise ImportError(str(lib / "_hermes.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(lib))
        root = str(lib.resolve()) + os.sep
        for added in set(sys.modules) - before:
            f = getattr(sys.modules[added], "__file__", None) or ""
            if f and os.path.abspath(f).startswith(root):
                del sys.modules[added]
    return mod


def _written(path: Path, ino0: int | None, size0: int) -> int:
    """Bytes one sync wrote: the appended tail when the file kept its inode,
    else the whole rebuilt file, plus the state sidecar when there is one."""
    appended = ino0 is not None and path.stat().st_ino == ino0
    state = path.with_name(path.name + ".state")
    return path.stat().st_size - (size0 if appended else 0) + (state.stat().st_size if state.exists() else 0)


def replay(main_mod: ModuleType, branch_mod: ModuleType, src_db: Path, work: Path,
           last: int) -> tuple[dict, dict]:
    src = sqlite3.connect(f"file:{src_db}?mode=ro", uri=True)
    cols = [r[1] for r in src.execute("PRAGMA table_info(messages)")]
    schema_row = src.execute("SELECT sql FROM sqlite_master WHERE name='messages'").fetchone()
    if not cols or schema_row is None:
        src.close()
        raise ValueError(f"no messages table in {src_db}")
    schema = schema_row[0]
    # Every session, including one whose rows are all inactive: its final sync
    # is the empty-transcript case, compared like any other.
    sessions = src.execute("SELECT session_id, sum(active) FROM messages GROUP BY session_id "
                           "ORDER BY 2").fetchall()
    totals = {"sessions": 0, "syncs": 0, "equal": 0, "diff": 0, "appends": 0, "rebuilds": 0,
              "deact_sessions": 0, "deact_equal": 0}
    pick = {sessions[len(sessions) // 2][0]: "median", sessions[-1][0]: "largest"} if sessions else {}
    bench: dict = {}
    id_col, active_col = cols.index("id"), cols.index("active")
    placeholders = ", ".join("?" * len(cols))
    for sid, active in sessions:
        n = totals["sessions"]
        rows = src.execute(f"SELECT {', '.join(cols)} FROM messages WHERE session_id = ? ORDER BY id",
                           (sid,)).fetchall()
        db = work / f"s{n}.db"
        conn = sqlite3.connect(db)
        conn.execute(schema)
        out_b, out_m = work / f"b{n}", work / f"m{n}"
        label = pick.get(sid)
        times: dict[str, list[float]] = {"main": [], "branch": []}
        written: dict[str, list[int]] = {"main": [], "branch": []}
        for i, row in enumerate(rows):
            row = tuple(1 if c == "active" else v for c, v in zip(cols, row))
            conn.execute(f"INSERT INTO messages ({', '.join(cols)}) VALUES ({placeholders})", row)
            conn.commit()
            prev = next(iter(out_b.glob("*.jsonl")), None) if out_b.exists() else None
            ino0, size0 = (prev.stat().st_ino, prev.stat().st_size) if prev else (None, 0)
            prev_m = next(iter(out_m.glob("*.jsonl")), None) if out_m.exists() else None
            ino0_m, size0_m = (prev_m.stat().st_ino, prev_m.stat().st_size) if prev_m else (None, 0)
            t = time.perf_counter()
            pb = branch_mod.sync_transcript(sid, out_b, db)
            tb = time.perf_counter() - t
            t = time.perf_counter()
            pm = main_mod.sync_transcript(sid, out_m, db)
            tm = time.perf_counter() - t
            totals["syncs"] += 1
            same = pb is not None and pm is not None and pb.read_bytes() == pm.read_bytes()
            totals["equal" if same else "diff"] += 1
            if not same and totals["diff"] <= 5:
                print(f"DIFF session#{n} rows={i + 1}")
            if pb is None or pm is None:
                continue
            appended = ino0 is not None and pb.stat().st_ino == ino0
            totals["appends" if appended else "rebuilds"] += 1
            if label and i >= len(rows) - last:
                times["branch"].append(tb)
                times["main"].append(tm)
                written["branch"].append(_written(pb, ino0, size0))
                written["main"].append(_written(pm, ino0_m, size0_m))
        gone = [r[id_col] for r in rows if not r[active_col]]
        if gone:
            conn.execute(f"UPDATE messages SET active = 0 WHERE id IN ({', '.join('?' * len(gone))})", gone)
            conn.commit()
            pb, pm = branch_mod.sync_transcript(sid, out_b, db), main_mod.sync_transcript(sid, out_m, db)
            totals["deact_sessions"] += 1
            totals["deact_equal"] += (pb is None and pm is None) or bool(
                pb and pm and pb.read_bytes() == pm.read_bytes())
        conn.close()
        if label:
            bench[label] = (active, times, written)
        totals["sessions"] += 1
    src.close()
    return totals, bench


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("main_lib", type=Path, help="hooks/_lib of the base ref")
    ap.add_argument("branch_lib", type=Path, help="hooks/_lib of the branch")
    ap.add_argument("db", type=Path, help="a copy of a Hermes state.db (opened read-only)")
    # A string default goes through `type=int`, so a bad $LAST is an argparse error, not a traceback.
    ap.add_argument("--last", type=int, default=os.environ.get("LAST", "30"),
                    help="syncs measured at the end of the bench sessions (default: $LAST or 30)")
    ap.add_argument("--work", type=Path, default=None, help="scratch dir (default: a new temp dir)")
    a = ap.parse_args(argv)
    for lib in (a.main_lib, a.branch_lib):
        if not (lib / "_hermes.py").is_file():
            print(f"error: no _hermes.py in {lib}", file=sys.stderr)
            return 2
    if not a.db.is_file():
        print(f"error: no database at {a.db}", file=sys.stderr)
        return 2
    main_mod = load("_hermes_main", a.main_lib)
    branch_mod = load("_hermes_branch", a.branch_lib)
    work = a.work or Path(tempfile.mkdtemp(prefix="transcript-sync-replay-"))
    work.mkdir(parents=True, exist_ok=True)
    try:
        totals, bench = replay(main_mod, branch_mod, a.db.resolve(), work, a.last)
    except (sqlite3.Error, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(totals)
    for label, (active, times, written) in bench.items():
        for side in ("main", "branch"):
            if not times[side]:
                continue
            print(f"{label:8s} active_rows={active} {side:6s} last {a.last} syncs: "
                  f"time median={statistics.median(times[side]) * 1000:.1f}ms "
                  f"max={max(times[side]) * 1000:.1f}ms  "
                  f"bytes/sync median={int(statistics.median(written[side]))} max={max(written[side])}")
    return 1 if totals["diff"] or totals["deact_equal"] < totals["deact_sessions"] else 0


if __name__ == "__main__":
    sys.exit(main())
