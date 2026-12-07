"""Run a check module folded into another hook's entry point (issue #1685).

A folded check is a former hook's `impl.py`, kept beside the hook that absorbed
it so its verdicts and runtime identifiers stay byte-identical. The entry point
loads it once per process and runs its `main()` on the payload it already read.
`merge-gate` predates this module and keeps its own copy of the same two steps.
"""
from __future__ import annotations

import importlib.util
import io
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import ModuleType
from typing import Callable


def load(path: Path, name: str) -> ModuleType:
    """Import the check at `path` once, cached in `sys.modules` under `name`."""
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"folded check {path.name} not loadable")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def run(main_fn: Callable[[], int], payload_raw: str, label: str) -> tuple[int, str, str]:
    """Run a check's `main()` on the payload; (exit, stdout, stderr).

    The check's own `fail_open` wrapper is peeled off: it would record a fire
    per check, and the entry point's `main()` already records one per call. A
    check that raises fails open, and `label` names it in the stderr line.
    """
    inner = getattr(main_fn, "__wrapped__", main_fn)
    out, err = io.StringIO(), io.StringIO()
    saved_stdin = sys.stdin
    sys.stdin = io.StringIO(payload_raw)
    try:
        with redirect_stdout(out), redirect_stderr(err):
            rc = inner() or 0
    except SystemExit as exc:
        rc = exc.code if isinstance(exc.code, int) else 0
    except Exception as exc:  # noqa: BLE001 - fail open, but say which check broke
        return 0, "", f"[{label}] check failed open: {type(exc).__name__}: {exc}\n"
    finally:
        sys.stdin = saved_stdin
    return rc, out.getvalue(), err.getvalue()


def replay_stdin(payload_raw: str, fn: Callable[[], int]) -> int:
    """Run `fn` with `payload_raw` as stdin, restoring the caller's stdin after."""
    saved_stdin = sys.stdin
    sys.stdin = io.StringIO(payload_raw)
    try:
        return fn()
    finally:
        sys.stdin = saved_stdin
