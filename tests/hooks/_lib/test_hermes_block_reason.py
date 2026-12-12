"""The Hermes bridge's block message leads with the denying gate's own text (issue #1758).

A PreToolUse group's stderr holds every member's output in run order, so
advisories from members that ran before the deny come first. The bridge used to
cut the whole stderr at 800 characters, and once those advisories filled it the
agent saw only advisories as the tool error, never why the call was blocked.

These tests run the real dispatcher over a fixture roster (an advisory member
that writes a long stderr, then a member that exits 2), through
`bridge.pre_tool_call`, the same path a Hermes `pre_tool_call` takes.

Run: python3 -m pytest tests/hooks/_lib/test_hermes_block_reason.py -q
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
BRIDGE = REPO_ROOT / "plugins" / "hermes" / "bridge.py"

ADVISORY = "[memory:hookable] " + "a" * 880
REASON = "MERGE-GATE PERF-LEAK-REVIEW blocked. Why: could not resolve the head of the PR."


def _load_bridge():
    spec = importlib.util.spec_from_file_location("hermes_bridge_block_reason", BRIDGE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def _member(tmp_path: Path, name: str, stderr: str, rc: int) -> tuple[str, str, Path]:
    impl = tmp_path / name / "impl.py"
    impl.parent.mkdir(parents=True)
    impl.write_text(f"import sys\ndef main():\n    sys.stderr.write({stderr!r})\n    return {rc}\n")
    return ("fixture", name, impl)


def _block(monkeypatch, tmp_path: Path, members: list[tuple[str, str, Path]]) -> dict:
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes"))
    monkeypatch.setenv("PRAXIS_HOME", str(tmp_path / "praxis"))
    monkeypatch.setenv("PRAXIS_FIRE_TELEMETRY_FILE", str(tmp_path / "fires.jsonl"))
    bridge = _load_bridge()
    dispatch = sys.modules["_dispatch"]
    timeouts = {(role, name): 10.0 for role, name, _impl in members}
    monkeypatch.setattr(dispatch, "load_group", lambda *a, **k: (members, 10.0, timeouts))
    monkeypatch.setattr(bridge, "_groups", lambda event, tool: ["Bash"])
    return bridge.pre_tool_call({"tool_name": "terminal", "tool_input": {"command": "gh pr merge 1"},
                                 "session_id": "", "cwd": str(tmp_path), "extra": {"tool_call_id": "t"}})


def test_reason_survives_advisories_that_fill_the_cut(monkeypatch, tmp_path):
    response = _block(monkeypatch, tmp_path, [
        _member(tmp_path, "advisory", ADVISORY + "\n", 0),
        _member(tmp_path, "denier", REASON + "\n", 2),
    ])
    assert response["action"] == "block"
    assert response["message"].startswith(REASON)


def test_advisories_follow_the_reason_while_room_is_left(monkeypatch, tmp_path):
    response = _block(monkeypatch, tmp_path, [
        _member(tmp_path, "advisory", "[memory:hookable] short note\n", 0),
        _member(tmp_path, "denier", REASON + "\n", 2),
    ])
    assert response["message"].startswith(REASON)
    assert "[memory:hookable] short note" in response["message"]


def test_a_silent_deny_names_the_gate(monkeypatch, tmp_path):
    response = _block(monkeypatch, tmp_path, [
        _member(tmp_path, "advisory", ADVISORY + "\n", 0),
        _member(tmp_path, "denier", "", 2),
    ])
    assert response["message"].startswith("Blocked by praxis gate denier.")


def test_positive_control_an_allowed_call_is_not_blocked(monkeypatch, tmp_path):
    """The same roster without the denier allows the call, so the block above is the denier's."""
    response = _block(monkeypatch, tmp_path, [_member(tmp_path, "advisory", ADVISORY + "\n", 0)])
    assert response.get("action") != "block"
