#!/usr/bin/env bash
# One run of the evidence a merge-gate decision change needs, on the
# worktree's committed HEAD: the CI entry point, the corpus replay against
# origin/main, and (optional) one recorded session replayed on main and on the
# branch.
#
# Usage:
#   scripts/verify-gate-change.sh [--no-tests] <worktree> <out-dir> [<copied-session.jsonl> <main-checkout>]
#
# Run it in the background and do not edit the worktree until it prints
# `done <sha>`: a run that reads files you change mid-way measured mixed code.
# Every log starts with the short SHA it measured, so a later commit shows.
# It calls `bash scripts/run-tests.sh` and `python3`; without a virtualenv,
# wrap the whole call in `uv run --no-project --with pytest ...` with the
# versions pinned in .github/workflows/ci.yml. --no-tests skips run-tests.sh.
# The replay is merge-gate only; another gate needs its own replay
# (docs/hook-development.md section 6).
set -u

usage() { sed -n '2,17p' "$0" | sed 's/^# \{0,1\}//'; }

RUN_TESTS=1
while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --no-tests) RUN_TESTS=0; shift ;;
    --) shift; break ;;
    -*) echo "error: unknown option $1" >&2; usage >&2; exit 2 ;;
    *) break ;;
  esac
done
if [ $# -ne 2 ] && [ $# -ne 4 ]; then
  usage >&2
  exit 2
fi
W="$1"; OUT="$2"; SESSION="${3:-}"; MAIN="${4:-}"
if ! git -C "$W" rev-parse --git-dir >/dev/null 2>&1; then
  echo "error: $W is not a git worktree" >&2
  exit 2
fi
if [ -n "$SESSION" ] && [ ! -f "$SESSION" ]; then
  echo "error: no session transcript at $SESSION" >&2
  exit 2
fi
mkdir -p "$OUT" || exit 2
OUT="$(cd "$OUT" && pwd)"
if [ -n "$MAIN" ]; then
  MAIN="$(cd "$MAIN" && pwd)" || { echo "error: no main checkout at $4" >&2; exit 2; }
fi
if [ -n "$SESSION" ]; then
  SESSION="$(cd "$(dirname "$SESSION")" && pwd)/$(basename "$SESSION")"
fi
cd "$W" || exit 2
sha=$(git rev-parse --short HEAD)
if [ -n "$(git status --porcelain -- hooks tests scripts)" ]; then
  echo "WARN: uncommitted hooks/tests/scripts changes" > "$OUT/warn.log"
fi
if [ "$RUN_TESTS" = 1 ]; then
  { echo "$sha"; bash scripts/run-tests.sh; echo "run-tests rc=$?"; } > "$OUT/run-tests.log" 2>&1
fi
{ echo "$sha"; python3 scripts/replay-merge-gate-corpus.py .; echo "replay rc=$?"; } > "$OUT/replay.log" 2>&1
if [ -n "$SESSION" ] && [ -n "$MAIN" ]; then
  # session-main.log measures the gate in $MAIN, so it starts with $MAIN's SHA.
  main_sha=$(git -C "$MAIN" rev-parse --short HEAD 2>/dev/null || echo "unknown")
  { echo "$main_sha"; echo "branch $sha"; python3 scripts/replay-session-merges.py "$MAIN" "$SESSION"; } > "$OUT/session-main.log" 2>&1
  { echo "$sha"; python3 scripts/replay-session-merges.py . "$SESSION"; } > "$OUT/session-branch.log" 2>&1
fi
echo "done $sha"
