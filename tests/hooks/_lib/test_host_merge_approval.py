"""Host approval provider for the merge gates (issue #1639).

Runs both real gate impls as hook processes against a stand-in provider
executable and transcripts from `tests/fixtures/merge_gate_fixtures.py`. Every
fixture's transcript path alone denies the merge (the human's answer was
relayed by the host, not typed), so a pass can only come from the provider.
"""
from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "hooks" / "_lib"))
sys.path.insert(0, str(REPO_ROOT / "tests" / "fixtures"))

# tests/test_no_live_keys_in_fixtures.sh scans every file under tests/fixtures,
# so importing the generator must not leave a __pycache__ there.
_saved_dont_write = sys.dont_write_bytecode
sys.dont_write_bytecode = True
import _hermes  # noqa: E402
import _host_merge_approval as host  # noqa: E402
import merge_gate_fixtures as fx  # noqa: E402
sys.dont_write_bytecode = _saved_dont_write

MOMENTUM = REPO_ROOT / "hooks" / "preflight-gate" / "merge-gate" / "briefing.py"
PRE_MERGE = REPO_ROOT / "hooks" / "preflight-gate" / "merge-gate" / "approval.py"
MERGE = "gh pr merge 999 --repo o/r --squash"
BRIEFING = fx.section("o/r#999") + "\nApprove merge of #999?"

_PROVIDER = """#!/usr/bin/env python3
import json, os, sys, time
spec = json.load(open(os.environ["FAKE_PROVIDER_SPEC"]))
with open(os.environ["FAKE_PROVIDER_LOG"], "a") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\\n")
time.sleep(spec.get("sleep", 0))
sys.stdout.write(spec.get("stdout", ""))
sys.exit(spec.get("exit", 0))
"""


def _record(**over) -> dict:
    rec = {"approved": True, "ref": "approval-1@abc", "repo": "o/r", "pr": 999,
           "briefing": BRIEFING, "approved_at": time.time() - 60}
    rec.update(over)
    return rec


@pytest.fixture
def env(tmp_path):
    provider = tmp_path / "provider"
    provider.write_text(_PROVIDER)
    provider.chmod(0o755)
    base = {k: v for k, v in os.environ.items()
            if not k.startswith(("PRAXIS_MOMENTUM", "PRAXIS_STATE_DIR", "PRAXIS_MERGE_APPROVAL",
                                 "PRAXIS_MERGE_REQUIRE_BACKGROUND"))}
    base.update(PRAXIS_HOME=str(tmp_path / "home"),
                PRAXIS_MERGE_APPROVAL_PROVIDER=str(provider),
                FAKE_PROVIDER_SPEC=str(tmp_path / "spec.json"),
                FAKE_PROVIDER_LOG=str(tmp_path / "calls.log"))
    return base


def _provider(env: dict, record: dict | None = None, *, stdout: str | None = None,
              code: int = 0, sleep: float = 0) -> None:
    out = stdout if stdout is not None else json.dumps(record if record is not None else _record())
    Path(env["FAKE_PROVIDER_SPEC"]).write_text(json.dumps({"stdout": out, "exit": code, "sleep": sleep}))


def _calls(env: dict) -> list[list[str]]:
    log = Path(env["FAKE_PROVIDER_LOG"])
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def _transcript(tmp_path: Path, case: str = "momentum-merge-host-relayed.jsonl") -> Path:
    return fx.write(tmp_path, case, fx.CASES[case]())


def _run(hook: Path, env: dict, transcript: Path, command: str = MERGE,
         tool_use_id: str = "t1") -> str:
    payload = {"tool_name": "Bash", "tool_input": {"command": command},
               "transcript_path": str(transcript), "session_id": "s1",
               "tool_use_id": tool_use_id, "hook_event_name": "PreToolUse"}
    proc = subprocess.run([sys.executable, str(hook)], input=json.dumps(payload),
                          capture_output=True, text=True, env=env, timeout=30)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


def _decision(out: str) -> str | None:
    if not out.strip():
        return None
    return json.loads(out)["hookSpecificOutput"]["permissionDecision"]


def _both(env, transcript, command=MERGE, tool_use_id="t1", order=(PRE_MERGE, MOMENTUM)):
    return {hook.stem: _run(hook, env, transcript, command, tool_use_id) for hook in order}


@pytest.mark.parametrize("order", [(PRE_MERGE, MOMENTUM), (MOMENTUM, PRE_MERGE)],
                         ids=["manifest-order", "reverse-order"])
def test_valid_record_releases_both_gates_with_one_provider_call(env, tmp_path, order):
    _provider(env)
    out = _both(env, _transcript(tmp_path), order=order)
    assert _decision(out["briefing"]) is None
    assert _decision(out["approval"]) is None
    assert _calls(env) == [["merge-approval", "--repo", "o/r", "--pr", "999", "--session", "s1"]]


def test_without_provider_the_relayed_answer_is_denied(env, tmp_path):
    """Control: the fixture's transcript path alone stops the merge."""
    _provider(env)
    del env["PRAXIS_MERGE_APPROVAL_PROVIDER"]
    out = _both(env, _transcript(tmp_path))
    assert _decision(out["briefing"]) == "deny"
    assert _decision(out["approval"]) == "ask"
    assert "host approval provider" not in json.dumps(out)
    assert _calls(env) == []


@pytest.mark.parametrize("record, why", [
    (_record(pr=1000), "names PR 1000"),
    (_record(repo="o/other"), "names repo 'o/other'"),
    (_record(briefing="- What changed: x\n- Verified: y\n- Risk: z"), "fewer than 4"),
    (_record(approved=False), "no approval"),
    (_record(approved="true"), "no approval"),
    (_record(pr="999"), "names PR '999'"),
    (_record(ref=""), "has no ref"),
    (_record(approved_at=time.time() - 40 * 24 * 3600), "older than 30 days"),
    (_record(approved_at=None), "no approved_at"),
    (_record(approved_at=time.time() + 3600), "in the future"),
])
def test_record_that_does_not_match_the_merge_is_refused(env, tmp_path, record, why):
    _provider(env, record)
    out = _both(env, _transcript(tmp_path))
    assert _decision(out["briefing"]) == "deny"
    assert _decision(out["approval"]) == "ask"
    for text in out.values():
        assert "did not release this merge" in text and why in text
    assert len(_calls(env)) == 1


@pytest.mark.parametrize("stdout, code, why", [
    (None, 3, "exited 3"),
    (json.dumps({"approved": False, "reason": "stale-head\nx"}), 1, "exited 1 (reason: stale-head x)"),
    (json.dumps({**_record(), "approved_at": float("nan")}), 0, "in the future"),
])
def test_provider_failure_is_refused(env, tmp_path, stdout, code, why):
    """A provider that answered, even with a crash exit, keeps the prompt."""
    _provider(env, stdout=stdout, code=code)
    out = _both(env, _transcript(tmp_path))
    assert _decision(out["briefing"]) == "deny"
    assert _decision(out["approval"]) == "ask"
    assert why in out["briefing"]


@pytest.mark.parametrize("briefing, released", [
    (BRIEFING, False),
    ("- Background: imports failed (o/r#998)\n" + BRIEFING, True),
])
def test_required_background_is_checked_in_the_approved_briefing(env, tmp_path, briefing, released):
    """With the Background item required, the briefing the human approved in
    the host's channel needs it too; the transcript path is not the only one."""
    env["PRAXIS_MERGE_REQUIRE_BACKGROUND"] = "1"
    _provider(env, _record(briefing=briefing))
    out = _both(env, _transcript(tmp_path))
    if released:
        assert _decision(out["briefing"]) is None and _decision(out["approval"]) is None
    else:
        assert _decision(out["briefing"]) == "deny"
        assert _decision(out["approval"]) == "ask"
        assert "has no `Background:` item" in out["approval"]


_RETRY = "run the same command again in a moment"


@pytest.mark.parametrize("order", [(PRE_MERGE, MOMENTUM), (MOMENTUM, PRE_MERGE)],
                         ids=["manifest-order", "reverse-order"])
@pytest.mark.parametrize("stdout", [
    "not json",
    "[1, 2]",
    json.dumps(_record()) + "\n" + json.dumps(_record()),
    "",
])
def test_unreadable_answer_denies_with_a_retry_instead_of_asking(env, tmp_path, stdout, order):
    """Exit 0 with output that is not one JSON object is no answer: the
    prompt it would raise may have nobody watching, so both gates deny and
    say to retry, from one provider call."""
    _provider(env, stdout=stdout)
    out = _both(env, _transcript(tmp_path), order=order)
    for text in out.values():
        assert _decision(text) == "deny"
        assert "gave no answer (the provider output is not one JSON object)" in text
        assert _RETRY in text
    assert len(_calls(env)) == 1


def test_provider_that_cannot_be_run_denies_with_a_retry(env, tmp_path):
    """An executable whose interpreter is missing raises OSError on exec."""
    Path(env["PRAXIS_MERGE_APPROVAL_PROVIDER"]).write_text("#!/nonexistent/interpreter\n")
    out = _both(env, _transcript(tmp_path))
    for text in out.values():
        assert _decision(text) == "deny"
        assert "the provider could not be run" in text and _RETRY in text


def test_briefing_deny_leads_with_the_retry_when_unanswered(env, tmp_path):
    _provider(env, stdout="not json")
    text = json.loads(_run(MOMENTUM, env, _transcript(tmp_path)))
    reason = text["hookSpecificOutput"]["permissionDecisionReason"]
    assert reason.startswith("host approval provider gave no answer")


@pytest.mark.parametrize("command, why", [
    ("gh pr merge 999 --repo o/r --squash && gh pr merge 1000 --repo o/r --squash",
     "not one merge"),
    ("for n in 999; do gh pr merge $n --repo o/r; done", "not one merge"),
    ("cd ../other && gh pr merge 999 --repo o/r --squash", "not one merge"),
    ("gh pr merge 999 --squash", "does not name its repo"),
    ("gh pr merge --squash", "not one merge"),
])
def test_merge_without_one_bound_target_never_calls_the_provider(env, tmp_path, command, why):
    _provider(env)
    out = _run(MOMENTUM, env, _transcript(tmp_path), command)
    assert _decision(out) == "deny" and why in out
    assert _calls(env) == []


def test_pull_url_names_the_repo(env, tmp_path):
    _provider(env)
    out = _run(MOMENTUM, env, _transcript(tmp_path), "gh pr merge https://github.com/o/r/pull/999 --squash")
    assert _decision(out) is None
    assert _calls(env)[0][1:5] == ["--repo", "o/r", "--pr", "999"]


@pytest.mark.parametrize("command", [
    "gh pr merge https://github.com/o/r/pull/999 --repo o/r --squash",
    "gh pr merge 999 --repo=O/R --squash",
    "gh pr merge 999 -Ro/r --squash",
    "gh -R github.com/o/r pr merge 999 --squash",
    "gh pr merge 999 --repo o/r --subject 'see https://github.com/a/b/pull/999' --squash",
])
def test_agreeing_repo_references_release(env, tmp_path, command):
    _provider(env)
    assert _decision(_run(MOMENTUM, env, _transcript(tmp_path), command)) is None
    assert _calls(env)[0][1:3] == ["--repo", "o/r"]


@pytest.mark.parametrize("command, why", [
    # gh merges the URL's repo, not --repo's: the approval for o/r#999 must
    # not release a/b#999.
    ("gh pr merge --repo o/r https://github.com/a/b/pull/999 --squash", "more than one repo"),
    ("gh pr merge -R o/r https://github.com/a/b/pull/999 --squash", "more than one repo"),
    # gh keeps the last -R.
    ("gh pr merge 999 -R o/r -R a/b --squash", "more than one repo"),
    ("gh pr merge 999 --repo ghe.example.com/o/r --squash", "targets host ghe.example.com"),
    ("gh pr merge https://ghe.example.com/o/r/pull/999 --squash", "targets host ghe.example.com"),
    ("gh pr merge 999 --repo o/r/extra --squash", "targets host o,"),
    ("gh pr merge 999 --repo o --squash", "cannot be read"),
])
def test_merge_naming_another_target_never_calls_the_provider(env, tmp_path, command, why):
    _provider(env)
    out = _run(MOMENTUM, env, _transcript(tmp_path), command)
    assert _decision(out) == "deny" and why in out
    assert _calls(env) == []


def test_exported_gh_host_never_calls_the_provider(env, tmp_path):
    _provider(env)
    out = _run(MOMENTUM, env, _transcript(tmp_path, "momentum-merge-host-relayed-gh-host.jsonl"))
    assert _decision(out) == "deny" and "GH_HOST was exported" in out
    assert _calls(env) == []


def _load_impl(path: Path, name: str):
    import importlib.util
    saved = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = saved
    return module


def test_a_crash_in_the_check_refuses(env, tmp_path, monkeypatch):
    """`host_merge_decision` catches everything: the momentum hook is
    `@fail_open`, so an escaping exception would release the merge."""
    gate = _load_impl(MOMENTUM, "momentum_crash")

    def boom(**_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(gate._host_approval, "decide", boom)
    payload = {"tool_input": {"command": MERGE}, "transcript_path": str(_transcript(tmp_path)),
               "session_id": "s1", "tool_use_id": "t1"}
    decision = gate.host_merge_decision(payload)
    assert not decision.released and "check failed (RuntimeError)" in decision.detail


def test_pre_merge_gate_keeps_the_prompt_when_the_sibling_fails(tmp_path, monkeypatch):
    gate = _load_impl(PRE_MERGE, "pre_merge_crash")

    def broken():
        raise RuntimeError("boom")

    monkeypatch.setattr(gate, "_briefing", broken)
    released, note, unanswered = gate.host_approval({"tool_input": {"command": MERGE}})
    assert released is False and unanswered is False and "check failed (RuntimeError)" in note


@pytest.mark.parametrize("path", ["provider-missing", "relative/provider"])
def test_unusable_provider_path_is_refused(env, tmp_path, path):
    env["PRAXIS_MERGE_APPROVAL_PROVIDER"] = str(tmp_path / path) if path == "provider-missing" else path
    out = _run(MOMENTUM, env, _transcript(tmp_path))
    assert _decision(out) == "deny" and "not an absolute path to an executable" in out


def test_inline_env_prefix_does_not_reach_the_hook(env, tmp_path):
    _provider(env)
    provider = env.pop("PRAXIS_MERGE_APPROVAL_PROVIDER")
    out = _run(MOMENTUM, env, _transcript(tmp_path), f"PRAXIS_MERGE_APPROVAL_PROVIDER={provider} {MERGE}")
    assert _decision(out) == "deny"
    assert _calls(env) == []


def test_missing_tool_use_id_is_refused(env, tmp_path):
    _provider(env)
    out = _run(MOMENTUM, env, _transcript(tmp_path), tool_use_id="")
    assert _decision(out) == "deny" and "no session_id or tool_use_id" in out
    assert _calls(env) == []


def test_one_approval_releases_one_merge(env, tmp_path):
    _provider(env)
    transcript = _transcript(tmp_path)
    assert _decision(_run(MOMENTUM, env, transcript, tool_use_id="t1")) is None
    again = _run(MOMENTUM, env, transcript, tool_use_id="t2")
    assert _decision(again) == "deny" and "already released another merge" in again


def test_ref_spent_on_a_merge_that_ran_stays_spent(env, tmp_path):
    _provider(env)
    first = _transcript(tmp_path, "momentum-merge-host-relayed.jsonl")
    assert _decision(_run(MOMENTUM, env, first, tool_use_id="m1")) is None
    later = _transcript(tmp_path, "momentum-merge-host-relayed-merged.jsonl")
    assert _decision(_run(MOMENTUM, env, later, tool_use_id="t2")) == "deny"


def test_ref_spent_on_a_merge_that_failed_is_freed(env, tmp_path):
    """A sibling gate blocked the released call, so nothing merged: the retry
    releases on the same approval."""
    _provider(env)
    first = _transcript(tmp_path, "momentum-merge-host-relayed.jsonl")
    assert _decision(_run(MOMENTUM, env, first, tool_use_id="m1")) is None
    later = _transcript(tmp_path, "momentum-merge-host-relayed-failed-merge.jsonl")
    assert _decision(_run(MOMENTUM, env, later, tool_use_id="t2")) is None
    third = _run(MOMENTUM, env, later, tool_use_id="t3")
    assert _decision(third) == "deny", "the retry spent it again"


def _hermes_transcript(tmp_path: Path, merge_result: str, *, compacted: bool = False) -> Path:
    """The relayed-answer session as Hermes stores it, with merge call `m1`
    answered by `merge_result`, rendered by the bridge's transcript sync.
    `compacted` archives every row up to the merge result the way Hermes
    compaction does (`active = 0`) behind one summary row."""
    def call(cid: str, command: str) -> str:
        return json.dumps([{"id": cid, "type": "function", "function": {
            "name": "terminal", "arguments": json.dumps({"command": command, "workdir": "/w/r"})}}])

    db = tmp_path / "state.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT, "
                 "tool_call_id TEXT, tool_calls TEXT, tool_name TEXT, active INTEGER DEFAULT 1)")
    conn.executemany(
        "INSERT INTO messages (id, session_id, role, content, tool_call_id, tool_calls, tool_name) "
        "VALUES (?, 's1', ?, ?, ?, ?, ?)", [
            (1, "user", "prepare o/r#999 for merge", None, None, None),
            (2, "assistant", "", None, call("c1", "gh pr checks 999 --repo o/r"), None),
            (3, "tool", json.dumps({"output": "all checks passing", "exit_code": 0, "error": None}),
             "c1", None, "terminal"),
            (4, "assistant", BRIEFING, None, None, None),
            (5, "user", "[host notice] An answer for your question arrived in another channel. "
                        "Read it there before you continue.", None, None, None),
            (6, "assistant", "", None, call("m1", MERGE), None),
            (7, "tool", merge_result, "m1", None, "terminal"),
        ])
    if compacted:
        conn.execute("UPDATE messages SET active = 0")
        conn.execute("INSERT INTO messages (id, session_id, role, content) VALUES "
                     "(8, 's1', 'user', '[CONTEXT COMPACTION] earlier turns were summarized')")
    conn.commit()
    conn.close()
    out = _hermes.sync_transcript("s1", tmp_path / "hermes-transcripts", db)
    assert out is not None
    return out


def test_ref_spent_on_a_call_a_hermes_hook_blocked_is_freed(env, tmp_path):
    """A Hermes hook blocked the released call, and Hermes appended a context
    file it found under the call's workdir to that result: nothing merged, so
    the retry releases on the same approval."""
    _provider(env)
    assert _decision(_run(MOMENTUM, env, _transcript(tmp_path), tool_use_id="m1")) is None
    blocked = (json.dumps({"error": "[sibling-hook] read the contract map first"})
               + "\n\n[Subdirectory context discovered: r/CLAUDE.md]\n# Repo rules")
    later = _hermes_transcript(tmp_path, blocked)
    assert _decision(_run(MOMENTUM, env, later, tool_use_id="t2")) is None
    assert _decision(_run(MOMENTUM, env, later, tool_use_id="t3")) == "deny", "the retry spent it again"


def test_ref_spent_on_a_hermes_merge_that_ran_stays_spent(env, tmp_path):
    _provider(env)
    assert _decision(_run(MOMENTUM, env, _transcript(tmp_path), tool_use_id="m1")) is None
    merged = (json.dumps({"output": "merged", "exit_code": 0, "error": None})
              + "\n\n[Subdirectory context discovered: r/CLAUDE.md]\n# Repo rules")
    again = _run(MOMENTUM, env, _hermes_transcript(tmp_path, merged), tool_use_id="t2")
    assert _decision(again) == "deny"


def _hermes_decide(env: dict, tmp_path: Path, transcript: Path, tool_use_id: str, host="hermes"):
    """`host_merge_decision` as the Hermes bridge runs it: in process, with the
    dispatcher's host published and `state.db` under `HERMES_HOME`."""
    import _hook_runtime
    gate = _load_impl(MOMENTUM, f"momentum_{host}_{tool_use_id}")
    payload = {"tool_input": {"command": MERGE}, "transcript_path": str(transcript),
               "session_id": "s1", "tool_use_id": tool_use_id}
    _hook_runtime.set_member_host(host)
    try:
        with _environ(dict(env, HERMES_HOME=str(tmp_path))):
            return gate.host_merge_decision(payload)
    finally:
        _hook_runtime.set_member_host(None)


_GH_FAILED = json.dumps({"output": "X Pull request o/r#999 is not mergeable: the base branch policy "
                                   "prohibits the merge.", "exit_code": 1, "error": None})


def test_ref_spent_on_a_hermes_merge_that_failed_before_compaction_is_freed(env, tmp_path):
    """Compaction archived the failed merge's result, so the rebuilt transcript
    no longer holds it; `state.db` still does, and nothing merged."""
    _provider(env)
    assert _decision(_run(MOMENTUM, env, _transcript(tmp_path), tool_use_id="m1")) is None
    later = _hermes_transcript(tmp_path, _GH_FAILED, compacted=True)
    assert "m1" not in later.read_text(), "compaction should drop the merge from the transcript"
    assert _hermes_decide(env, tmp_path, later, "t2").released
    assert not _hermes_decide(env, tmp_path, later, "t3").released, "the retry spent it again"


def test_ref_spent_on_a_hermes_merge_that_ran_before_compaction_stays_spent(env, tmp_path):
    _provider(env)
    assert _decision(_run(MOMENTUM, env, _transcript(tmp_path), tool_use_id="m1")) is None
    merged = json.dumps({"output": "merged", "exit_code": 0, "error": None})
    later = _hermes_transcript(tmp_path, merged, compacted=True)
    decision = _hermes_decide(env, tmp_path, later, "t2")
    assert not decision.released and "already released another merge" in decision.detail


def test_other_hosts_never_read_hermes_state_db(env, tmp_path):
    """Another host's session id never reaches Hermes's store."""
    _provider(env)
    assert _decision(_run(MOMENTUM, env, _transcript(tmp_path), tool_use_id="m1")) is None
    later = _hermes_transcript(tmp_path, _GH_FAILED, compacted=True)
    assert not _hermes_decide(env, tmp_path, later, "t2", host="claude").released


def test_ref_spent_on_a_merge_that_failed_past_the_tail_window_is_freed(env, tmp_path):
    """The retry comes after more lines than the gate's tail window holds."""
    _provider(env)
    assert _decision(_run(MOMENTUM, env, _transcript(tmp_path), tool_use_id="m1")) is None
    later = _transcript(tmp_path, "momentum-merge-host-relayed-failed-merge.jsonl")
    filler = json.dumps({"type": "assistant", "message": {
        "role": "assistant", "content": [{"type": "text", "text": "still working"}]}})
    with later.open("a") as fh:
        fh.write((filler + "\n") * 500)
    assert _decision(_run(MOMENTUM, env, later, tool_use_id="t2")) is None
    assert _decision(_run(MOMENTUM, env, later, tool_use_id="t3")) == "deny", "the retry spent it again"


def test_failed_call_frees_the_ref_only_in_its_own_session(env, tmp_path):
    _provider(env)
    transcript = _transcript(tmp_path, "momentum-merge-host-relayed-failed-merge.jsonl")
    decide = _decide_in_process(env)
    assert decide(session_id="other", tool_use_id="m1", transcript=transcript).released
    assert not decide(session_id="s1", tool_use_id="t2", transcript=transcript).released


def _decide_in_process(env):
    """`host.decide` with the test's environment, as the gates call it."""
    def call(*, session_id, tool_use_id, transcript, pr="999", repo="o/r"):
        entries = [json.loads(line) for line in Path(transcript).read_text().splitlines()]
        failed = {b["tool_use_id"] for e in entries for b in (e["message"]["content"]
                  if isinstance(e["message"]["content"], list) else [])
                  if b.get("type") == "tool_result" and b.get("is_error")}
        with _environ(env):
            return host.decide(session_id=session_id, tool_use_id=tool_use_id, repo=repo, pr=pr,
                               refusal=None, count_items=lambda t: 6 if "Approve" in t else 0,
                               min_items=4, call_failed=lambda tid: tid in failed)
    return call


@contextlib.contextmanager
def _environ(env):
    saved = dict(os.environ)
    os.environ.clear()
    os.environ.update(env)
    try:
        yield
    finally:
        os.environ.clear()
        os.environ.update(saved)


def test_provider_timeout_is_refused(env, tmp_path, monkeypatch):
    monkeypatch.setattr(host, "PROVIDER_TIMEOUT_SEC", 0.5)
    _provider(env, sleep=3)
    decision = _decide_in_process(env)(session_id="s1", tool_use_id="t1",
                                       transcript=_transcript(tmp_path))
    assert not decision.released and "did not answer within 0.5 s" in decision.detail
    assert decision.unanswered and _RETRY in decision.note()


def test_short_hook_budget_is_refused_without_calling(env, tmp_path, monkeypatch):
    """Under the dispatcher the provider gets only what is left of the group
    deadline; below the subprocess floor it is not started at all."""
    import _hook_runtime
    _provider(env)
    transcript = _transcript(tmp_path)
    monkeypatch.setattr(_hook_runtime, "_MEMBER_DEADLINE", time.monotonic() + 0.2)
    decision = _decide_in_process(env)(session_id="s1", tool_use_id="t1", transcript=transcript)
    assert not decision.released and "too little hook time" in decision.detail
    assert decision.unanswered
    assert _calls(env) == []


def test_unlocked_state_never_releases(env, tmp_path, monkeypatch):
    @contextlib.contextmanager
    def no_lock(path, timeout=None):
        yield False

    monkeypatch.setattr(host, "state_lock", no_lock)
    _provider(env)
    decision = _decide_in_process(env)(session_id="s1", tool_use_id="t1",
                                       transcript=_transcript(tmp_path))
    assert not decision.released and "lock was not acquired" in decision.detail
    assert not decision.unanswered, "a praxis-side lock miss is not the provider's silence"
    assert _calls(env) == []


def test_refusal_is_recorded_once_per_call(env, tmp_path):
    """The second gate reads the first gate's outcome, refusals included, so a
    provider that answers differently on a second call cannot split the gates."""
    _provider(env, code=1)
    transcript = _transcript(tmp_path)
    assert _decision(_run(PRE_MERGE, env, transcript)) == "ask"
    _provider(env)
    assert _decision(_run(MOMENTUM, env, transcript)) == "deny"
    assert len(_calls(env)) == 1


def test_no_answer_is_recorded_once_per_call(env, tmp_path):
    """The second gate reads the first gate's no-answer too, so it neither
    asks the provider again nor falls back to the prompt."""
    _provider(env, stdout="not json")
    transcript = _transcript(tmp_path)
    assert _decision(_run(PRE_MERGE, env, transcript)) == "deny"
    _provider(env)
    second = _run(MOMENTUM, env, transcript)
    assert _decision(second) == "deny" and _RETRY in second
    assert len(_calls(env)) == 1


def test_retry_after_no_answer_releases_and_then_spends(env, tmp_path):
    """The provider stays silent on the first call; the retry, a new tool
    call, asks it again and the same approval releases once."""
    transcript = _transcript(tmp_path)
    _provider(env, stdout="")
    assert _decision(_run(PRE_MERGE, env, transcript, tool_use_id="t1")) == "deny"
    _provider(env)
    assert _decision(_run(PRE_MERGE, env, transcript, tool_use_id="t2")) is None
    assert _decision(_run(MOMENTUM, env, transcript, tool_use_id="t2")) is None
    again = _run(MOMENTUM, env, transcript, tool_use_id="t3")
    assert _decision(again) == "deny" and "already released another merge" in again
    assert len(_calls(env)) == 3


def _approval_in_process(env: dict, transcript: Path, tool_use_id: str) -> str:
    """The approval gate's `main()` in this process, so a patched provider
    timeout reaches it; its stdout."""
    import io
    from contextlib import redirect_stdout
    gate = _load_impl(PRE_MERGE, f"pre_merge_{tool_use_id}")
    payload = {"tool_name": "Bash", "tool_input": {"command": MERGE},
               "transcript_path": str(transcript), "session_id": "s1",
               "tool_use_id": tool_use_id, "hook_event_name": "PreToolUse"}
    out = io.StringIO()
    saved = sys.stdin
    sys.stdin = io.StringIO(json.dumps(payload))
    try:
        with _environ(env), redirect_stdout(out):
            getattr(gate.main, "__wrapped__", gate.main)()
    finally:
        sys.stdin = saved
    return out.getvalue()


def test_retry_after_a_timeout_frees_the_ref_a_failed_merge_spent(env, tmp_path, monkeypatch):
    """The 2nd call of a merge whose 1st call released the approval and was
    then blocked by a sibling hook: the provider times out on the 2nd call,
    which is denied with a retry rather than an approval prompt; the 3rd call
    finds the 1st call failed, frees the ref and releases; a 4th is refused."""
    _provider(env)
    assert _decision(_run(MOMENTUM, env, _transcript(tmp_path), tool_use_id="m1")) is None
    later = _transcript(tmp_path, "momentum-merge-host-relayed-failed-merge.jsonl")

    monkeypatch.setattr(host, "PROVIDER_TIMEOUT_SEC", 0.5)
    _provider(env, sleep=3)
    timed_out = _approval_in_process(env, later, "t2")
    assert _decision(timed_out) == "deny"
    assert "did not answer within 0.5 s" in timed_out and _RETRY in timed_out

    _provider(env)
    assert _decision(_approval_in_process(env, later, "t3")) is None
    assert _decision(_run(MOMENTUM, env, later, tool_use_id="t3")) is None
    fourth = _run(MOMENTUM, env, later, tool_use_id="t4")
    assert _decision(fourth) == "deny" and "already released another merge" in fourth
