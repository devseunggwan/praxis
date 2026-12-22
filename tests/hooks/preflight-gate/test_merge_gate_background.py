"""merge-gate briefing check: the opt-in Background item.

With `PRAXIS_MERGE_REQUIRE_BACKGROUND=1` in the hook environment a briefing
releases a merge only when it also carries a `Background:` (or `배경:`) item,
whatever its other items score; unset, the gate scores briefings exactly as
before. Each case runs the real check as a hook process on a transcript built
from `tests/fixtures/merge_gate_fixtures.py` helpers, once per setting.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "tests" / "fixtures"))

# tests/test_no_live_keys_in_fixtures.sh scans every file under tests/fixtures,
# so importing the generator must not leave a __pycache__ there.
_saved_dont_write = sys.dont_write_bytecode
sys.dont_write_bytecode = True
import merge_gate_fixtures as fx  # noqa: E402
sys.dont_write_bytecode = _saved_dont_write

HOOK = REPO_ROOT / "hooks" / "preflight-gate" / "merge-gate" / "briefing.py"
ENV_NAME = "PRAXIS_MERGE_REQUIRE_BACKGROUND"
MERGE = "gh pr merge 999 --squash"
BACKGROUND = "- Background: the parser dropped rows (issue o/r#998); unmerged, imports keep failing\n"
BACKGROUND_KO = "- 배경: the parser dropped rows (o/r#998); unmerged, imports keep failing\n"


def _env(on: bool) -> dict:
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("PRAXIS_MOMENTUM", "PRAXIS_MERGE_"))}
    if on:
        env[ENV_NAME] = "1"
    return env


def _prior_turn(briefing: str, reply: str = "merge") -> list[dict]:
    """Briefing of #999 in the turn before the user's approval; nothing merged."""
    return [
        fx.user("prepare PR #999 for merge"),
        fx.bash("c1", "gh pr checks 999"), fx.result("c1", "all checks passing"),
        fx.prose(briefing),
        fx.user(reply),
    ]


def _briefing(extra: str = "") -> str:
    """A briefing the item counter scores 6 of 6, with `extra` lines first."""
    return "PR #999 merge briefing\n" + extra + fx.section("PR #999").split("\n", 1)[1] + "\nApprove merge of #999?"


def _run(tmp_path: Path, events: list[dict], on: bool, command: str = MERGE) -> str | None:
    transcript = fx.write(tmp_path, "t.jsonl", events)
    payload = {"tool_name": "Bash", "tool_input": {"command": command},
               "transcript_path": str(transcript), "session_id": "s1",
               "tool_use_id": "m1", "hook_event_name": "PreToolUse"}
    proc = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload),
                          capture_output=True, text=True, env=_env(on), timeout=30)
    assert proc.returncode == 0, proc.stderr
    if not proc.stdout.strip():
        return None
    out = json.loads(proc.stdout)["hookSpecificOutput"]
    return out["permissionDecision"] + ": " + out.get("permissionDecisionReason", "")


def test_on_without_background_denies_and_asks_for_it(tmp_path):
    verdict = _run(tmp_path, _prior_turn(_briefing()), on=True)
    assert verdict is not None and verdict.startswith("deny")
    assert "`Background:`" in verdict and ENV_NAME in verdict


@pytest.mark.parametrize("extra", [BACKGROUND, BACKGROUND_KO, "**Background**: see o/r#998\n"],
                         ids=["english", "korean", "bold-label"])
def test_on_with_background_releases(tmp_path, extra):
    assert _run(tmp_path, _prior_turn(_briefing(extra)), on=True) is None


def test_off_without_background_releases_as_before(tmp_path):
    assert _run(tmp_path, _prior_turn(_briefing()), on=False) is None


def test_on_prose_word_without_colon_is_not_a_background_item(tmp_path):
    text = _briefing("Some background on this change is in the issue.\n")
    assert _run(tmp_path, _prior_turn(text), on=True).startswith("deny")


def test_on_background_does_not_replace_the_other_items(tmp_path):
    """Background plus 3 of 6 items still falls short of the 4-item floor."""
    thin = ("PR #999 briefing\n" + BACKGROUND
            + "- What changed: x\n- Verified: tests pass\n- Risk: none\n")
    assert _run(tmp_path, _prior_turn(thin), on=True).startswith("deny")
    assert _run(tmp_path, _prior_turn(thin), on=False).startswith("deny")


def test_on_marker_does_not_stand_in_for_background(tmp_path):
    command = MERGE + " # briefing-surfaced: asked above"
    assert _run(tmp_path, _prior_turn(_briefing()), on=True, command=command).startswith("deny")
    assert _run(tmp_path, _prior_turn(_briefing(BACKGROUND)), on=True, command=command) is None


@pytest.mark.parametrize("on, extra, released", [
    (False, "", True),
    (True, "", False),
    (True, BACKGROUND, True),
])
def test_trivial_carve_out_keeps_the_background_requirement(tmp_path, on, extra, released):
    events = [fx.user("merge it"), fx.prose("Typo fix PR. " + extra + "Merging now.")]
    assert (_run(tmp_path, events, on=on) is None) is released


def _bulk(extra_833: str, extra_999: str) -> list[dict]:
    def sect(pr: str, extra: str) -> str:
        body = fx.section(f"PR #{pr}").split("\n", 1)[1]
        return f"### PR #{pr} - fix\n{extra}{body}"
    return [
        fx.user("check whether PRs 833 and 999 are ready and go ahead"),
        fx.bash("c1", "gh pr checks 833"), fx.result("c1", "all checks passing"),
        fx.bash("c2", "gh pr checks 999"), fx.result("c2", "all checks passing"),
        fx.prose("Two briefings.\n\n" + sect("833", extra_833) + "\n" + sect("999", extra_999)
                 + "\nApprove merge?"),
        fx.user("#833 #999 merge"),
    ]


@pytest.mark.parametrize("on, extra_999, released", [
    (False, "", True),
    (True, "", False),
    (True, BACKGROUND, True),
])
def test_bulk_section_needs_its_own_background(tmp_path, on, extra_999, released):
    """#833's section carries Background; only #999's own section decides #999."""
    events = _bulk(BACKGROUND, extra_999)
    assert (_run(tmp_path, events, on=on) is None) is released


@pytest.mark.parametrize("reply", ["ok", "#833 #999 merge"])
def test_sibling_background_does_not_cover_this_pr(tmp_path, reply):
    """A turn that briefs two PRs gives #999 no Background through #833's
    section, on the prior-turn path as well as the bulk one."""
    events = _bulk(BACKGROUND, "")
    events[-1] = fx.user(reply)
    assert _run(tmp_path, events, on=True).startswith("deny")
    events = _bulk(BACKGROUND, BACKGROUND)
    events[-1] = fx.user(reply)
    assert _run(tmp_path, events, on=True) is None


def test_sibling_background_in_the_current_turn_does_not_cover_this_pr(tmp_path):
    events = _bulk(BACKGROUND, "")
    events[-1:] = []
    events[0] = fx.user("merge #999 once it is briefed")
    assert _run(tmp_path, events, on=True).startswith("deny")
