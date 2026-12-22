# Step 4: Compose the seven-part briefing

Full procedure for [`SKILL.md` Step 4](../SKILL.md#step-4-compose-the-seven-part-briefing).

Seven parts, in this order (this list is the canonical shape; it was originally
derived from the author's dotfiles PR-workflow template, and Background was
added first so a reader who rotates in from other work can decide without the
earlier turns):

1. **Background** — `Background:` as the first line of the briefing (after an
   `Anchor:` line when there is one), in one to three sentences: what was
   wrong or missing, the issue, request or incident behind it (link or name
   it), and what happens if the PR is **not** merged. It is the user's
   context, not the change: keep the diff for part 2. A briefing without it
   gets "why are we doing this?" back from a reader who was not watching the
   session, which costs a full re-ask. With
   `PRAXIS_MERGE_REQUIRE_BACKGROUND=1`, merge-gate denies a merge whose
   briefing lacks the label (`Background:` or `배경:`, colon included),
   whatever the other parts score, the trivial-PR carve-out and the
   `# briefing-surfaced` marker included.
2. **What changed** — open with one plain sentence of what the PR does and
   what changes for the user if it merges, then the
   scope (files, logical changes), not the issue title again. A part 2 made
   of counts and internal shorthand gets "what does it do?" back instead of
   an answer, which resets the approval window and costs a full re-brief.
3. **What was verified** — real output, with the command cited, and the
   **deepest real surface** each claim reached, named per PR: an end-to-end
   run of the changed path that wrote and read back its output (preview or
   staging DAG run, real endpoint call), a read-only run on production data
   (query mode, no writes), or local/unit tests only. Say which surface the
   change's own write path or user-visible effect was last exercised on, and
   whether that measurement was taken on the current head. Users ask "was
   each one really verified?" before approving a multi-PR set; a green CI
   plus mock-graded anchor rows reads as verified until they ask. When the
   gap is closable before merge (a preview run), offer that as the
   recommended option rather than deferring it to "first prod run".
   For a feature whose user input feeds a downstream job (keywords saved in
   the UI that a collection run consumes, settings a sync reads), part 3
   names the whole data chain it measured: the input saved through the real
   UI or API, the downstream run that read it (the log line showing it picked
   the input up), the stored result, and the result shown back, with the head
   each hop ran on and which commits since then were only tested. Users ask
   "did real saved data run through the pipeline?" before approving a
   multi-repo feature; a briefing that lists only API calls and tests reads
   as not having done it.
   A live run of a *neighbouring* path is not the fix verified: when the PR
   fixes a specific failure, name whether the live run hit **that** failure
   (same endpoint, same status) or a stand-in (another error the same code
   catches), and when the change wraps every caller (a preload, a shared
   client, a global handler), whether a normal *successful* run went through
   it.) A subagent's report that it ran a live smoke is not this evidence:
   re-run that live path yourself on the briefed head before the ask, or
   grade it unverified in part 4. If either is mock-only, lead part 3 with that, and offer the live run
   (with the credential or approval it needs) as the recommended option
   before the merge ask; the user asks "실검증 했나요?" otherwise
4. **What was NOT verified** — skipped, deferred, blocked, CI-pending
5. **Risk / blast radius** — who breaks if this is wrong
6. **Open items** — every finding Step 2 graded and left open, on all three
   surfaces; the gaps from Step 3
7. **Explicit ask** — `Approve merge?` on its own line, in the text, with the
   `AskUserQuestion` call of Step 5 right after it (the line stays even though
   the tool asks, because it is the item the gate scores)

Part 4 is the one under pressure, and it is the reason the briefing exists.

When an unverified item is the very step the merge sets off (a post-merge
deploy, an asset build the CI never ran, a multi-platform build you ran on one
platform), it is a risk, not a footnote: put it in part 5 with what breaks if
that step fails and who else it blocks (later deploys of the same stack). For a
PR whose value is bookkeeping (version pins, catalogs, docs), the Background
(part 1) still says in one line what happens if it is **not** merged — the
user asks that before approving a low-stakes PR that still triggers a deploy.

Read the base branch's `on: push` workflows before writing part 5. A merge
that rebuilds and pushes a mutable tag a running service pulls (`:prod`,
`:latest`) is a production deploy even when no workflow step says "deploy",
and an unverified build there is a production risk, not something "first
measured after merge". Match each workflow's `paths:` filter against the
diff's directories: a change in a shared package can trigger several image
workflows, and one that writes the new tag back into a GitOps repository
deploys a shared service, so name each one. A repo with no `on: push` workflow
can still be built from outside it (a pipeline or build project that uses the
repo as its source); check that side before writing "no deploy".

For a GitOps PR, read the production Application (and its parent
app-of-apps) `source.targetRevision`, Helm `valueFiles` and
`syncPolicy.automated` before writing the merge and deploy order. Trace every
changed value into the consuming Applications, including a chart that
inherits another Application's values file. When production automatically
tracks the PR's base branch, the merge is a production write: finish any
prerequisite image rollout and verify it on the serving workloads before
asking for the GitOps merge. Tell a new guard that has not been enabled yet
apart from an existing guard being disabled; the two need different risk and
rollback descriptions. A render-only comparison of the pod templates can
refute a rollout from this diff, but it cannot prove that live pods, mounted
files or local disks survive an actual sync.

A part 5 claim that the PR's files "do not reach the production image" or
"do not change prod behaviour" is a negative claim over every build that can
ship them, not over the one Dockerfile you opened. Enumerate them first
(`git ls-files '*Dockerfile*'` plus the deploy workflow's `file:` / `context:`
lines), grep each for a `COPY` of the changed paths **and** for `COPY . .`
(then read its `.dockerignore`), and for each image that does carry the files,
`git grep` the runtime sources for imports of the specific changed files. State
the scope in the sentence ("explorer image copies `mcp/src` but imports only
`a.ts`, `b.ts`, which this PR does not touch"). A wrong "not in the image" line
found after the merge is corrected in the next report, at the top.

For a PR that changes a shared schema or contract (a table column, an API
field, a config key) and applies itself on merge, part 5 traces the paths
before the user has to ask "can this break anything?": every writer (does it
write by name and null-fill a column it does not select, or positionally),
every reader (does a downstream mart or consumer gain the column, or already
have it), and any guard already merged for the same change class. Quote the
line that settles each path, and say which path you inferred rather than read.

**Pre-answer the three "why" questions in the briefing itself.** A user
deciding from a phone (an external decision board relayed to the session)
answers a merge ask with a question instead of a pick when the briefing leaves one open, and each such
round closes the ask and costs a full re-ask on a fresh probe. Put one short
line each in parts 1, 2 and 5:

- **Why each new component must exist** (part 2): for every resource, bucket,
  endpoint, or dependency the PR adds, the constraint that forces it (quote the
  vendor doc line) and what the change looks like without it. A component that
  only serves an optional extra is a scope choice; surface it as one before
  the merge ask, not inside it.
- **Why the problem arose** (part 1, Background): the commit that introduced the behaviour
  being fixed (`git log -S/-G` on the symbol, then the PR's own commit list:
  a squash hides the commit that changed direction) and the reason it gave;
  say "no decision record found" with the scan scope when none exists.
- **Security** (part 5, for anything touching auth, credentials, trust, or
  tenant isolation): the threat the mechanism defends against, why it still
  holds after the change (cite code lines and the existing regression tests
  that pin it), and the vendor doc line for the intended order. Put the same
  analysis in the PR body, since that is where rationale lives.

Part 4 anti-patterns:
"완료했습니다, 머지할까요?" with no evidence; a skipped check
demoted to a trailing aside; reporting at merge time what should have surfaced
at PR-ready time.

**Close part 4 items by observing, not by reading.** When the user asks you to
check the unverified items, go item by item and run the cheapest probe that
settles each by observation: the real function on a scratch fixture, the OS
asked who holds the file or lock (`lsof`), the store queried. Correlating log
timestamps with a process start, or quoting a source comment, is inference and
leaves the item open. An item only the unbuilt change can settle stays in part
4, naming the probe that will close it and when. An action the brief forbids
(a config change, a restart) stays forbidden: name it as the blocker.

**Calibrate the length.** A typo, comment-only, or single-line config PR gets
two lines — the bar is "enough context to decide", not "long report".
