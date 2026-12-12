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
import re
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
                 "timestamp REAL, active INTEGER DEFAULT 1, display_metadata TEXT, "
                 "display_kind TEXT)")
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


def _add_rows(db: Path, rows: list[tuple]) -> None:
    """Append (session, role, content, tool_call_id, tool_calls, tool_name, active) rows."""
    conn = sqlite3.connect(db)
    conn.executemany("INSERT INTO messages (session_id, role, content, tool_call_id, tool_calls, "
                     "tool_name, active) VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
    conn.commit()
    conn.close()


def _terminal_call(call_id: str, command: str) -> str:
    return json.dumps([{"id": call_id, "type": "function",
                        "function": {"name": "terminal", "arguments": json.dumps({"command": command})}}])


def _executable(path: Path, body: str) -> Path:
    """A stand-in interpreter or bridge: a shell script."""
    path.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
    path.chmod(0o755)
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


def test_skill_split_survival_accepts_an_anchor_rewritten_to_the_spine(tmp_path, capsys):
    skill = tmp_path / "skills" / "demo"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("# Demo\n\n## Recovery\n\nRecover.\n\n"
                                    "Detail, see [Recovery](#recovery).\n", encoding="utf-8")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "x")

    (skill / "references").mkdir()
    (skill / "SKILL.md").write_text("# Demo\n\n## Recovery\n\nRecover.\n", encoding="utf-8")
    (skill / "references" / "d.md").write_text("Detail, see [Recovery](../SKILL.md#recovery).\n",
                                               encoding="utf-8")
    assert survival.main(["skills/demo", "--root", str(tmp_path)]) == 0
    assert "0 missing of 4 non-blank lines" in capsys.readouterr().out

    (skill / "references" / "d.md").write_text("Detail, see [Recovery](../SKILL.md#other).\n",
                                               encoding="utf-8")
    assert survival.main(["skills/demo", "--root", str(tmp_path)]) == 1


def test_skill_split_survival_judges_each_anchor_on_a_line(tmp_path, capsys):
    """One anchor moved with its heading, the other's heading stayed in the spine."""
    skill = tmp_path / "skills" / "demo"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("# Demo\n\n## Recovery\n\n## Detail\n\n"
                                    "See [Recovery](#recovery) and [Detail](#detail).\n", encoding="utf-8")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "x")

    (skill / "references").mkdir()
    (skill / "SKILL.md").write_text("# Demo\n\n## Recovery\n", encoding="utf-8")
    (skill / "references" / "d.md").write_text(
        "## Detail\n\nSee [Recovery](../SKILL.md#recovery) and [Detail](#detail).\n", encoding="utf-8")
    assert survival.main(["skills/demo", "--root", str(tmp_path)]) == 0
    assert "0 missing of 4 non-blank lines" in capsys.readouterr().out


def test_skill_split_survival_counts_repeated_lines(tmp_path, capsys):
    """Two identical old lines need two copies; one surviving copy leaves one missing."""
    skill = tmp_path / "skills" / "demo"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("# Demo\n\n- Run it again.\n\n## Later\n\n- Run it again.\n",
                                    encoding="utf-8")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "x")

    (skill / "references").mkdir()
    (skill / "SKILL.md").write_text("# Demo\n\n- Run it again.\n", encoding="utf-8")
    (skill / "references" / "later.md").write_text("## Later\n", encoding="utf-8")
    assert survival.main(["skills/demo", "--root", str(tmp_path)]) == 1
    assert "1 missing of 4 non-blank lines" in capsys.readouterr().out

    (skill / "references" / "later.md").write_text("## Later\n\n- Run it again.\n", encoding="utf-8")
    assert survival.main(["skills/demo", "--root", str(tmp_path)]) == 0


def test_skill_split_survival_reassigns_an_overlapping_match():
    """The first old line must take the reference copy so the second keeps the spine one."""
    old = "See [guide](../g.md) and [A](#a).\nSee [guide](../../g.md) and [A](#a).\n"
    spine = "See [guide](../../g.md) and [A](#a).\n"
    reference = "See [guide](../../g.md) and [A](../SKILL.md#a).\n"
    assert survival.missing_lines(old, [spine, reference]) == ([], 2)
    missing, total = survival.missing_lines(old, [spine])
    assert (len(missing), total) == (1, 2)  # one copy cannot answer for both


def test_skill_split_survival_many_anchors_on_a_line_stay_linear():
    """25 anchors on one line would be 2**25 spellings if every mix were listed."""
    line = "[x](#a)" * 25
    moved = "".join("[x](#a)" if i % 2 else "[x](../SKILL.md#a)" for i in range(25))
    assert survival.missing_lines(line + "\n", [moved]) == ([], 1)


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


def test_transcript_sync_replay_includes_a_session_with_no_active_rows(tmp_path, capsys):
    db = _state_db(tmp_path / "state.db")
    _add_rows(db, [("s3", "user", "gone", None, None, None, 0),
                   ("s3", "assistant", "also gone", None, None, None, 0)])
    lib = _REPO / "hooks" / "_lib"
    rc = sync_replay.main([str(lib), str(lib), str(db), "--last", "2", "--work", str(tmp_path / "w")])
    out = capsys.readouterr().out
    assert rc == 0, out
    totals = json.loads(out.splitlines()[0].replace("'", '"'))
    assert totals["sessions"] == 3
    assert totals["deact_sessions"] == totals["deact_equal"] == 2


def test_transcript_sync_replay_counts_bytes_the_same_way_on_both_sides(tmp_path, capsys):
    db = _state_db(tmp_path / "state.db")
    lib = _REPO / "hooks" / "_lib"
    rc = sync_replay.main([str(lib), str(lib), str(db), "--last", "3", "--work", str(tmp_path / "w")])
    out = capsys.readouterr().out
    assert rc == 0, out
    written = {}
    for line in out.splitlines():
        m = re.match(r"(\w+)\s+active_rows=\d+ (main|branch)\s.*bytes/sync median=(\d+) max=(\d+)", line)
        if m:
            written[(m.group(1), m.group(2))] = (m.group(3), m.group(4))
    assert written, out
    for label in {key[0] for key in written}:
        assert written[(label, "main")] == written[(label, "branch")], out


def test_transcript_sync_replay_rejects_bad_input(tmp_path):
    lib = _REPO / "hooks" / "_lib"
    assert sync_replay.main([str(tmp_path), str(lib), str(tmp_path / "x.db")]) == 2
    assert sync_replay.main([str(lib), str(lib), str(tmp_path / "missing.db")]) == 2


def test_transcript_sync_replay_rejects_a_bad_last_env(tmp_path, monkeypatch, capsys):
    """A non-numeric $LAST is an argparse usage error (exit 2), not a ValueError traceback."""
    monkeypatch.setenv("LAST", "many")
    lib = _REPO / "hooks" / "_lib"
    with pytest.raises(SystemExit) as exc:
        sync_replay.main([str(lib), str(lib), str(tmp_path / "x.db")])
    assert exc.value.code == 2
    assert "--last" in capsys.readouterr().err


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


def test_bridge_latency_bench_fails_when_the_bridge_crashes(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "unused"))
    monkeypatch.setenv("PRAXIS_HOME", str(tmp_path / "unused-praxis"))
    db = _state_db(tmp_path / "state.db")
    for body in ("cat >/dev/null; echo 'ImportError: boom' >&2; exit 1", "cat >/dev/null"):
        crash = _executable(tmp_path / "crash-python", body)
        rc = bench.main(["--db", str(db), "--reps", "1", "--only", "terminal ls",
                         "--work", str(tmp_path / "work"), "--python", str(crash)])
        captured = capsys.readouterr()
        assert rc == 1, (body, captured.out)
        assert "bridge failed" in captured.err
        assert "actions=['allow']" not in captured.out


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


def test_bridge_merge_replay_rejects_bad_scenarios(tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"rows": [["user", "x"]]}), encoding="utf-8")
    assert merge_replay.main([str(bad)]) == 2
    assert merge_replay.main([str(tmp_path / "missing.json")]) == 2
    copy = tmp_path / "copy.json"
    copy.write_text(json.dumps({"copy_session": "s1", "from_db": str(_state_db(tmp_path / "s.db"))}),
                    encoding="utf-8")
    capsys.readouterr()
    assert merge_replay.main([str(copy)]) == 2  # no merge call in the session
    assert "merge call not found" in capsys.readouterr().err
    assert merge_replay.main([str(bad), "--bridge", str(tmp_path / "nope.py")]) == 2


def test_bridge_merge_replay_selects_a_merge_invocation_not_a_mention(tmp_path, capsys):
    db = _state_db(tmp_path / "s.db")
    _add_rows(db, [
        ("s1", "assistant", "", None, _terminal_call("c-echo", "echo 'gh pr merge 1 --repo o/r'"), None, 1),
        ("s1", "tool", "{}", "c-echo", None, "terminal", 1),
        ("s1", "assistant", "", None,
         _terminal_call("c-merge", "cd /tmp && GH_X=1 gh pr merge 2 --repo o/r --squash"), None, 1),
    ])
    copy = tmp_path / "copy.json"
    copy.write_text(json.dumps({"copy_session": "s1", "from_db": str(db)}), encoding="utf-8")
    bridge = _executable(tmp_path / "bridge.sh", "cat >/dev/null; echo '{}'")
    assert merge_replay.main([str(copy), "--bridge", str(bridge), "--python", "/bin/sh"]) == 0
    assert "command: cd /tmp && GH_X=1 gh pr merge 2 --repo o/r --squash" in capsys.readouterr().out
    for mention in ("echo 'gh pr merge 1'", "echo gh pr merge 1", "grep 'gh pr merge' log",
                    'git commit -m "gh pr merge 1"', "gh pr view 1 # gh pr merge 1"):
        assert merge_replay.pick_call(_terminal_call("x", mention), None) is None, mention
    # The replay picks what the merge-gate reads as a merge, nothing more or less. The gate's
    # tokenizer drops quoting around separators, so it asks on these too; the replay must follow.
    for gate_reads_as_merge in ("echo ';' gh pr merge 1", 'echo "&&" gh pr merge 1', "echo '|' gh pr merge 1",
                                "echo \\; gh pr merge 1", "echo \\&\\& gh pr merge 1"):
        assert merge_replay.pick_call(_terminal_call("x", gate_reads_as_merge), None) is not None, gate_reads_as_merge
    for real in ("gh pr merge 1", "(gh pr merge 1)", "ls; gh pr merge 1 --squash",
                 "gh -R o/r pr merge 1", "GH_X=1 gh pr merge 1"):
        assert merge_replay.pick_call(_terminal_call("x", real), None) is not None, real
    assert merge_replay.pick_call(_terminal_call("x", "echo hi"), "x") is not None


def test_bridge_merge_replay_fails_when_the_bridge_crashes(tmp_path, capsys):
    scenario = tmp_path / "scenario.json"
    scenario.write_text(json.dumps({"rows": [["user", "merge it"]],
                                    "command": "gh pr merge 1 --repo o/r --squash"}), encoding="utf-8")
    for body in ("cat >/dev/null; echo 'ImportError: boom' >&2; exit 1", "cat >/dev/null"):
        bridge = _executable(tmp_path / "bridge.sh", body)
        assert merge_replay.main([str(scenario), "--bridge", str(bridge), "--python", "/bin/sh"]) == 2, body
        captured = capsys.readouterr()
        assert "action:" not in captured.out
        assert "bridge failed" in captured.err


def test_bridge_merge_replay_reports_an_interpreter_it_cannot_launch(tmp_path, capsys):
    scenario = tmp_path / "scenario.json"
    scenario.write_text(json.dumps({"rows": [["user", "merge it"]],
                                    "command": "gh pr merge 1 --repo o/r --squash"}), encoding="utf-8")
    missing = tmp_path / "no-such-python"
    assert merge_replay.main([str(scenario), "--python", str(missing)]) == 2
    assert f"cannot run {missing}" in capsys.readouterr().err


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


def test_byte_identity_counts_a_crashed_approval_check_as_an_error(tmp_path, monkeypatch, capsys):
    for var in ("PRAXIS_HOME", *byte_identity.CLEAR_ENV):
        monkeypatch.setenv(var, "")
    crash = _executable(tmp_path / "crash-python", "cat >/dev/null; echo 'Traceback: boom' >&2; exit 1")
    corpus = str(_REPO / "tests" / "fixtures" / "momentum-merge-bulk-a*.jsonl")
    rc = byte_identity.main([str(_REPO), str(_REPO), "--corpus", corpus, "--python", str(crash)])
    out = capsys.readouterr().out
    stats = json.loads(out.splitlines()[0])
    assert stats["calls"] > 0
    assert stats["errors"] == stats["calls"], out
    assert stats["premerge_same"] == 0
    assert "boom" in out
    assert rc == 1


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


def test_verify_gate_change_logs_the_sha_each_side_measured(tmp_path, monkeypatch):
    for var in ("CLAUDE_CONFIG_DIR", "PRAXIS_HOME", "HOME"):
        monkeypatch.setenv(var, str(tmp_path / "home"))
    main = tmp_path / "main"
    main.mkdir()
    (main / "x").write_text("x\n", encoding="utf-8")
    _git(main, "init", "-q")
    _git(main, "add", ".")
    _git(main, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "x")
    session = tmp_path / "session.jsonl"
    session.write_text("{}\n", encoding="utf-8")
    out = tmp_path / "out"
    proc = _verify("--no-tests", str(_REPO), str(out), str(session), str(main))
    assert proc.returncode == 0, proc.stderr

    def short(root: Path) -> str:
        return subprocess.run(["git", "-C", str(root), "rev-parse", "--short", "HEAD"], check=True,
                              capture_output=True, text=True).stdout.strip()

    assert (out / "session-main.log").read_text(encoding="utf-8").splitlines()[0] == short(main)
    assert (out / "session-branch.log").read_text(encoding="utf-8").splitlines()[0] == short(_REPO)
