"""Rewrite arm of the gh flag check (formerly gh-flag-verify) — issue #1334.

Drives the check through cli-flag-incompat-advisory's entry point, which runs
it since #1685. The deny behaviour itself is covered by the sibling shell
test; this file covers only what the arm adds, the input surface it has to
survive, and the host scope the merge kept:

  fires         exactly one allowed long flag one edit away, and the offending
                token carried a value (inline or as the next word)
  must NOT fire two or more candidates one edit away
                no candidate at all
                a short flag (every single letter is one edit from every other)
                a value-taking replacement with no value supplied, and a
                value-less replacement handed the offender's value
                a compound command
                a command carrying a line continuation
  arm switch    unset / "0" / "1"
  host scope    the check runs standalone and on claude / codex, not elsewhere
"""
from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
HOOK_DIR = REPO_ROOT / "hooks" / "advisory-nudge" / "cli-flag-incompat-advisory"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


hook = _load("cli_flag_incompat_advisory", HOOK_DIR / "impl.py")
check = _load("cli_flag_incompat_advisory_gh_flags", HOOK_DIR / "gh_flags.py")

ENV = "PRAXIS_GH_FLAG_VERIFY_REWRITE"


def _run(monkeypatch, capsys, command: str, arm: str | None = "1"):
    payload = {
        "tool_name": "Bash",
        "tool_input": {"command": command, "description": "d"},
    }
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    if arm is None:
        monkeypatch.delenv(ENV, raising=False)
    else:
        monkeypatch.setenv(ENV, arm)
    rc = hook.main()
    return rc, json.loads(capsys.readouterr().out or "{}")


def _hso(out: dict) -> dict:
    return out["hookSpecificOutput"]


# --- the arm fires -----------------------------------------------------------

def test_a_unique_near_miss_with_a_value_is_corrected(monkeypatch, capsys):
    rc, out = _run(monkeypatch, capsys, "gh pr list --stat open")
    assert rc == 0
    assert _hso(out)["updatedInput"]["command"] == "gh pr list --state open"


def test_an_inline_value_is_carried_through(monkeypatch, capsys):
    _, out = _run(monkeypatch, capsys, "gh pr list --stat=open")
    assert _hso(out)["updatedInput"]["command"] == "gh pr list --state=open"


def test_the_correction_keeps_the_other_tool_input_fields(monkeypatch, capsys):
    _, out = _run(monkeypatch, capsys, "gh pr list --stat open")
    assert _hso(out)["updatedInput"]["description"] == "d"


def test_the_context_names_both_flags_and_both_commands(monkeypatch, capsys):
    _, out = _run(monkeypatch, capsys, "gh pr list --stat open")
    context = _hso(out)["additionalContext"]
    assert "--stat" in context and "--state" in context
    assert "gh pr list --stat open" in context
    assert "gh pr list --state open" in context


def test_the_corrected_command_no_longer_denies(monkeypatch, capsys):
    _, out = _run(monkeypatch, capsys, "gh pr list --stat open")
    fixed = _hso(out)["updatedInput"]["command"]
    assert _run(monkeypatch, capsys, fixed) == (0, {})


# --- the arm stays off -------------------------------------------------------

@pytest.mark.parametrize("arm", [None, "0", "", "true", "11"])
def test_the_arm_is_opt_in(monkeypatch, capsys, arm):
    rc, out = _run(monkeypatch, capsys, "gh pr list --stat open", arm=arm)
    assert rc == 2
    assert _hso(out)["permissionDecision"] == "deny"


def test_a_value_taking_flag_with_no_value_still_denies(monkeypatch, capsys):
    # `gh pr list --state` is itself rejected by gh, so swapping the name
    # trades one error for another rather than correcting anything.
    rc, out = _run(monkeypatch, capsys, "gh pr list --stat")
    assert rc == 2
    assert _hso(out)["permissionDecision"] == "deny"


@pytest.mark.parametrize("command", [
    "gh pr list --wed open",
    "gh pr list --wed=open",
])
def test_a_value_less_replacement_given_a_value_still_denies(
    monkeypatch, capsys, command
):
    # `--web` takes no value, so inheriting the offender's would leave `open`
    # as a positional gh does not accept.
    rc, out = _run(monkeypatch, capsys, command)
    assert rc == 2
    assert _hso(out)["permissionDecision"] == "deny"


def test_a_value_less_replacement_with_no_value_is_corrected(monkeypatch, capsys):
    # The mirror of the case above: the arity matches, so the swap is clean.
    _, out = _run(monkeypatch, capsys, "gh pr list --wed")
    assert _hso(out)["updatedInput"]["command"] == "gh pr list --web"


def test_a_flag_with_no_near_miss_still_denies(monkeypatch, capsys):
    rc, out = _run(monkeypatch, capsys, "gh pr list --zzzzzz value")
    assert rc == 2
    assert _hso(out)["permissionDecision"] == "deny"


def test_a_compound_command_still_denies(monkeypatch, capsys):
    rc, out = _run(monkeypatch, capsys, "gh pr list --stat open && echo done")
    assert rc == 2
    assert _hso(out)["permissionDecision"] == "deny"


def test_a_line_continuation_still_denies(monkeypatch, capsys):
    rc, out = _run(monkeypatch, capsys, "gh pr list \\\n--stat open")
    assert rc == 2
    assert _hso(out)["permissionDecision"] == "deny"


def test_a_valid_command_is_untouched(monkeypatch, capsys):
    assert _run(monkeypatch, capsys, "gh pr list --state open") == (0, {})


# --- host scope kept from gh-flag-verify's `hosts` ---------------------------

@pytest.mark.parametrize("host", ["claude", "codex"])
def test_the_gh_check_runs_on_the_hosts_gh_flag_verify_had(monkeypatch, capsys, host):
    monkeypatch.setattr(hook, "member_host", lambda: host)
    rc, out = _run(monkeypatch, capsys, "gh issue list --base main", arm=None)
    assert rc == 2
    assert _hso(out)["permissionDecision"] == "deny"


@pytest.mark.parametrize("host", ["hermes", "cursor"])
def test_the_gh_check_does_not_run_on_other_hosts(monkeypatch, capsys, host):
    monkeypatch.setattr(hook, "member_host", lambda: host)
    assert _run(monkeypatch, capsys, "gh issue list --base main", arm=None) == (0, {})


def test_the_advisory_checks_still_run_after_a_silent_gh_check(monkeypatch, capsys):
    """stdin is consumed once and replayed to the advisory checks."""
    payload = {"tool_name": "Bash",
               "tool_input": {"command": "kubectl --use-protocol-buffers get pods"}}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    assert hook.main() == 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "[cli-flag-incompat-advisory] kubectl deprecated flag" in captured.err


# --- unique_near_miss --------------------------------------------------------

def test_two_candidates_one_edit_away_produce_no_correction():
    allowed = {"--state": True, "--stats": True}
    assert check.unique_near_miss("--stat", allowed, True) is None


def test_one_candidate_one_edit_away_produces_it():
    allowed = {"--state": True, "--limit": True}
    assert check.unique_near_miss("--stat", allowed, True) == "--state"


def test_a_short_flag_never_produces_a_correction():
    # `-b` sits one edit from every other single letter, so uniqueness here
    # says nothing about what was meant.
    assert check.unique_near_miss("-b", {"-B": False, "--base": True}, True) is None


@pytest.mark.parametrize("offender", ["--sta", "--staaate", "--limit"])
def test_a_flag_more_than_one_edit_away_is_not_a_near_miss(offender):
    assert check.unique_near_miss(offender, {"--state": True}, True) is None


@pytest.mark.parametrize("a,b,expected", [
    ("--stat", "--state", True),    # insertion
    ("--statee", "--state", True),  # deletion
    ("--stete", "--state", True),   # substitution
    ("--state", "--state", False),  # identical is zero edits, not one
    ("--st", "--state", False),     # two insertions
])
def test_edit_distance_1(a, b, expected):
    assert check._edit_distance_1(a, b) is expected
