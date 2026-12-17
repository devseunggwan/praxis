"""`record_review.py run`: prepare, one-shot reviewer, commit in one call (issue #1679).

The recorder runs as a subprocess against a fake `gh` and a fake `hermes` on
PATH, and the record it writes is read back by the merge-gate `perfleak` check,
so the real argv, record path and validator call are what is exercised.
"""
from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
RECORDER = REPO_ROOT / "skills" / "perf-leak-review" / "record_review.py"
GATE = REPO_ROOT / "hooks" / "preflight-gate" / "merge-gate" / "perfleak.py"

URL = "https://github.com/acme/widgets/pull/7"
MERGE = "gh pr merge 7 --repo acme/widgets --squash"
SESSION = "local-0123abcd"
DIFF = (
    "diff --git a/x.py b/x.py\n"
    "--- a/x.py\n+++ b/x.py\n"
    "@@ -1 +1,3 @@\n+for i in items:\n+    fetch(i)\n"
    "diff --git a/gone.py b/gone.py\n"
    "deleted file mode 100644\n"
    "--- a/gone.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-x = 1\n"
    "diff --git a/README.md b/README.md\n"
    "--- a/README.md\n+++ b/README.md\n@@ -1 +1 @@\n-a\n+b\n"
)
FINDING = {"class": "C1", "file": "x.py", "line": 2, "evidence": "fetch(i)", "confidence": "med", "grade": "candidate"}

FAKE_GH = """#!/usr/bin/env bash
state="$FAKE_STATE"
case "$1 $2" in
  "pr view") base=""; [[ "$*" == *baseRefName* ]] && base=" main"
             echo "$(cat "$state/url") $(cat "$state/head")$base" ;;
  "pr diff") if [ -f "$state/too_large" ]; then echo "HTTP 406: PullRequest.diff too_large" >&2; exit 1; fi
             if [ -f "$state/diff_error" ]; then cat "$state/diff_error" >&2; exit 1; fi
             cat "$state/diff"
             # GitHub can return another rendering of the same head's diff on the next call
             if [ -f "$state/diff_then" ]; then mv "$state/diff_then" "$state/diff"; fi ;;
  "api --hostname") cat "$state/clone_url" ;;
  *) exit 1 ;;
esac
"""

FAKE_HERMES = """#!/usr/bin/env bash
state="$FAKE_STATE"
printf '%s\\n' "$@" > "$state/hermes_argv"
while [ $# -gt 0 ]; do [ "$1" = --query-file ] && cp "$2" "$state/prompt"; shift; done
cat "$state/hermes_out"
cat "$state/hermes_err" >&2
# simulate a push landing while the reviewer runs
[ -f "$state/hermes_then_head" ] && cp "$state/hermes_then_head" "$state/head"
exit "$(cat "$state/hermes_rc" 2>/dev/null || echo 0)"
"""


def _script(path: Path, body: str) -> None:
    path.write_text(body)
    path.chmod(0o755)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout


@pytest.fixture
def env(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _script(bin_dir / "gh", FAKE_GH)
    _script(bin_dir / "hermes", FAKE_HERMES)
    repo = tmp_path / "checkout"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "x.py").write_text("for i in items:\n    fetch(i)\n")
    _git(repo, "add", "x.py")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "x")
    head = _git(repo, "rev-parse", "HEAD").strip()
    state = tmp_path / "state"
    state.mkdir()
    (state / "url").write_text(URL)
    (state / "head").write_text(head)
    (state / "diff").write_text(DIFF)
    hermes_root = tmp_path / "hermes"
    base = {k: v for k, v in os.environ.items() if not k.startswith(("PRAXIS_", "GH_", "HERMES_"))}
    base.update({
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "FAKE_STATE": str(state),
        "PRAXIS_HOME": str(tmp_path / "praxis"),
        "PRAXIS_FIRE_TELEMETRY_DISABLE": "1",
        "PRAXIS_MERGE_PERF_LEAK_REVIEW": "1",
        # the caller runs inside a named profile; the reviewer runs in the default one
        "HERMES_HOME": str(hermes_root / "profiles" / "implementer"),
    })
    return {"env": base, "state": state, "repo": repo, "head": head, "tmp": tmp_path,
            "db": hermes_root / "state.db", "hermes_root": hermes_root}


def _reviewer_says(env, envelope_text: str, rc: int = 0) -> None:
    (env["state"] / "hermes_out").write_text(f"{envelope_text}\n")
    (env["state"] / "hermes_err").write_text(f"\nsession_id: {SESSION}\n")  # `-Q` prints it on stderr
    (env["state"] / "hermes_rc").write_text(str(rc))


_OK = json.dumps({"content": "1|x", "total_lines": 1})


def _db(env) -> sqlite3.Connection:
    """The reviewer's state.db with the columns and tables the read check queries."""
    env["db"].parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(env["db"])
    con.execute("create table if not exists sessions (id text primary key, parent_session_id text)")
    con.execute("create table if not exists messages (session_id text, role text, tool_call_id text,"
                " tool_calls text, content text)")
    return con


def _store_calls(env, session: str, calls: list[dict[str, object]], results: dict[str, str],
                 parent: str | None = None) -> None:
    with contextlib.closing(_db(env)) as con, con:
        con.execute("insert or replace into sessions values (?, ?)", (session, parent))
        con.execute("insert into messages values (?, 'assistant', null, ?, null)", (session, json.dumps(calls)))
        for call_id, content in results.items():
            con.execute("insert into messages values (?, 'tool', ?, null, ?)", (session, call_id, content))


def _reviewer_read(env, *paths: str, session: str = SESSION, parent: str | None = None,
                   result: str = _OK) -> None:
    calls: list[dict[str, object]] = [
        {"id": f"{session}:{p}", "type": "function",
         "function": {"name": "read_file", "arguments": json.dumps({"path": p})}} for p in paths]
    _store_calls(env, session, calls, {str(c["id"]): result for c in calls}, parent)
    _store_calls(env, "other-session", [], {})


def _recorder(env, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(RECORDER), *args], capture_output=True, text=True,
                          env=env["env"], check=False)


def _run(env, *extra: str) -> subprocess.CompletedProcess[str]:
    return _recorder(env, "run", "--pr", URL, "--repo", str(env["repo"]), *extra)


def _gate(env) -> int:
    payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": MERGE},
               "session_id": "s1", "cwd": str(env["tmp"])}
    return subprocess.run([sys.executable, str(GATE)], input=json.dumps(payload), capture_output=True,
                          text=True, env=env["env"], check=False).returncode


def _record_file(env) -> Path:
    directory = env["tmp"] / "praxis" / "state" / "perf-leak-review"
    return directory / f"github.com__acme__widgets__7__{env['head']}.json"


def _diff_path(env) -> str:
    return str(_record_file(env).with_suffix(".diff"))


def test_run_writes_the_record_the_merge_gate_accepts(env):
    _reviewer_says(env, json.dumps({"repo_root": str(env["repo"]), "findings": [FINDING]}))
    assert _gate(env) == 2
    result = _run(env)
    assert result.returncode == 0, result.stderr
    assert "| P | perf-leak-review on `" + env["head"][:7] + "`: 1 candidate(s) (C1:1" in result.stdout
    assert _gate(env) == 0
    record = json.loads(_record_file(env).read_text())
    assert set(record) == {"url", "head", "diff_sha256", "recorded_at", "envelope"}
    assert record["head"] == env["head"] and record["url"] == URL


def _commit(repo: Path, message: str) -> str:
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qam", message)
    return _git(repo, "rev-parse", "HEAD").strip()


def _bare(tmp_path: Path, name: str) -> Path:
    path = tmp_path / name
    _git(tmp_path, "init", "-q", "--bare", str(path))
    return path


def _pr_head(env, head: str) -> None:
    env["head"] = head
    (env["state"] / "head").write_text(head)
    (env["state"] / "too_large").write_text("")


def test_run_diffs_its_checkout_when_github_refuses_the_diff(env, tmp_path):
    repo = env["repo"]
    origin = _bare(tmp_path, "origin.git")
    _git(repo, "remote", "add", "origin", str(origin))
    _git(repo, "push", "-q", "origin", "HEAD:refs/heads/main")
    (env["state"] / "clone_url").write_text(str(origin))
    (repo / "x.py").write_text("for i in items:\n    fetch(i)\n    store(i)\n")
    _pr_head(env, _commit(repo, "pr"))
    _reviewer_says(env, json.dumps({"repo_root": str(repo), "findings": [FINDING]}))
    result = _run(env)
    assert result.returncode == 0, result.stderr
    assert Path(_diff_path(env)).read_text() == _git(repo, "diff", f"origin/main...{env['head']}")
    assert "+    store(i)" in Path(_diff_path(env)).read_text()
    assert _gate(env) == 0


def test_local_diff_takes_the_base_from_the_pr_repository_not_origin(env, tmp_path):
    # Upstream main is B; the checkout's origin is a fork whose main F already
    # carries part of the PR; the PR head H builds on F. GitHub diffs B...H.
    repo = env["repo"]
    upstream = _bare(tmp_path, "upstream.git")
    _git(repo, "push", "-q", str(upstream), "HEAD:refs/heads/main")
    fork = _bare(tmp_path, "fork.git")
    _git(repo, "remote", "add", "origin", str(fork))
    (repo / "fork.py").write_text("cache = {}\n")
    _git(repo, "add", "fork.py")
    _commit(repo, "fork-only commit")
    _git(repo, "push", "-q", "origin", "HEAD:refs/heads/main")
    (repo / "x.py").write_text("for i in items:\n    fetch(i)\n    store(i)\n")
    _pr_head(env, _commit(repo, "pr"))
    # upstream main moves on after the checkout last saw it, so its tip is not local
    other = tmp_path / "other"
    _git(tmp_path, "clone", "-q", "--branch", "main", str(upstream), str(other))
    (other / "later.py").write_text("y = 2\n")
    _git(other, "add", "later.py")
    _commit(other, "upstream moves")
    _git(other, "push", "-q", "origin", "HEAD:refs/heads/main")
    (env["state"] / "clone_url").write_text(str(upstream))
    _reviewer_says(env, json.dumps({"repo_root": str(repo), "findings": [FINDING]}))
    result = _run(env)
    assert result.returncode == 0, result.stderr
    diff = Path(_diff_path(env)).read_text()
    assert "diff --git a/fork.py b/fork.py" in diff
    assert "later.py" not in diff and "+    store(i)" in diff
    assert _gate(env) == 0


def test_local_diff_ignores_color_and_prefix_config(env, tmp_path):
    repo = env["repo"]
    origin = _bare(tmp_path, "origin.git")
    _git(repo, "remote", "add", "origin", str(origin))
    _git(repo, "push", "-q", "origin", "HEAD:refs/heads/main")
    (env["state"] / "clone_url").write_text(str(origin))
    for key, value in (("color.ui", "always"), ("color.diff", "always"),
                       ("diff.noprefix", "true"), ("diff.mnemonicPrefix", "true")):
        _git(repo, "config", key, value)
    (repo / "x.py").write_text("for i in items:\n    fetch(i)\n    store(i)\n")
    _pr_head(env, _commit(repo, "pr"))
    # an empty envelope from a reviewer that read only the diff must still be refused
    _reviewer_says(env, json.dumps({"repo_root": str(repo), "findings": []}))
    _reviewer_read(env, _diff_path(env))
    result = _run(env)
    diff = Path(_diff_path(env)).read_text()
    assert diff.startswith("diff --git a/x.py b/x.py\n") and "\x1b[" not in diff
    assert result.returncode == 1
    assert "never opened" in result.stderr and str(repo / "x.py") in result.stderr


def test_prepare_without_a_checkout_names_in_when_github_refuses_the_diff(env):
    (env["state"] / "too_large").write_text("")
    result = _recorder(env, "prepare", "--pr", URL)
    assert result.returncode == 1
    assert "too_large" in result.stderr and "--in" in result.stderr


def test_local_diff_refuses_a_checkout_off_the_pr_head(env, tmp_path):
    repo = env["repo"]
    origin = _bare(tmp_path, "origin.git")
    _git(repo, "push", "-q", str(origin), "HEAD:refs/heads/main")
    (env["state"] / "clone_url").write_text(str(origin))
    (repo / "x.py").write_text("for i in items:\n    fetch(i)\n    store(i)\n")
    _pr_head(env, _commit(repo, "pr"))
    _git(repo, "checkout", "-q", "HEAD~1")
    result = _recorder(env, "prepare", "--pr", URL, "--in", str(repo))
    assert result.returncode == 1
    assert "not checked out at the PR head" in result.stderr


def test_other_diff_errors_do_not_fall_back_to_the_checkout(env):
    (env["state"] / "diff_error").write_text("HTTP 502: Bad Gateway\n")
    result = _recorder(env, "prepare", "--pr", URL, "--in", str(env["repo"]))
    assert result.returncode == 1
    assert "502" in result.stderr and not list((env["tmp"] / "praxis").rglob("*.diff"))


def test_run_record_matches_prepare_and_commit(env, tmp_path):
    envelope = {"repo_root": str(env["repo"]), "findings": [FINDING]}
    _reviewer_says(env, json.dumps(envelope))
    assert _run(env).returncode == 0
    by_run = json.loads(_record_file(env).read_text())
    env["env"]["PRAXIS_HOME"] = str(tmp_path / "praxis-manual")
    envelope_file = tmp_path / "envelope.json"
    envelope_file.write_text(json.dumps(envelope))
    assert _recorder(env, "prepare", "--pr", URL).returncode == 0
    assert _recorder(env, "commit", "--pr", URL, "--envelope", str(envelope_file)).returncode == 0
    manual = tmp_path / "praxis-manual" / "state" / "perf-leak-review" / _record_file(env).name
    by_commit = json.loads(manual.read_text())
    for record in (by_run, by_commit):
        del record["recorded_at"]
    assert by_run == by_commit


def test_run_invokes_hermes_with_a_prompt_file_naming_code_files_only(env):
    _reviewer_says(env, json.dumps({"repo_root": str(env["repo"]), "findings": [FINDING]}))
    assert _run(env, "--profile", "audit").returncode == 0
    argv = (env["state"] / "hermes_argv").read_text().split("\n")
    assert argv[:6] == ["-p", "audit", "chat", "-Q", "--oneshot", "--query-file"]
    prompt = (env["state"] / "prompt").read_text()
    repo = os.path.realpath(env["repo"])
    assert f"--diff {_diff_path(env)}\n--repo {repo}\n" in prompt
    assert f"1. {repo}/x.py (diff lines 1-6)" in prompt
    assert "gone.py" not in prompt.split("REQUIRED reading")[1]
    assert "README.md" not in prompt
    assert f"The diff has {len(DIFF.splitlines())} lines" in prompt


def test_fenced_envelope_with_trailing_lines_is_accepted(env):
    body = json.dumps({"repo_root": "/r", "findings": [FINDING]}, indent=2)
    _reviewer_says(env, "```json\n" + body + "\n```\nsession status: done")
    result = _run(env)
    assert result.returncode == 0, result.stderr
    assert _gate(env) == 0


@pytest.mark.parametrize("output, count", [
    ("no json here", 0),
    ('{"findings": []}\n{"findings": []}', 2),
    ('{"findings": []} {"findings": []}', 2),  # same line
])
def test_output_without_exactly_one_envelope_is_refused(env, output, count):
    _reviewer_says(env, output)
    result = _run(env)
    assert result.returncode == 1
    assert f"found {count}" in result.stderr
    assert not _record_file(env).exists()


def test_reviewer_failure_is_refused(env):
    _reviewer_says(env, json.dumps({"repo_root": "/r", "findings": [FINDING]}), rc=3)
    result = _run(env)
    assert result.returncode == 1
    assert "reviewer exited 3" in result.stderr
    assert _gate(env) == 2


def test_checkout_off_the_head_is_refused_before_the_reviewer_runs(env):
    _reviewer_says(env, json.dumps({"repo_root": "/r", "findings": [FINDING]}))
    (env["state"] / "head").write_text("b" * 40)
    result = _run(env)
    assert result.returncode == 1
    assert "not checked out at the PR head bbbbbbb" in result.stderr
    assert not (env["state"] / "hermes_argv").exists()


def test_dirty_checkout_is_refused(env):
    _reviewer_says(env, json.dumps({"repo_root": "/r", "findings": [FINDING]}))
    (env["repo"] / "x.py").write_text("changed\n")
    result = _run(env)
    assert result.returncode == 1
    assert "uncommitted changes" in result.stderr


def test_empty_envelope_from_a_reviewer_that_skipped_a_file_is_refused(env):
    _reviewer_says(env, json.dumps({"repo_root": "/r", "findings": []}))
    _reviewer_read(env, _diff_path(env))
    result = _run(env)
    assert result.returncode == 1
    assert "never opened: " + os.path.join(os.path.realpath(env["repo"]), "x.py") in result.stderr
    assert _gate(env) == 2


def test_empty_envelope_without_a_session_db_is_refused(env):
    _reviewer_says(env, json.dumps({"repo_root": "/r", "findings": []}))
    result = _run(env)
    assert result.returncode == 1
    assert "cannot be checked" in result.stderr


def test_empty_envelope_from_a_reviewer_that_read_everything_is_recorded(env):
    _reviewer_says(env, json.dumps({"repo_root": "/r", "findings": []}))
    _reviewer_read(env, _diff_path(env), str(env["repo"] / "x.py"))
    result = _run(env)
    assert result.returncode == 0, result.stderr
    assert "0 candidate(s)" in result.stdout
    assert _gate(env) == 0
    argv = (env["state"] / "hermes_argv").read_text().split("\n")
    assert argv[:3] == ["-p", "default", "chat"]


def test_named_profile_reads_that_profiles_state_db(env):
    env["db"] = env["hermes_root"] / "profiles" / "reviewer" / "state.db"
    _reviewer_says(env, json.dumps({"repo_root": "/r", "findings": []}))
    _reviewer_read(env, _diff_path(env), str(env["repo"] / "x.py"))
    result = _run(env, "--profile", "reviewer")
    assert result.returncode == 0, result.stderr
    assert (env["state"] / "hermes_argv").read_text().split("\n")[:2] == ["-p", "reviewer"]
    assert _gate(env) == 0


def test_named_profile_does_not_read_the_default_state_db(env):
    _reviewer_says(env, json.dumps({"repo_root": "/r", "findings": []}))
    _reviewer_read(env, _diff_path(env), str(env["repo"] / "x.py"))  # stored in the default db only
    result = _run(env, "--profile", "reviewer")
    assert result.returncode == 1
    assert str(env["hermes_root"] / "profiles" / "reviewer" / "state.db") in result.stderr


def test_read_file_arguments_stored_as_an_object_still_count(env):
    _reviewer_says(env, json.dumps({"repo_root": "/r", "findings": []}))
    calls: list[dict[str, object]] = [
        {"id": "c0", "function": {"name": "read_file", "arguments": "not json"}},
        {"id": "c1", "function": {"name": "read_file", "arguments": {"path": _diff_path(env)}}},
        {"id": "c2", "function": {"name": "read_file", "arguments": json.dumps({"path": str(env["repo"] / "x.py")})}},
    ]
    _store_calls(env, SESSION, calls, {"c0": _OK, "c1": _OK, "c2": _OK})
    result = _run(env)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("failure", [json.dumps({"error": "Permission denied"}), json.dumps({"success": False}), None])
def test_a_failed_read_does_not_count(env, failure):
    _reviewer_says(env, json.dumps({"repo_root": "/r", "findings": []}))
    _reviewer_read(env, _diff_path(env))
    if failure is None:  # the call was stored but its result never was
        call: dict[str, object] = {"id": "orphan", "function": {
            "name": "read_file", "arguments": json.dumps({"path": str(env["repo"] / "x.py")})}}
        _store_calls(env, SESSION, [call], {})
    else:
        _reviewer_read(env, str(env["repo"] / "x.py"), session=SESSION, result=failure)
    result = _run(env)
    assert result.returncode == 1
    assert "never opened: " + os.path.join(os.path.realpath(env["repo"]), "x.py") in result.stderr


def test_reads_before_a_context_compression_count(env):
    # Hermes continues a compressed session under a new id whose parent is the earlier segment
    _reviewer_says(env, json.dumps({"repo_root": "/r", "findings": []}))
    _reviewer_read(env, _diff_path(env), session="segment-1")
    _reviewer_read(env, str(env["repo"] / "x.py"), session=SESSION, parent="segment-1")
    result = _run(env)
    assert result.returncode == 0, result.stderr


def test_path_containing_space_b_slash_is_kept_whole(env):
    diff = "diff --git a/dir b/x.py b/dir b/x.py\n--- a/dir b/x.py\n+++ b/dir b/x.py\n@@ -0,0 +1 @@\n+y = 1\n"
    (env["state"] / "diff").write_text(diff)
    _reviewer_says(env, json.dumps({"repo_root": "/r", "findings": [FINDING]}))
    assert _run(env).returncode == 0
    repo = os.path.realpath(env["repo"])
    assert f"1. {repo}/dir b/x.py (diff lines 1-5)" in (env["state"] / "prompt").read_text()


def test_rename_target_and_binary_files_are_read_from_the_extended_header(env):
    diff = ("diff --git a/old.py b/dir b/new.py\nsimilarity index 90%\nrename from old.py\nrename to dir b/new.py\n"
            "@@ -1 +1 @@\n-x\n+y\n"
            "diff --git a/logo.webp b/logo.webp\nnew file mode 100644\nBinary files /dev/null and b/logo.webp differ\n"
            "diff --git a/font.woff2 b/font.woff2\nindex 1..2 100644\nGIT binary patch\nliteral 3\nabc\n")
    (env["state"] / "diff").write_text(diff)
    _reviewer_says(env, json.dumps({"repo_root": "/r", "findings": [FINDING]}))
    assert _run(env).returncode == 0
    required = (env["state"] / "prompt").read_text().split("REQUIRED reading")[1]
    repo = os.path.realpath(env["repo"])
    assert f"1. {repo}/dir b/new.py (diff lines 1-7)" in required
    assert "logo.webp" not in required and "font.woff2" not in required


def test_head_that_moves_during_the_review_is_not_recorded(env):
    # another prepare already left a pending marker for the newer head with the same diff
    reviewed = env["head"]
    (env["state"] / "head").write_text("b" * 40)
    assert _recorder(env, "prepare", "--pr", URL).returncode == 0
    (env["state"] / "head").write_text(reviewed)
    _reviewer_says(env, json.dumps({"repo_root": "/r", "findings": [FINDING]}))
    (env["state"] / "hermes_then_head").write_text("b" * 40)
    result = _run(env)
    assert result.returncode == 1
    assert f"moved from {reviewed[:7]} to bbbbbbb during the review" in result.stderr
    assert not _record_file(env).with_name(f"github.com__acme__widgets__7__{'b' * 40}.json").exists()


def test_quoted_diff_header_path_is_decoded(env):
    diff = ('diff --git "a/caf\\303\\251 x.py" "b/caf\\303\\251 x.py"\n'
            "--- a/x\n+++ b/x\n@@ -0,0 +1 @@\n+y = 1\n")
    (env["state"] / "diff").write_text(diff)
    _reviewer_says(env, json.dumps({"repo_root": "/r", "findings": [FINDING]}))
    assert _run(env).returncode == 0
    repo = os.path.realpath(env["repo"])
    assert f"1. {repo}/café x.py (diff lines 1-5)" in (env["state"] / "prompt").read_text()


def test_reviewed_envelope_records_a_new_head_whose_diff_is_unchanged(env, tmp_path):
    # SKILL.md *Merge gate*: a head move that leaves the diff byte-identical reuses the envelope
    _reviewer_says(env, json.dumps({"repo_root": str(env["repo"]), "findings": [FINDING]}))
    assert _run(env).returncode == 0
    reviewed = json.loads(_record_file(env).read_text())
    old_diff = _diff_path(env)
    env["head"] = "b" * 40  # a base merge that touched none of the PR's files
    (env["state"] / "head").write_text(env["head"])
    assert _gate(env) == 2
    assert _recorder(env, "prepare", "--pr", URL).returncode == 0
    assert Path(_diff_path(env)).read_bytes() == Path(old_diff).read_bytes()
    envelope_file = tmp_path / "reused.json"
    envelope_file.write_text(json.dumps(reviewed["envelope"]))
    result = _recorder(env, "commit", "--pr", URL, "--envelope", str(envelope_file))
    assert result.returncode == 0, result.stderr
    assert _gate(env) == 0


def _indexed(blobs: str, added: str = "+y = 1", mode: str = "100644") -> str:
    return (f"diff --git a/x.py b/x.py\nindex {blobs} {mode}\n"
            f"--- a/x.py\n+++ b/x.py\n@@ -0,0 +1 @@\n{added}\n")


def _prepare_then_commit(env, tmp_path, first: str, then: str) -> subprocess.CompletedProcess[str]:
    """`prepare` reads `first` from gh, `commit` reads `then` at the same head."""
    (env["state"] / "diff").write_text(first)
    (env["state"] / "diff_then").write_text(then)
    assert _recorder(env, "prepare", "--pr", URL).returncode == 0
    envelope_file = tmp_path / "envelope.json"
    envelope_file.write_text(json.dumps({"repo_root": str(env["repo"]), "findings": [FINDING]}))
    return _recorder(env, "commit", "--pr", URL, "--envelope", str(envelope_file))


def test_commit_accepts_the_same_diff_with_other_blob_abbreviations(env, tmp_path):
    # GitHub abbreviates `index` blob ids to 9 chars on one call and 8 on the next
    result = _prepare_then_commit(env, tmp_path, _indexed("1a2b3c4d5..6e7f8a9b0"), _indexed("1a2b3c4d..6e7f8a9b"))
    assert result.returncode == 0, result.stderr
    assert _gate(env) == 0


@pytest.mark.parametrize("then", [
    _indexed("1a2b3c4d..6e7f8a9b", added="+y = 2"),  # a content line changed
    _indexed("1a2b3c4d..0000000c"),  # only the blob changed, as for a binary file
    _indexed("1a2b3c4d..6e7f8a9c"),  # another blob that shares the first 7 characters
    _indexed("1a2b3c4d..6e7f8a9b", mode="100755"),  # the file mode changed
])
def test_commit_refuses_a_diff_whose_content_changed(env, tmp_path, then):
    result = _prepare_then_commit(env, tmp_path, _indexed("1a2b3c4d5..6e7f8a9b0"), then)
    assert result.returncode == 1
    assert "changed since prepare" in result.stderr
    assert _gate(env) == 2


def _added(path: str) -> str:
    return f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -0,0 +1 @@\n+y = 1\n"


_TEST_PATHS = [
    "tests/test_x.py", "pkg/tests/helpers/common.py", "test/unit.py", "Tests/AppTests.swift",
    "web/src/__tests__/b.js", "spec/models/user_spec.rb", "conftest.py", "pkg/x_test.go",
    "app/x_test.py", "web/a.test.ts", "web/a.spec.tsx", "src/FooTest.java", "src/FooTests.cs",
    "src/ATest.java", "src/aTest.java", "src/URLTests.cs", "web/Button.spec.native.ts", "pkg/x_test.integration.go",
]
# names that only contain "test" as a substring stay code the reviewer must read
_CODE_PATHS = [
    "contests/y.py", "latest.py", "attestation/check.go", "testing_utils.py", "src/Latest.java",
    "src/test_data_loader/__init__.py", "pytest_plugin.py", "app/testimonials.py", "src/Contest.java",
]


def test_test_files_are_not_required_reading(env):
    # the brief's read budget is the hunks' lifecycle sites, so reviewers skip test files and the list must too
    (env["state"] / "diff").write_text("".join(_added(p) for p in _TEST_PATHS + _CODE_PATHS))
    _reviewer_says(env, json.dumps({"repo_root": "/r", "findings": [FINDING]}))
    assert _run(env).returncode == 0
    required = (env["state"] / "prompt").read_text().split("REQUIRED reading")[1]
    repo = os.path.realpath(env["repo"])
    for path in _TEST_PATHS:
        assert f"{repo}/{path} " not in required, path
    for path in _CODE_PATHS:
        assert f"{repo}/{path} " in required, path


def test_only_test_files_changed_lists_no_required_file(env):
    (env["state"] / "diff").write_text(_added("tests/test_x.py"))
    _reviewer_says(env, json.dumps({"repo_root": "/r", "findings": []}))
    _reviewer_read(env, _diff_path(env))
    result = _run(env)
    assert result.returncode == 0, result.stderr
    assert "(none: the diff changes no code file)" in (env["state"] / "prompt").read_text()


def test_empty_envelope_from_a_reviewer_that_read_the_code_but_not_the_tests_is_recorded(env):
    (env["state"] / "diff").write_text(DIFF + _added("tests/test_x.py"))
    _reviewer_says(env, json.dumps({"repo_root": "/r", "findings": []}))
    _reviewer_read(env, _diff_path(env), str(env["repo"] / "x.py"))
    result = _run(env)
    assert result.returncode == 0, result.stderr
    assert _gate(env) == 0
