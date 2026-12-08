# Step 1: Probe all three surfaces

Full procedure for [`SKILL.md` Step 1](../SKILL.md#step-1-probe-all-three-surfaces).

Findings live on three surfaces and no single command covers them. Run all
three before writing a word of the briefing.

```bash
# 1 — CI
gh pr checks <N> --repo <owner>/<repo>

# 2 — conversation timeline + review bodies + mergeability + pushed HEAD
gh pr view <N> --repo <owner>/<repo> \
  --json mergeable,mergeStateStatus,isDraft,headRefOid,reviews,comments
```

```bash
# 3 — inline review threads (the surface #2 does NOT include)
gh api graphql --paginate -f query='
query($owner:String!, $repo:String!, $pr:Int!, $endCursor:String) {
  repository(owner:$owner, name:$repo) {
    pullRequest(number:$pr) {
      reviewThreads(first:100, after:$endCursor) {
        pageInfo { hasNextPage endCursor }
        nodes {
          id isResolved isOutdated path line
          comments(first:1) { nodes { author { login } body } }
        }
      }
    }
  }
}' -F owner=<owner> -F repo=<repo> -F pr=<N> \
  --jq '.data.repository.pullRequest.reviewThreads.nodes[]
        | select(.isResolved | not)
        | {id, path, line, author: .comments.nodes[0].author.login,
           body: .comments.nodes[0].body}'
```

`body` is in the projection because the label is in the thread's own text, and
the label is what Step 2 grades on. `--paginate` with `$endCursor` is not
decoration — a PR two bots have worked over passes 100 threads, and a single
page silently drops the rest, which then reads as "no open threads".

**Surface #2 truncates at 100 as well, and silently.** `gh pr view --json
comments,reviews` issues `comments(first: 100)` / `reviews(first: 100)` with no
cursor variable, so on a PR past either count the tail is simply absent. When
one of them is at 100 rows, re-collect that surface through the paginated REST
endpoint before grading:

```bash
gh api repos/<owner>/<repo>/pulls/<N>/reviews --paginate -q '.[] | {user: .user.login, state, body}'
gh api repos/<owner>/<repo>/issues/<N>/comments --paginate -q '.[] | {user: .user.login, body}'
```

**An empty result is not yet an answer.** It means "no open threads" and "the
query is wrong" at the same time until you have seen this exact query print
rows on a PR known to have them. Run it once against such a PR; that is the
positive control the negative claim rests on.

In a fork clone, `--repo` must name the fork on every probe: a bare `gh pr`
call resolves against the parent repo (see `worktree-merge-cleanup` →
*Pre-call checklist*).

If CI is pending or failing, **stop here** — do not ask yet. A briefing whose
verification rows are still moving is asking the user to approve a guess.
The same holds for a review bot still running on the current head: a draft
marked ready, a push, or an `update-branch` re-triggers it, and its summary
comment (e.g. Codex `Code Review | Running | <sha>`) is the state to read. Wait
for it in the background (pending-check count and the bot's `Running` count
both 0, counted only once the head's checks are listed, 60s interval, stated
ceiling) and end the turn; a finding it posts
after the briefing is a re-brief on a new head. A review run you or the user
dispatched after an ask went out (a remote/closed-loop reviewer that can push
fix commits) **withdraws that ask**: say the merge question is off until the
run converges, close any relayed copy of it, and do not repeat the ask in later
turns while the run is live. On convergence, check whether the head moved
before anything else.

**Read which commit each human approval covers** before writing "approved":
`reviewDecision: APPROVED` survives later pushes. Group the reviews by
reviewer and take each one's **latest** `APPROVED` review (an earlier approval
is superseded by a re-approval; a later `CHANGES_REQUESTED` or `DISMISSED`
from the same reviewer means no current approval). Compare that review's
`commit_id` with `headRefOid` and list the non-merge commits after it
(`git log --no-merges <commit_id>..<head>`) in part 5 as "not reviewed by
<human>" (see the [failure-modes](failure-modes.md) row for the command).

**The merge state is an allowlist, not a "not obviously broken" check.** Ask
only when `mergeable` is `MERGEABLE` **and** `mergeStateStatus` is `CLEAN` or
`HAS_HOOKS` — those two are the only values that mean mergeable with a passing
commit status. Every other value stops the ask and names itself in the briefing:

| `mergeStateStatus` | What it means | Ask? |
| --- | --- | --- |
| `CLEAN` | Mergeable and passing commit status | Yes |
| `HAS_HOOKS` | Mergeable, passing, pre-receive hooks present | Yes |
| `UNSTABLE` | Mergeable with a **non-passing** commit status | No — that is the failing CI above, unless the only red check is non-required and its cause is shown to be base-side and already fixed (Failure Modes row "A non-required check is red") |
| `BLOCKED` | Merge is blocked (protection rule, required review) | No |
| `BEHIND` | Head ref is out of date | No — rebase first |
| `DIRTY` | Merge commit cannot be cleanly created | No — conflict |
| `UNKNOWN` | State cannot currently be determined | No — re-poll |

Draft status is **not** in this enum — it is the separate `isDraft` field, so a
draft PR can report `CLEAN`. Add `isDraft` to the `--json` list and treat a
draft as not ready regardless of its merge state.

**`CLEAN` says nothing about base commits that landed since the branch was
cut.** Count them (`git fetch origin` then `git rev-list --count
HEAD..origin/<base>`) and list the files they touched that the PR also
touches (`git diff --name-only HEAD...origin/<base>`, three dots: the
two-dot `git diff <head> origin/<base>` also lists the PR's own changes, so
every PR file reads as "overlapping"; intersect with the PR's own list from
`git diff --name-only origin/<base>...HEAD`). For each shared file,
grep that base diff for the symbols this PR changes and run `git merge-tree
--write-tree HEAD origin/<base>` — zero symbol hits and exit `0` is the
evidence for "no semantic overlap", quoted in part 5. A local `merge-tree`
exit `0` is **not** evidence that GitHub can merge: re-read `mergeable` from
`gh pr view` in the same turn and let it win. Local git fast-forwards a
submodule gitlink both sides moved (it has the submodule objects); GitHub
cannot, and reports `CONFLICTING` / `DIRTY`. When the base bumped a submodule
the PR also pins, check `git -C <submodule> merge-base --is-ancestor <PR pin>
<base pin>`; if the base pin descends from the PR's, merge `origin/<base>` into
the branch, keep the base pointer, diff the files the PR relies on between the
two pins, rerun the related tests, and push (no rewrite).

**A conflict in a generated test-duration file (`.test_durations`) on the base
merge is resolved by data, not by hand.** Load the three index stages
(`git show :1:<file>`, `:2:`, `:3:`), start from the base side (`:3:`) in its
own key order, and apply only the branch's own changes relative to the
merge-base: set every key whose value differs between `:1:` and `:2:` (a
refreshed timing) to its `:2:` value, delete every key present in `:1:` and
absent from `:2:` (a removed test), and append the keys the branch added (in
`:2:`, absent from `:1:` and `:3:`) at the end; base keys the branch did not
touch keep their base value. Write with the base's formatting (for a file
written by `json.dump(..., indent=4, ensure_ascii=False)`, the same arguments
and a trailing newline). Then `git diff origin/<base> -- <file>` must show
only those changed, removed and added keys: sorting the keys or escaping
non-ASCII test ids rewrites the whole file and turns a one-line conflict into
a five-figure diff that the reviewer and any later diff comparison have to
read.

When the user asks "did you resolve the conflict / check the comments?",
re-probe live (`gh pr view --json mergeable,mergeStateStatus,headRefOid`,
unresolved threads, comments since your last read) before answering — the
base keeps moving under an open PR, and an answer from your last probe can be
wrong by the time it is read. When the pre-merge
rebase trigger fires (3+ base commits, a review round finished), bring the
base in with a merge commit, never a rewrite. Read the base's `pull_request`
rule parameters first: when `require_extra_approval_for_unattributed_changes`
is `true`, do **not** use `gh pr update-branch` — its merge commit is committed
by `GitHub` (no user), which counts as an unattributed change and makes the
merge need another person's approval (the author cannot give it, and no force-push
can remove the commit). There, run `git fetch origin && git merge origin/<base>`
in the head worktree and push, so the commit is attributed to you. Otherwise
`gh pr update-branch <N>` is fine. Either way it restarts CI and the bot review: wait for both on the new head, re-rev
the anchor with the head that moved (when only the base moved, prove it by
equal patch-ids, `git diff $(git merge-base <old> origin/<base>) <old> | git
patch-id --verbatim` vs `git diff origin/<base>...<new> | git patch-id --verbatim`
(`--verbatim` keeps whitespace, which `--stable` strips),
quote the id in the rev's History and mark the rows not re-measured; a
`git diff <old> <new> -- <PR paths>` is non-empty after any base merge that
touched those paths, so it cannot show this), then re-run Steps 1–3 against the new
head and rebuild the briefing before asking — the findings, merge state, and
approval coverage collected earlier describe the old head.
When the base dismisses stale approvals on push (a dismissal event follows
every push on this PR), `update-branch` also costs a fresh human approval. If
the base commits touch none of the PR's paths (`git diff --stat
HEAD...origin/<base> -- <PR paths> <paths that consume them>` empty), put "merge without update-branch" vs "update-branch, then
re-approval" in the briefing as the user's choice, with that diff as the
evidence, instead of updating on your own; when it is not empty, update the
branch first.

## Base catch-up and head-bound records

Records that bind a head (the perf-leak record, host evidence, a runtime
proof such as a preview run or a screenshot record, the anchor's first line)
are void once a base merge moves the head. Order the work so the catch-up
comes first, and use the two rules below when it does not.

**Runtime-proof exception.** When a recorded runtime proof already exists on
the head, do not catch up even at 3+ base commits ahead if all of these hold:
no `CONFLICTING`; `git merge-tree --write-tree HEAD origin/<base>` is clean;
`git diff --name-only <head>...origin/<base>` names no PR path and no file the
PR's changed code imports, calls, loads or is configured by; and the PR's
related tests pass on the prospective merged tree (a scratch worktree at the
head, `git merge --no-edit origin/<base>` there, the tests, then remove it). A
clean merge tree alone is not proof that the merged code works: the base can
add a caller of something the PR changes, which no dependency list of the PR
shows, so the merged-tree run is required. Write "base N commits ahead,
overlap 0 (dependencies checked), merged-tree tests passed" in part 4. When any
base file is one the PR depends on, or the merged-tree run fails or cannot be
done, catch up and re-measure on the merged head.

**Carrying a review across a base-only head move.** When the head moved only
by a base merge, run `record_review.py prepare` on the new head and `diff -q`
its `.diff` against the reviewed head's `.diff`. A byte-identical diff means
the reviewer already read exactly this PR diff, but it is necessary, not
sufficient: the base merge can change a callee the diff does not show (an
eviction or a cache the changed code relies on). List the files the base merge
brought in (`git diff --name-only <reviewed head> <new head>`, minus the PR's
own paths) and check them against the lifecycle sites the review relied on
(the files the reviewer read and the callees of the changed code). Only when
none of them is touched, `commit` the old record's `envelope` key (dumped to a
file) on the new head and write "carried, diff identical, base touched no
reviewed site" in the anchor row. Any other difference needs a fresh review,
except a difference confined to a generated data file the base merge
re-resolved (a test-duration JSON): filter that file's hunk out of both
`.diff`s, require the rest to be byte-identical, and name the filtered file in
the anchor row.
