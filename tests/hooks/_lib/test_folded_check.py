"""Contract tests for `hooks/_lib/_folded_check.py` (issue #1685).

Run: python3 -m pytest tests/hooks/_lib/test_folded_check.py -q
"""
from __future__ import annotations

import functools
import io
import json
import sys
from pathlib import Path

import pytest

LIB_DIR = Path(__file__).resolve().parents[3] / "hooks" / "_lib"
sys.path.insert(0, str(LIB_DIR))

import _folded_check  # type: ignore[import-not-found]  # noqa: E402


def _wrapped(fn):
    """Stand-in for `fail_open`: a wrapper that must not run inside `run`."""
    calls = []

    @functools.wraps(fn)
    def wrapper():
        calls.append("wrapper")
        return fn()

    wrapper.calls = calls  # type: ignore[attr-defined]
    return wrapper


def test_load_imports_once_and_caches(tmp_path):
    check = tmp_path / "check.py"
    check.write_text("LOADS = []\nLOADS.append(1)\n")
    first = _folded_check.load(check, "_praxis_test_folded_check_cache")
    second = _folded_check.load(check, "_praxis_test_folded_check_cache")
    try:
        assert first is second
        assert first.LOADS == [1]
    finally:
        del sys.modules["_praxis_test_folded_check_cache"]


def test_run_feeds_the_payload_and_captures_the_result():
    def main():
        payload = json.loads(sys.stdin.read())
        sys.stdout.write("out:" + payload["k"])
        sys.stderr.write("err")
        return 2

    rc, out, err = _folded_check.run(main, json.dumps({"k": "v"}), "x")
    assert (rc, out, err) == (2, "out:v", "err")


def test_run_peels_the_fail_open_wrapper():
    wrapper = _wrapped(lambda: 0)
    _folded_check.run(wrapper, "{}", "x")
    assert wrapper.calls == []


def test_run_reads_a_system_exit_code():
    def main():
        raise SystemExit(2)

    assert _folded_check.run(main, "{}", "x")[0] == 2


def test_a_raising_check_fails_open_and_names_itself():
    def main():
        raise ValueError("boom")

    rc, out, err = _folded_check.run(main, "{}", "my-hook check")
    assert (rc, out) == (0, "")
    assert err == "[my-hook check] check failed open: ValueError: boom\n"


@pytest.mark.parametrize("fn", ["run", "replay_stdin"])
def test_the_callers_stdin_is_restored(monkeypatch, fn):
    original = io.StringIO("caller")
    monkeypatch.setattr(sys, "stdin", original)

    def main():
        assert sys.stdin.read() == "payload"
        return 0

    if fn == "run":
        _folded_check.run(main, "payload", "x")
    else:
        assert _folded_check.replay_stdin("payload", main) == 0
    assert sys.stdin is original
