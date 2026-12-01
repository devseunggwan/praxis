#!/usr/bin/env python3
"""Byte-identity replay for a merge-gate change that must not move anything while its env is unset.

Usage::

    scripts/merge-gate-byte-identity.py <branch-root> <base-root> [--control]
                                        [--corpus GLOB ...]

``<base-root>`` is an extracted copy of the base ref, for example
``D=$(mktemp -d) && git archive origin/main hooks scripts | tar -x -C "$D"``.
For each recorded ``gh pr merge`` call in the corpus (default: the corpus of
the branch's ``scripts/replay-merge-gate-corpus.py``, which reads
``$CLAUDE_CONFIG_DIR`` and ``$PRAXIS_HOME``), cut the transcript before the call
and compare both sides:

* briefing check: ``_merge_escalation_reason`` as exact strings (None == None);
* approval check: the check module run as a subprocess with the same payload,
  stdout compared byte for byte.

An allow/deny replay cannot show that a new opt-in path leaves every message
unchanged; this can. ``--control`` sets ``PRAXIS_MERGE_APPROVAL_PROVIDER`` to a
missing path on both sides, the positive control: a branch that reads the
variable must now differ from a base that does not. Edit ``CLEAR_ENV`` /
``CONTROL_ENV`` for another variable.

Prints one JSON stats line, then one line per differing call (the corpus is
private: keep the output local). A call whose approval check exits nonzero
(a crash: the check exits 0 on every verdict) counts as an error, with its
stderr tail, never as identical. Exits 1 when any call errored, 2 on bad
input. Run it with a Python that has the repo's runtime deps.
"""
from __future__ import annotations

import argparse
import glob
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import ModuleType

CLEAR_ENV = ("PRAXIS_MERGE_APPROVAL_PROVIDER", "PRAXIS_MOMENTUM_MERGE_ADVISORY", "PRAXIS_MOMENTUM_BYPASS")
CONTROL_ENV = {"PRAXIS_MERGE_APPROVAL_PROVIDER": "/nonexistent/provider"}
APPROVAL_REL = "hooks/preflight-gate/merge-gate/approval.py"
# Where the approval check lived before it moved into merge-gate, so an older
# base still replays.
APPROVAL_LEGACY_REL = "hooks/preflight-gate/pre-merge-approval-gate/impl.py"


def approval_path(root: Path) -> Path | None:
    for rel in (APPROVAL_REL, APPROVAL_LEGACY_REL):
        if (root / rel).is_file():
            return root / rel
    return None


def load_replay(branch: Path) -> ModuleType:
    path = branch / "scripts" / "replay-merge-gate-corpus.py"
    spec = importlib.util.spec_from_file_location("_byte_identity_replay", path)
    if spec is None or spec.loader is None:
        raise ImportError(str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def approval_out(python: str, impl: Path, transcript: str, cmd: str, env: dict[str, str]) -> str:
    """The approval check's stdout; raises when the check did not run to completion.

    The check exits 0 on every verdict (allow prints nothing, ask prints JSON),
    so a nonzero exit is a crash, not a result to compare.
    """
    payload = {"tool_name": "Bash", "tool_input": {"command": cmd}, "transcript_path": transcript,
               "session_id": "replay", "tool_use_id": "replay-call"}
    proc = subprocess.run([python, str(impl)], input=json.dumps(payload), capture_output=True,
                          text=True, env=env, timeout=60)
    if proc.returncode != 0:
        raise RuntimeError(f"approval check {impl} exited {proc.returncode}: {proc.stderr.strip()[-200:]}")
    return proc.stdout


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("branch_root", type=Path, help="checkout of the branch")
    ap.add_argument("base_root", type=Path, help="extracted hooks (and scripts) of the base ref")
    ap.add_argument("--control", action="store_true",
                    help="positive control: set CONTROL_ENV on both sides")
    ap.add_argument("--corpus", action="append", default=None,
                    help="transcript glob (repeatable; default: the replay script's corpus)")
    ap.add_argument("--python", default=sys.executable, help="interpreter for the approval check")
    a = ap.parse_args(argv)

    branch, base = a.branch_root.resolve(), a.base_root.resolve()
    if not (branch / "scripts" / "replay-merge-gate-corpus.py").is_file():
        print(f"error: no scripts/replay-merge-gate-corpus.py under {branch}", file=sys.stderr)
        return 2
    pm_branch, pm_base = approval_path(branch), approval_path(base)
    if pm_branch is None or pm_base is None:
        print("error: merge approval check not found under both roots", file=sys.stderr)
        return 2
    replay = load_replay(branch)
    globs = a.corpus or replay.default_corpus()
    files = sorted({f for g in globs for f in glob.glob(os.path.expanduser(g))})

    for var in CLEAR_ENV:
        os.environ.pop(var, None)
    if a.control:
        os.environ.update(CONTROL_ENV)
    stats = dict(transcripts=0, calls=0, momentum_same=0, momentum_diff=0,
                 premerge_same=0, premerge_diff=0, errors=0)
    diffs: list[tuple] = []
    with tempfile.TemporaryDirectory() as scratch:
        # Neither side may write state, counters or fire records outside the scratch dir.
        os.environ["PRAXIS_HOME"] = os.path.join(scratch, "praxis")
        env = dict(os.environ)
        try:
            mom_base = replay.load_gate(str(base), "mom_base")
            mom_branch = replay.load_gate(str(branch), "mom_branch")
        except Exception as exc:  # noqa: BLE001 - report, do not trace
            print(f"error: cannot load the briefing check: {exc!r}", file=sys.stderr)
            return 2
        for f in files:
            lines = replay.read_lines(f)
            hit = False
            for i, line in enumerate(lines):
                for k, cmd in replay.merge_commands(line):
                    hit = True
                    stats["calls"] += 1
                    try:
                        cut = replay.cut_before(lines, i, k)
                        a_reason = replay.reason(mom_base, cut, cmd, scratch)
                        b_reason = replay.reason(mom_branch, cut, cmd, scratch)
                        path = os.path.join(scratch, "approval.jsonl")
                        with open(path, "w", encoding="utf-8") as fh:
                            fh.write("\n".join(cut) + "\n")
                        pa = approval_out(a.python, pm_base, path, cmd, env)
                        pb = approval_out(a.python, pm_branch, path, cmd, env)
                    except Exception as exc:  # noqa: BLE001 - tally, never stop
                        stats["errors"] += 1
                        diffs.append(("error", os.path.basename(f), i, repr(exc)[:300]))
                        continue
                    for name, same in (("momentum", a_reason == b_reason), ("premerge", pa == pb)):
                        stats[f"{name}_{'same' if same else 'diff'}"] += 1
                        if not same:
                            diffs.append((name, os.path.basename(f), i, cmd[:80]))
            stats["transcripts"] += hit
    print(json.dumps(stats))
    for d in diffs:
        print(*d)
    return 1 if stats["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
