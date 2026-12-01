"""Tests for the bridge bench and replay scripts added for issue #1677.

Covers ``scripts/bridge-latency-bench.py``, ``scripts/bridge-merge-replay.py``,
``scripts/transcript-sync-replay.py``, ``scripts/merge-gate-byte-identity.py``,
``scripts/skill-split-survival.py`` and ``scripts/verify-gate-change.sh``.
Every input is synthetic: Hermes ``state.db`` files and git repositories built
in ``tmp_path``, and committed merge-gate fixtures as the corpus. Each script
runs ``--help``, refuses bad input with exit 2, and does one real run.
"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import subprocess
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[1]


def _load(rel: str, name: str):
    spec = importlib.util.spec_from_file_location(name, _REPO / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bench = _load("scripts/bridge-latency-bench.py", "bridge_latency_bench")
merge_replay = _load("scripts/bridge-merge-replay.py", "bridge_merge_replay")
sync_replay = _load("scripts/transcript-sync-replay.py", "transcript_sync_replay")
byte_identity = _load("scripts/merge-gate-byte-identity.py", "merge_gate_byte_identity")
survival = _load("scripts/skill-split-survival.py", "skill_split_survival")

_MODULES = [bench, merge_replay, sync_replay, byte_identity, survival]


def _state_db(path: Path) -> Path:
    """A Hermes-shaped state.db: two sessions, one inactive row."""
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, "
                 "content TEXT, tool_call_id TEXT, tool_calls TEXT, tool_name TEXT, "
                 "timestamp REAL, active INTEGER DEFAULT 1)")
    call = json.dumps([{"id": "c1", "type": "function",
                        "function": {"name": "terminal", "arguments": json.dumps({"command": "ls"})}}])
    rows = [
        (1, "s1", "user", "list the files", None, None, None, 1),
        (2, "s1", "assistant", "", None, call, None, 1),
        (3, "s1", "tool", json.dumps({"output": "a b"}), "c1", None, "terminal", 1),
        (4, "s1", "assistant", "draft", None, None, None, 0),
        (5, "s1", "assistant", "done", None, None, None, 1),
        (6, "s2", "user", "hello", None, None, None, 1),
    ]
    conn.executemany("INSERT INTO messages (id, session_id, role, content, tool_call_id, tool_calls, "
                     "tool_name, active) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
    conn.commit()
    conn.close()
    return path


@pytest.mark.parametrize("mod", _MODULES, ids=lambda m: m.__name__)
def test_help_exits_zero(mod, capsys):
    with pytest.raises(SystemExit) as exc:
        mod.main(["--help"])
    assert exc.value.code == 0
    assert "usage:" in capsys.readouterr().out


# --- skill-split-survival -----------------------------------------------------

def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def test_skill_split_survival_counts_moved_and_dropped_lines(tmp_path, capsys):
    skill = tmp_path / "skills" / "demo"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("# Demo\n\nKeep this rule.\n\nSee [guide](../../docs/g.md).\n"
                                    "Detail line one.\n", encoding="utf-8")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "x")

    (skill / "references").mkdir()
    (skill / "SKILL.md").write_text("# Demo\n\nKeep this rule.\n\nSee [detail](references/d.md).\n",
                                    encoding="utf-8")
    (skill / "references" / "d.md").write_text("See [guide](../../../docs/g.md).\nDetail line one.\n",
                                               encoding="utf-8")
    assert survival.main(["skills/demo", "--root", str(tmp_path)]) == 0
    assert "0 missing of 4 non-blank lines" in capsys.readouterr().out

    (skill / "references" / "d.md").write_text("See [guide](../../../docs/g.md).\n", encoding="utf-8")
    assert survival.main(["skills/demo", "--root", str(tmp_path)]) == 1
    assert "MISSING: Detail line one." in capsys.readouterr().out

    assert survival.main(["skills/nope", "--root", str(tmp_path)]) == 2
    assert survival.main(["skills/demo", "no-such-ref", "--root", str(tmp_path)]) == 2


# --- transcript-sync-replay ---------------------------------------------------

def test_transcript_sync_replay_same_lib_is_byte_identical(tmp_path, capsys):
    db = _state_db(tmp_path / "state.db")
    lib = _REPO / "hooks" / "_lib"
    rc = sync_replay.main([str(lib), str(lib), str(db), "--last", "2", "--work", str(tmp_path / "w")])
    out = capsys.readouterr().out
    assert rc == 0, out
    totals = json.loads(out.splitlines()[0].replace("'", '"'))
    assert totals["sessions"] == 2
    assert totals["syncs"] == 6
    assert totals["diff"] == 0
    assert totals["deact_sessions"] == totals["deact_equal"] == 1


def test_transcript_sync_replay_rejects_bad_input(tmp_path):
    lib = _REPO / "hooks" / "_lib"
    assert sync_replay.main([str(tmp_path), str(lib), str(tmp_path / "x.db")]) == 2
    assert sync_replay.main([str(lib), str(lib), str(tmp_path / "missing.db")]) == 2


# --- bridge-latency-bench -----------------------------------------------------

def test_bridge_latency_bench_runs_on_a_copy(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "unused"))
    monkeypatch.setenv("PRAXIS_HOME", str(tmp_path / "unused-praxis"))
    db = _state_db(tmp_path / "state.db")
    before = db.read_bytes()
    work = tmp_path / "work"
    rc = bench.main(["--db", str(db), "--reps", "1", "--only", "terminal ls", "--work", str(work)])
    out = capsys.readouterr().out
    assert rc == 0, out
    for label in ("empty", "median", "largest"):
        assert f"## session={label}" in out
    assert "sync_transcript: median=" in out
    assert (work / "hermes" / "state.db").is_file()
    assert db.read_bytes() == before


def test_bridge_latency_bench_needs_a_database(tmp_path, monkeypatch):
    monkeypatch.delenv("HERMES_HOME", raising=False)
    assert bench.main([]) == 2
    assert bench.main(["--db", str(tmp_path / "missing.db")]) == 2
    assert bench.main(["--db", str(_state_db(tmp_path / "s.db")), "--reps", "0"]) == 2


# --- bridge-merge-replay ------------------------------------------------------

def test_bridge_merge_replay_reports_the_bridge_verdict(tmp_path, capsys):
    scenario = tmp_path / "scenario.json"
    scenario.write_text(json.dumps({
        "rows": [["user", "merge it"]],
        "command": "gh pr merge 1 --repo o/r --squash # side-effect:ack",
    }), encoding="utf-8")
    assert merge_replay.main([str(scenario)]) == 0
    out = capsys.readouterr().out
    assert "command: gh pr merge 1 --repo o/r --squash" in out
    action = next(line for line in out.splitlines() if line.startswith("action:"))
    assert action.split()[1] in {"approve", "block", "pass"}


def test_bridge_merge_replay_rejects_bad_scenarios(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"rows": [["user", "x"]]}), encoding="utf-8")
    assert merge_replay.main([str(bad)]) == 2
    assert merge_replay.main([str(tmp_path / "missing.json")]) == 2
    copy = tmp_path / "copy.json"
    copy.write_text(json.dumps({"copy_session": "s1", "from_db": str(_state_db(tmp_path / "s.db"))}),
                    encoding="utf-8")
    assert merge_replay.main([str(copy)]) == 2  # no merge call in the session
    assert merge_replay.main([str(bad), "--bridge", str(tmp_path / "nope.py")]) == 2


# --- merge-gate-byte-identity -------------------------------------------------

def test_byte_identity_same_tree_has_no_diff(tmp_path, monkeypatch, capsys):
    for var in ("PRAXIS_HOME", *byte_identity.CLEAR_ENV):
        monkeypatch.setenv(var, "")
    corpus = str(_REPO / "tests" / "fixtures" / "momentum-merge-bulk-a*.jsonl")
    rc = byte_identity.main([str(_REPO), str(_REPO), "--corpus", corpus])
    out = capsys.readouterr().out
    assert rc == 0, out
    stats = json.loads(out.splitlines()[0])
    assert stats["calls"] > 0
    assert stats["errors"] == 0
    assert stats["momentum_diff"] == stats["premerge_diff"] == 0


def test_byte_identity_rejects_bad_roots(tmp_path):
    assert byte_identity.main([str(tmp_path), str(_REPO)]) == 2
    assert byte_identity.main([str(_REPO), str(tmp_path)]) == 2


# --- verify-gate-change.sh ----------------------------------------------------

def _verify(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(_REPO / "scripts" / "verify-gate-change.sh"), *args],
                          capture_output=True, text=True, timeout=60)


def test_verify_gate_change_help_and_bad_input(tmp_path):
    assert _verify("--help").returncode == 0
    assert "Usage:" in _verify("--help").stdout
    assert _verify().returncode == 2
    assert _verify("--bogus", "a", "b").returncode == 2
    assert _verify(str(tmp_path), str(tmp_path / "out")).returncode == 2  # not a git worktree
    assert _verify(str(_REPO), str(tmp_path / "out"), str(tmp_path / "missing.jsonl"),
                   str(_REPO)).returncode == 2
