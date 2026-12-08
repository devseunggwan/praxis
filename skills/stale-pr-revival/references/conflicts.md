# Step 5: Resolve conflicts by integrating, not by picking a side

Full procedure for the matching step of [`SKILL.md`](../SKILL.md).

- **The base often grew its own workaround for the same defect** while the PR
  waited. Make it build on the PR's abstraction (change its base class, keep
  its extra checks) instead of shipping two mechanisms for one problem.
- **Rewrite tests whose premise the PR changes.** A test that relied on the
  old fall-through path now has to drive the new event sequence.
- **Taking the base side of a file and re-applying the PR's small additions**
  (`git -C <worktree> checkout --theirs <file>`, then re-add) is usually cleaner than
  hand-merging hunks — and it drops the PR's unrelated formatting churn,
  which reviewers tend to flag. `--theirs` replaces the whole file, including
  the PR's non-conflicting hunks in it, so first list what the PR changed
  there (`git -C <worktree> diff $(git -C <worktree> merge-base HEAD <base-remote>/<base>) HEAD -- <file>`)
  and confirm each hunk is moot or re-applied.
- **Re-read the reviewer's merge-order advice against the current base.** A
  review that said "only file X conflicts" was measured against an older base;
  more commits may have landed since. Run `git -C <worktree> merge-tree --write-tree
  --name-only <base-remote>/<base> HEAD` again and work from that list.
- **When the base refactored the code the PR fixes**, the PR's hunk no longer
  has a home: take the base side, find where the logic lives now
  (`git -C <worktree> log <old-base>..<base-remote>/<base> -- <file>`, grep
  the raised symbol), and re-apply the fix there — keeping the old hunk
  resurrects code the refactor deleted. Re-check the blast radius at the new
  location: a new shared helper can have more callers than the old site.

- **Hunt semantic conflicts the text merge cannot show.** When the PR removes
  or renames a parameter, symbol, or default, callers that landed on the base
  while it waited still use the old shape and merge cleanly into a broken tree.
  `git -C <worktree> grep -n <removed symbol>` on the merged tree, and run the repository's
  import/load test (e.g. DagBag import errors) before committing; fold the
  caller fixes into the merge commit so every commit stays buildable.
  The reverse case matters as much: when the **base deleted** a function the
  PR modified or ported, take the base side and also grep the merged tree for
  that function, because the PR may have moved its tests to a non-conflicting
  file that still imports it. When the base retired that behaviour, delete
  those tests in the merge commit and drop the matching row from the PR body
  and anchor; when the base moved it to another implementation, rewire the
  tests to that implementation instead.
- **Replace hard-coded members with the base's set.** When the PR special-cases
  one enum member (a destination, provider, or plan type) and the base grew a
  shared set for that concept meanwhile (`SUPPORTED_TYPES`, `*_KINDS`), the
  merge is clean but every new member hits the PR's "else" branch. Diff the
  base's constants/kinds modules since the merge-base and grep the PR's diff
  for `is <Enum>.<MEMBER>` / `== "<MEMBER>"`; judge by set membership and add
  a test parametrized over every member.
- **Carry the base's new guards onto the PR's parallel paths.** When the PR
  adds a bulk/alternate entry point beside an existing single-item one
  (bulk pause next to a single PUT, a batch trigger next to a single trigger),
  diff the base's changes to that sibling since the merge-base
  (`git -C <worktree> diff <merge-base> <base-remote>/<base> -- <sibling file>`)
  and list every guard, precondition, or fallback it gained (rollout-stage
  checks, provider-specific lookups). Each must also run on the PR's new path —
  the text merge is clean because the PR's file never had the call, and only a
  reviewer catches it after push. Grepping for status/enum literals alone does
  not find these.
- **When the PR moved code the base also changed** (the PR split a component
  or extracted a panel, and the base added a prop/line to the old spot), the
  conflict hunk belongs to the PR side, but the base's addition must land
  where that concern now lives (e.g. a header prop goes to the component that
  still renders the header). Read the base's commits on the file
  (`git log <merge-base>..<base-remote>/<base> -- <file>`, `git show` each)
  and re-home every added line, not only the hunk that conflicted.
- **Prove the merge dropped none of the PR's lines.** Compare, per file, the
  sorted unique `+` lines of the old PR diff (`<old merge-base>..<old head>`)
  with those of the new PR diff (`<base-remote>/<base>..HEAD`): the file sets
  must match and only files you intentionally edited may differ, by exactly
  the re-homed lines. Script it (bash loop, `md5` of each set) and paste the
  output into the anchor; a clean `git merge` with a passing typecheck does
  not show a silently lost hunk.
- **Regenerate a generated file; never hand-merge it.** A schema or lock
  file built from source (a JSON schema emitted from type definitions, a
  codegen output) conflicts on every base merge that touched its source. Run
  the repository's own generator on the merged sources, then compare the
  result with the base's copy by structure
  (`jq -r '[paths|map(tostring)|join("/")]|.[]'` on both, sorted, diffed):
  the only differences left must be the ones the PR's source change implies.
  Picking either side ships a file that disagrees with the merged sources, and
  a "generated files match" check, where the repo has one, fails later.
- **Both sides appended a sibling block at the same spot.** Keep both, and
  read each block's comments for an ordering or coverage invariant ("last of
  these blocks, so it checks against all of them"). Keep the block that
  claims to be last in last place, and add the PR's new item to that block's
  cross-check list; otherwise the invariant silently stops covering the PR's
  addition. State the resolution in the PR body, since the PR diff now touches
  the base's block.
- For a read-only conflict preview while only reporting status (no worktree
  needed): `git merge-tree --write-tree --name-only <base-remote>/<base>
  <head-sha>` lists the conflicted files.

Done when: no conflict markers remain, every conflicted file has a
one-line note saying which side's mechanism survived and why, and a grep of
the merged tree for each symbol the PR removes/renames returns only intended
hits.
