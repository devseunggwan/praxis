"""pre-edit-protected-branch-guard as the entry point of the worktree check
folded in from worktree-edit-gate (issue #1685).

The check's own behaviour is covered by
`test_pre_edit_protected_branch_guard_worktree.sh`; this file pins what the
fold added: one host timeout for both, the check running first and settling
the call, and the guard's own logic still running after a silent check.

Run: python3 -m pytest tests/hooks/preflight-gate/test_pre_edit_protected_branch_guard_fold.py -q
"""
from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
HOOK_DIR = REPO_ROOT / "hooks" / "preflight-gate" / "pre-edit-protected-branch-guard"

spec = importlib.util.spec_from_file_location("pbguard_entry", HOOK_DIR / "impl.py")
assert spec is not None and spec.loader is not None
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)  # type: ignore[union-attr]


def _manifest_entry() -> dict:
    manifest = json.loads((REPO_ROOT / "hooks" / "manifest.json").read_text())
    (entry,) = [h for h in manifest["hooks"] if h["name"] == "pre-edit-protected-branch-guard"]
    return entry


def test_the_shared_timeout_is_the_manifest_timeout():
    assert guard.HOOK_TIMEOUT_SEC == _manifest_entry()["timeout"]


def test_worktree_edit_gate_has_no_registration_of_its_own():
    manifest = json.loads((REPO_ROOT / "hooks" / "manifest.json").read_text())
    assert "worktree-edit-gate" not in {h["name"] for h in manifest["hooks"]}


def _run(monkeypatch, capsys, payload: dict, **env: str):
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    rc = guard.main()
    captured = capsys.readouterr()
    return rc, captured.out, captured.err


def test_a_worktree_block_settles_the_call(monkeypatch, capsys):
    calls: list[str] = []
    monkeypatch.setattr(guard, "_guard", lambda: calls.append("guard") or 0)
    worktree = guard._folded_check.load(
        HOOK_DIR / "worktree_check.py", "_praxis_pbguard_worktree_check"
    )

    def blocked():
        import sys
        sys.stderr.write("[praxis:worktree-edit-gate] blocked\n")
        return 2

    monkeypatch.setattr(worktree, "main", blocked)
    rc, out, err = _run(monkeypatch, capsys, {"tool_name": "Edit", "tool_input": {}})
    assert (rc, out) == (2, "")
    assert "[praxis:worktree-edit-gate] blocked" in err
    assert calls == []


def test_the_guard_runs_on_the_same_payload_after_a_silent_check(monkeypatch, capsys):
    seen: list[dict] = []
    monkeypatch.setattr(guard, "_guard", lambda: seen.append(guard.read_payload()) or 0)
    payload = {"tool_name": "NotebookEdit", "tool_input": {"notebook_path": "/x/n.ipynb"}}
    rc, out, err = _run(monkeypatch, capsys, payload)
    assert (rc, out, err) == (0, "", "")
    assert seen == [payload]


def test_a_standalone_run_publishes_and_clears_a_deadline(monkeypatch, capsys):
    runtime = guard._hook_runtime
    seen: list[object] = []
    monkeypatch.setattr(guard, "_guard", lambda: seen.append(runtime._MEMBER_DEADLINE) or 0)
    _run(monkeypatch, capsys, {"tool_name": "NotebookEdit", "tool_input": {}})
    assert seen and seen[0] is not None
    assert runtime._MEMBER_DEADLINE is None
