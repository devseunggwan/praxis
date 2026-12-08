"""cross-boundary-preflight: confirmed own-org private repos (issue #1761).

Every case runs the real hook as a subprocess. `gh` is replaced on PATH by a
stub that answers `gh repo view <selector> --json visibility,url` from a JSON
map and logs each call, so the visibility answer is set per case and the cache
and the "no network call when unset" contract can be read from the call log.
"""
from __future__ import annotations

import importlib.util
import io
import json
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
HOOK = REPO_ROOT / "hooks" / "preflight-gate" / "cross-boundary-preflight" / "impl.py"

OWN = "own-org"
PRIV = f"{OWN}/private-repo"
PRIV2 = f"{OWN}/second-private"
PUB = f"{OWN}/public-repo"
INTERNAL = f"{OWN}/internal-repo"
FOREIGN = "someone-else/tool"

FAKE_GH = r"""#!/usr/bin/env python3
import json, os, sys, time
with open(os.environ["FAKE_GH_LOG"], "a") as fh:
    fh.write(" ".join(sys.argv[1:]) + "\n")
args = sys.argv[1:]
if args[:2] != ["repo", "view"] or len(args) < 3:
    sys.exit(3)
answer = json.load(open(os.environ["FAKE_GH_MAP"])).get(args[2], "missing")
if answer == "fail":
    sys.stderr.write("GraphQL: Could not resolve to a Repository\n")
    sys.exit(1)
if answer == "sleep":
    time.sleep(30)
    sys.exit(0)
if answer == "garbage":
    print("not json")
    sys.exit(0)
if answer == "missing":
    sys.exit(1)
print(json.dumps(answer))
"""


def _vis(selector: str, visibility: str, host: str = "github.com") -> dict[str, str]:
    owner_repo = "/".join(selector.split("/")[-2:])
    return {"visibility": visibility, "url": f"https://{host}/{owner_repo}"}


DEFAULT_MAP = {
    PRIV: _vis(PRIV, "PRIVATE"),
    PRIV2: _vis(PRIV2, "PRIVATE"),
    f"github.com/{PRIV}": _vis(PRIV, "PRIVATE"),
    PUB: _vis(PUB, "PUBLIC"),
    INTERNAL: _vis(INTERNAL, "INTERNAL"),
    FOREIGN: _vis(FOREIGN, "PRIVATE"),
}


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(FAKE_GH)
    gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
    gh_map = tmp_path / "gh-map.json"
    gh_map.write_text(json.dumps(DEFAULT_MAP))
    base = {k: v for k, v in os.environ.items() if not k.startswith(("GH_", "PRAXIS_"))}
    return {
        **base,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "HOME": str(tmp_path / "home"),
        "PRAXIS_HOME": str(tmp_path / "praxis-home"),
        "FAKE_GH_LOG": str(tmp_path / "gh.log"),
        "FAKE_GH_MAP": str(gh_map),
        "PRAXIS_CROSS_BOUNDARY_OWN_ORGS": OWN,
        "PRAXIS_CROSS_BOUNDARY_VISIBILITY_CACHE_PATH": str(tmp_path / "visibility.json"),
    }


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    r = tmp_path / "checkout"
    r.mkdir()
    _git(r, "init", "-q")
    _git(r, "remote", "add", "origin", f"git@github.com:{PRIV}.git")
    return r


def set_map(env: dict[str, str], **updates: object) -> None:
    path = Path(env["FAKE_GH_MAP"])
    data = json.loads(path.read_text())
    for key, value in updates.items():
        data[key.replace("__", "/")] = value
    path.write_text(json.dumps(data))


def run(command: str, cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    payload = json.dumps({
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(cwd),
        "session_id": "test-cross-boundary-own-org",
    })
    return subprocess.run(
        [sys.executable, str(HOOK)], input=payload, capture_output=True,
        text=True, timeout=30, cwd=str(cwd), env=env,
    )


def gh_calls(env: dict[str, str]) -> list[str]:
    log = Path(env["FAKE_GH_LOG"])
    return log.read_text().splitlines() if log.exists() else []


def is_ask(r: subprocess.CompletedProcess[str]) -> bool:
    return r.returncode == 0 and '"permissionDecision": "ask"' in r.stdout


def is_silent(r: subprocess.CompletedProcess[str]) -> bool:
    return r.returncode == 0 and r.stdout == "" and r.stderr == ""


# ---------------------------------------------------------------------------
# The switch
# ---------------------------------------------------------------------------

def test_unset_asks_and_never_calls_gh(tmp_path: Path, env: dict[str, str]) -> None:
    env.pop("PRAXIS_CROSS_BOUNDARY_OWN_ORGS")
    r = run(f"gh pr comment 1 --repo {PRIV} --body-file b.md", tmp_path, env)
    assert is_ask(r)
    assert gh_calls(env) == []


def test_blank_list_is_unset(tmp_path: Path, env: dict[str, str]) -> None:
    env["PRAXIS_CROSS_BOUNDARY_OWN_ORGS"] = " , "
    r = run(f"gh pr comment 1 --repo {PRIV} --body-file b.md", tmp_path, env)
    assert is_ask(r)
    assert gh_calls(env) == []


def test_owner_list_is_trimmed_and_case_insensitive(tmp_path: Path, env: dict[str, str]) -> None:
    env["PRAXIS_CROSS_BOUNDARY_OWN_ORGS"] = " other , OWN-ORG "
    r = run(f"gh pr comment 1 --repo {PRIV} --body-file b.md", tmp_path, env)
    assert is_silent(r), r.stdout


# ---------------------------------------------------------------------------
# Visibility answers
# ---------------------------------------------------------------------------

def test_private_repo_passes_silently(tmp_path: Path, env: dict[str, str]) -> None:
    r = run(f"gh pr comment 1 --repo {PRIV} --body-file b.md", tmp_path, env)
    assert is_silent(r), r.stdout + r.stderr
    assert gh_calls(env) == [f"repo view {PRIV} --json visibility,url"]


def test_internal_repo_passes(tmp_path: Path, env: dict[str, str]) -> None:
    assert is_silent(run(f"gh issue create --repo {INTERNAL} --title t --body-file b.md", tmp_path, env))


def test_public_own_org_repo_still_asks(tmp_path: Path, env: dict[str, str]) -> None:
    r = run(f"gh pr comment 1 --repo {PUB} --body-file b.md", tmp_path, env)
    assert is_ask(r)
    assert PUB in r.stdout


def test_owner_outside_the_list_asks_without_a_lookup(tmp_path: Path, env: dict[str, str]) -> None:
    r = run(f"gh pr comment 1 --repo {FOREIGN} --body-file b.md", tmp_path, env)
    assert is_ask(r)
    assert gh_calls(env) == []


@pytest.mark.parametrize("answer", ["fail", "garbage", "missing"])
def test_gh_failure_asks(tmp_path: Path, env: dict[str, str], answer: str) -> None:
    set_map(env, **{PRIV.replace("/", "__"): answer})
    assert is_ask(run(f"gh pr comment 1 --repo {PRIV} --body-file b.md", tmp_path, env))


def test_unknown_visibility_value_asks(tmp_path: Path, env: dict[str, str]) -> None:
    set_map(env, **{PRIV.replace("/", "__"): _vis(PRIV, "SECRET")})
    assert is_ask(run(f"gh pr comment 1 --repo {PRIV} --body-file b.md", tmp_path, env))


def test_gh_timeout_asks_within_the_hook_budget(tmp_path: Path, env: dict[str, str]) -> None:
    set_map(env, **{PRIV.replace("/", "__"): "sleep"})
    start = time.monotonic()
    r = run(f"gh pr comment 1 --repo {PRIV} --body-file b.md", tmp_path, env)
    elapsed = time.monotonic() - start
    assert is_ask(r)
    assert elapsed < 5.0, elapsed  # the manifest timeout; a killed hook would pass


def test_url_on_another_host_asks(tmp_path: Path, env: dict[str, str]) -> None:
    set_map(env, **{PRIV.replace("/", "__"): _vis(PRIV, "PRIVATE", host="ghe.example.com")})
    assert is_ask(run(f"gh pr comment 1 --repo {PRIV} --body-file b.md", tmp_path, env))


def test_renamed_repo_url_asks(tmp_path: Path, env: dict[str, str]) -> None:
    set_map(env, **{PRIV.replace("/", "__"): {"visibility": "PRIVATE", "url": f"https://github.com/{OWN}/renamed"}})
    assert is_ask(run(f"gh pr comment 1 --repo {PRIV} --body-file b.md", tmp_path, env))


# ---------------------------------------------------------------------------
# Target forms and hosts
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("form", [
    f"--repo {PRIV}", f"-R {PRIV}", f"--repo={PRIV}", f"-R{PRIV}",
    f"--repo github.com/{PRIV}", f"--repo https://github.com/{PRIV}",
])
def test_repo_flag_forms_pass(tmp_path: Path, env: dict[str, str], form: str) -> None:
    r = run(f"gh pr comment 1 {form} --body-file b.md", tmp_path, env)
    assert is_silent(r), (form, r.stdout)


def test_enterprise_host_in_repo_flag_asks(tmp_path: Path, env: dict[str, str]) -> None:
    r = run(f"gh pr comment 1 --repo ghe.example.com/{PRIV} --body-file b.md", tmp_path, env)
    assert is_ask(r)
    assert gh_calls(env) == []


def test_gh_host_in_command_asks(tmp_path: Path, env: dict[str, str]) -> None:
    for cmd in (
        f"GH_HOST=ghe.example.com gh pr comment 1 --repo {PRIV} --body-file b.md",
        f"export GH_HOST=ghe.example.com; gh pr comment 1 --repo {PRIV} --body-file b.md",
    ):
        assert is_ask(run(cmd, tmp_path, env)), cmd


def test_ambient_gh_host_is_read_through_the_url(tmp_path: Path, env: dict[str, str]) -> None:
    # gh resolves a bare selector against GH_HOST; the stub answers as that host
    # would, and the hook must not take an enterprise answer as github.com.
    env["GH_HOST"] = "ghe.example.com"
    set_map(env, **{PRIV.replace("/", "__"): _vis(PRIV, "PRIVATE", host="ghe.example.com")})
    assert is_ask(run(f"gh pr comment 1 --repo {PRIV} --body-file b.md", tmp_path, env))


def test_positional_url_overrides_repo_flag_and_asks(tmp_path: Path, env: dict[str, str]) -> None:
    r = run(
        f"gh pr comment https://github.com/{FOREIGN}/pull/1 --repo {PRIV} --body-file b.md",
        tmp_path, env,
    )
    assert is_ask(r)


# ---------------------------------------------------------------------------
# Several writes in one call
# ---------------------------------------------------------------------------

def test_two_private_targets_pass(tmp_path: Path, env: dict[str, str]) -> None:
    r = run(
        f"gh pr comment 1 --repo {PRIV} --body-file a.md && gh issue comment 2 --repo {PRIV2} --body-file b.md",
        tmp_path, env,
    )
    assert is_silent(r), r.stdout


def test_one_foreign_target_among_two_asks_and_names_it(tmp_path: Path, env: dict[str, str]) -> None:
    r = run(
        f"gh pr comment 1 --repo {PRIV} --body-file a.md; gh pr comment 2 --repo {PUB} --body-file b.md",
        tmp_path, env,
    )
    assert is_ask(r)
    assert f"--repo {PUB}" in r.stdout


def test_too_many_targets_ask(tmp_path: Path, env: dict[str, str]) -> None:
    repos = [f"{OWN}/r{i}" for i in range(4)]
    set_map(env, **{r.replace("/", "__"): _vis(r, "PRIVATE") for r in repos})
    cmd = " && ".join(f"gh pr comment 1 --repo {r} --body-file b.md" for r in repos)
    assert is_ask(run(cmd, tmp_path, env))


def test_heredoc_hard_block_is_unchanged(tmp_path: Path, env: dict[str, str]) -> None:
    r = run(f"gh issue create --repo {PRIV} --title t --body-file - <<EOF\nx\nEOF", tmp_path, env)
    assert r.returncode == 2


def test_heredoc_in_a_later_segment_blocks(tmp_path: Path, env: dict[str, str]) -> None:
    # Unset, the first write asks and returns before the heredoc segment is
    # read. Set, every segment is read, so the later heredoc is blocked.
    r = run(
        f"gh pr comment 1 --repo {PRIV} --body-file a.md; gh issue create --repo {PRIV} --title t <<EOF\nx\nEOF",
        tmp_path, env,
    )
    assert r.returncode == 2


def test_ack_marker_still_silences_without_a_lookup(tmp_path: Path, env: dict[str, str]) -> None:
    r = run(f"gh pr comment 1 --repo {PUB} --body-file b.md  # cross-boundary:ack", tmp_path, env)
    assert is_silent(r)
    assert gh_calls(env) == []


# ---------------------------------------------------------------------------
# gh api
# ---------------------------------------------------------------------------

def test_api_literal_endpoint_passes(tmp_path: Path, env: dict[str, str]) -> None:
    r = run(f"gh api repos/{PRIV}/issues/1/comments -F body=@b.md --jq .html_url", tmp_path, env)
    assert is_silent(r), r.stdout


def test_api_hostname_asks(tmp_path: Path, env: dict[str, str]) -> None:
    r = run(
        f"gh api --hostname ghe.example.com repos/{PRIV}/issues/1/comments -F body=@b.md",
        tmp_path, env,
    )
    assert is_ask(r)


def test_api_placeholder_is_repo_less_and_asks(checkout: Path, env: dict[str, str]) -> None:
    r = run("gh api 'repos/{owner}/{repo}/issues/1/comments' -F body=@b.md", checkout, env)
    assert is_ask(r)
    assert gh_calls(env) == []


def test_api_dynamic_endpoint_asks(tmp_path: Path, env: dict[str, str]) -> None:
    assert is_ask(run('gh api "$ENDPOINT" -X POST -F body=@b.md', tmp_path, env))


# ---------------------------------------------------------------------------
# Repo-less writes are never released: gh and the hook can read the
# checkout's git config differently, and the command can rewrite it first.
# ---------------------------------------------------------------------------

def test_repo_less_write_in_private_checkout_asks(checkout: Path, env: dict[str, str]) -> None:
    r = run("gh pr comment 1 --body-file b.md", checkout, env)
    assert is_ask(r)
    assert "a repo-less write is never cleared" in r.stdout
    assert gh_calls(env) == []


def test_two_urls_on_origin_asks(tmp_path: Path, env: dict[str, str]) -> None:
    # gh writes to the first URL (`git remote -v` fetch line); the hook's
    # config read keeps the last one.
    r = tmp_path / "two-urls"
    r.mkdir()
    _git(r, "init", "-q")
    _git(r, "remote", "add", "origin", f"git@github.com:{PUB}.git")
    _git(r, "remote", "set-url", "--add", "origin", f"git@github.com:{PRIV}.git")
    assert is_ask(run("gh issue create --title t --body-file b.md", r, env))


def test_included_upstream_asks(tmp_path: Path, checkout: Path, env: dict[str, str]) -> None:
    inc = tmp_path / "inc.cfg"
    inc.write_text(f'[remote "upstream"]\n\turl = git@github.com:{PUB}.git\n')
    _git(checkout, "config", "--local", "include.path", str(inc))
    assert is_ask(run("gh issue create --title t --body-file b.md", checkout, env))


def test_repo_less_write_on_enterprise_remote_asks(tmp_path: Path, env: dict[str, str]) -> None:
    r = tmp_path / "ghe"
    r.mkdir()
    _git(r, "init", "-q")
    _git(r, "remote", "add", "origin", f"git@github.example.com:{PRIV}.git")
    assert is_ask(run("gh pr comment 1 --body-file b.md", r, env))


def test_remote_change_before_repo_less_write_asks(checkout: Path, env: dict[str, str]) -> None:
    cmd = f"git remote set-url origin https://github.com/{PUB}.git && gh pr comment 1 --body-file b.md"
    assert is_ask(run(cmd, checkout, env))


def test_unresolved_target_asks(tmp_path: Path, checkout: Path, env: dict[str, str]) -> None:
    assert is_ask(run('cd "$DIR" && gh pr comment 1 --body-file b.md', checkout, env))
    assert is_ask(run("gh pr comment 1 --body-file b.md", checkout, {**env, "GH_REPO": "::junk::"}))


def test_ambient_gh_repo_target_asks(checkout: Path, env: dict[str, str]) -> None:
    assert is_ask(run("gh pr comment 1 --body-file b.md", checkout, {**env, "GH_REPO": PRIV2}))


# ---------------------------------------------------------------------------
# Call shape: only calls nothing can redirect after the lookup
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("cmd", [
    f"cd sub && gh pr create --repo {PRIV} --title t --body-file b.md",
    f"gh pr comment 1 --repo {PRIV} --body-file b.md 2>&1 | tail -1",
    f"gh pr edit 3 --repo {PRIV} --add-reviewer someone >/dev/null && gh pr view 3 --repo {PRIV} --json reviewRequests --jq '[.reviewRequests[].login]|join(\",\")'",
    f"git -C sub grep -n foo -- lib; gh pr create --repo {PRIV} --title t --body-file b.md",
    f"gh api -X POST repos/{PRIV}/pulls/5/reviews --input r.json --jq '\"\\(.state) \\(.html_url)\"'",
    f"gh pr comment 1 --repo {PRIV} --body \"see https://example.com/x; done\"",
])
def test_allowed_shapes_pass(tmp_path: Path, env: dict[str, str], cmd: str) -> None:
    (tmp_path / "sub").mkdir(exist_ok=True)
    r = run(cmd, tmp_path, env)
    assert is_silent(r), (cmd, r.stdout)


@pytest.mark.parametrize("cmd", [
    f"gh pr comment 1 --repo {PRIV} --body \"$(cat b.md)\"",
    f"gh pr comment 1 --repo {PRIV} --body `cat b.md`",
    f"gh pr comment 1 --repo {PRIV} --body-file <(cat b.md)",
    f"gh pr comment 1 --repo {PRIV} --body-file b.md \\; echo hi",
    f"gh pr comment 1 --repo {PRIV} --body-file a.md; timeout 10 gh pr comment 2 --repo {PUB} --body-file b.md",
    f"env gh pr comment 1 --repo {PRIV} --body-file b.md",
    f"GH_CONFIG_DIR=/x gh pr comment 1 --repo {PRIV} --body-file b.md",
    f"(gh pr comment 1 --repo {PRIV} --body-file b.md)",
    f"{{ gh pr comment 1 --repo {PRIV} --body-file b.md; }}",
    f"for i in 1 2; do gh pr comment $i --repo {PRIV} --body-file b.md; done",
    f"python3 post.py && gh pr comment 1 --repo {PRIV} --body-file b.md",
    f"gh auth switch && gh pr comment 1 --repo {PRIV} --body-file b.md",
    f"gh repo set-default {PUB} && gh pr comment 1 --repo {PRIV} --body-file b.md",
    f"gh my-extension x; gh pr comment 1 --repo {PRIV} --body-file b.md",
    f"git -c alias.x='!sh' x; gh pr comment 1 --repo {PRIV} --body-file b.md",
    f"X=1; gh pr comment 1 --repo {PRIV} --body-file b.md",
    f"gh pr comment 1 --repo {PRIV} --body-file b.md | xargs gh pr comment 2 --repo {PUB} --body",
    f"gh pr comment 1 --repo {PRIV} --body-file b.md &> out.txt",
    # Round-1 review shapes (issue #1761 PR): each was a false release.
    f"gh issue create --repo {PRIV} --repo {PUB} --title t --body-file b.md",
    f"gh issue comment 1 -R {PRIV} --repo={PUB} --body-file b.md",
    f"gh pr comment 1 -R{PRIV} -R {PUB} --body-file b.md",
    f"echo $'\\'' $(gh repo edit {PRIV} --visibility public) \\' ; gh issue create --repo {PRIV} --title t --body-file b.md",
    f"echo $\"x\" ; gh issue create --repo {PRIV} --title t --body-file b.md",
    f"uniq evil.cfg out.cfg && gh issue create --repo {PRIV} --title t --body-file b.md",
    f"printf -vGH_HOST %s ghe.example.com; gh issue create --repo {PRIV} --title t --body-file b.md",
    f"gh repo edit {PRIV} --visibility public --accept-visibility-change-consequences && gh issue create --repo {PRIV} --title t --body-file b.md",
    f"gh api -X PATCH repos/{PRIV} -F private=false && gh issue create --repo {PRIV} --title t --body-file b.md",
    f"gh pr merge 2 --repo {PUB} --squash && gh pr comment 1 --repo {PRIV} --body-file b.md",
    f"./gh issue create --repo {PRIV} --title t --body-file b.md",
    f"git -C sub config remote.origin.url x && gh pr comment 1 --repo {PRIV} --body-file b.md",
    f"gh status; gh pr comment 1 --repo {PRIV} --body-file b.md",
    f"gh pr comment 1 --repo {PRIV} --body-file b.md # it's\ngh pr comment 2 --repo {PUB} --body-file b.md",
    f"gh pr comment 1 --repo {PRIV} --body-file b.md\ngh repo edit {PRIV} --visibility public",
    f"gh pr comment 1 --repo {PRIV} --body \"open",
])
def test_rejected_shapes_ask(tmp_path: Path, env: dict[str, str], cmd: str) -> None:
    r = run(cmd, tmp_path, env)
    assert is_ask(r), (cmd, r.returncode, r.stdout, r.stderr)


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------

def test_answer_is_cached_within_ttl(tmp_path: Path, env: dict[str, str]) -> None:
    cmd = f"gh pr comment 1 --repo {PRIV} --body-file b.md"
    assert is_silent(run(cmd, tmp_path, env))
    assert is_silent(run(cmd, tmp_path, env))
    assert len(gh_calls(env)) == 1


@pytest.mark.parametrize("age", [10_000, -10_000])
def test_expired_or_future_cache_entry_is_ignored(tmp_path: Path, env: dict[str, str], age: int) -> None:
    cache = Path(env["PRAXIS_CROSS_BOUNDARY_VISIBILITY_CACHE_PATH"])
    key = f"{PRIV}|"
    cache.write_text(json.dumps({key: {**_vis(PRIV, "PRIVATE"), "ts": time.time() - age}}))
    set_map(env, **{PRIV.replace("/", "__"): _vis(PRIV, "PUBLIC")})
    assert is_ask(run(f"gh pr comment 1 --repo {PRIV} --body-file b.md", tmp_path, env))
    assert len(gh_calls(env)) == 1


def test_cache_is_keyed_on_ambient_gh_host(tmp_path: Path, env: dict[str, str]) -> None:
    cmd = f"gh pr comment 1 --repo {PRIV} --body-file b.md"
    assert is_silent(run(cmd, tmp_path, env))
    set_map(env, **{PRIV.replace("/", "__"): _vis(PRIV, "PRIVATE", host="ghe.example.com")})
    assert is_ask(run(cmd, tmp_path, {**env, "GH_HOST": "ghe.example.com"}))
    assert len(gh_calls(env)) == 2


# ---------------------------------------------------------------------------
# Every failure in the release decision asks (the hook is @fail_open)
# ---------------------------------------------------------------------------

def test_exception_in_release_decision_asks(
    tmp_path: Path, env: dict[str, str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    spec = importlib.util.spec_from_file_location("cb_impl_own_org", HOOK)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    def boom(*_a: object, **_k: object) -> object:
        raise RuntimeError("boom")

    monkeypatch.setattr(mod, "_probe_visibility", boom)
    for key in ("PRAXIS_CROSS_BOUNDARY_OWN_ORGS", "PRAXIS_CROSS_BOUNDARY_VISIBILITY_CACHE_PATH"):
        monkeypatch.setenv(key, env[key])
    payload = {"tool_name": "Bash", "tool_input": {"command": f"gh pr comment 1 --repo {PRIV} --body-file b.md"}, "cwd": str(tmp_path)}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    assert mod.main() == 0
    assert '"permissionDecision": "ask"' in capsys.readouterr().out
