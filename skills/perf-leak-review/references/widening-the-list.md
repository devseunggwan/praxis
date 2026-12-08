# Widening the closed list

The six classes are pinned in several places, and CI, the anchor row and the
live eval disagree with the brief when one of them is missed. Adding a class
is one change that touches all of them.

## Every pinned copy

| File | What to change |
| ---- | -------------- |
| `references/reviewer-brief.md` | the class definition and signal, the spelled-out class count, and the class's absence check in the read budget |
| `validate_findings.py` | `DEFECT_CLASSES` and its `C1..Cn` messages |
| `record_review.py` | `_CLASSES`, a separate tuple that feeds the anchor-row counts |
| `SKILL.md` | the class table, the class count in `description`, the Overview and *The closed list*, the Step 4/5 wording, the summary line, *Error Handling*, *Limitations* |
| `references/repo-wide-sweep.md` | the hotspot list and the summary line |
| `AGENTS.md`, `docs/skills.md` | the class count in the skill row; re-pad the `AGENTS.md` row to the column width (markdownlint MD060) |
| `tests/test_perf_leak_review_fixtures.py` | the fixture inventory and the planted-class list |
| `tests/test_perf_leak_review_validator.py` | the out-of-list probe: move it to the next unused number, since the old probe is now a valid class |
| `tests/hooks/preflight-gate/test_merge_gate_perfleak.py` | the anchor-row string |

Grep for the current last class and the spelled-out count to find them, for
example with C6 last:

```bash
git grep -nE 'C1\.\.C6|"C6"|C6:' -- skills/perf-leak-review tests/fixtures/perf-leak-review 'tests/test_perf_leak_review_*' tests/hooks/preflight-gate AGENTS.md docs
git grep -niw six -- skills/perf-leak-review AGENTS.md docs/skills.md
```

## The fixture pair

Add the new class as two fixtures that share one byte-identical
`change.diff`: the planted half, and a clean half whose bound sits in a file
the diff never touches, so a reviewer that reads only the diff fails the pair.
Keep the brief free of identifiers the fixtures declare; the shape test
rejects a leak.

## Wording the class

Settle a requested class whose name has two readings with the user before
drafting it ("context pollution" can mean model prompt growth or unreset
`contextvars` / thread-local state).

Word the absence check per path: a bound clears only the calls whose path
applies it (a window behind a flag, or on one call site, leaves the others
open). Never write "a reachable bound" or "every call sends all of it"; both
let a partial bound clear the whole finding.

## The live eval

CI never runs a reviewer, so recall and the clean controls are measured live
before the PR anchor:

1. `scripts/perf-leak-review-eval.sh prepare <fixture> <results>/<name>` for
   every fixture, not only the new pair.
2. One read-only reviewer per fixture, dispatched in one batch; write each
   envelope to `<results>/<name>/envelope.json`.
3. `scripts/perf-leak-review-eval.sh score <results>/<name>` for each.

The bar: every planted class is recalled, and every clean control draws 0
findings with the tree porcelain-clean. Before counting a clean half's empty
envelope as a pass, check that its reviewer opened the bounding file. Any
later edit to the brief, a review-round wording fix included, re-runs the
whole eval on the new head, since every fixture's result depends on the brief
text.
