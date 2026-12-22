# Hook Prune Audit (issue #713)

> **Snapshot.** Scored against the August 2026 roster (81 hooks, 63 exactly
> scoreable). Every count below is historical by construction; the current
> roster is `hooks/manifest.json` and the ledger it scores is described in
> `docs/bypass-telemetry.md`.

Evidence-based `keep` / `merge` / `drop` verdict for every hook in
`hooks/manifest.json`, scored against the fire-rate ledger `bypass-review
fire-rate` produces (issue #710). This applies a deletion-over-addition
lens to praxis's own hook accretion: a hook that never fires is weight the
suite carries on every tool call, not safety, and the ledger is the evidence
that decides which is which.

## Data source

```bash
./skills/bypass-review/bypass-review fire-rate -d 30
```

Window: **2026-07-05 → 2026-08-03, 466 sessions** — a full 30 days with
fire-events throughout, superseding the first audit's effective 5-day /
49-session sample (2026-06-26 → 2026-07-01). Recalibrated for issue #874.

**Contamination floor (issue #939).** This audit originally read the window as
743 sessions. That count included fixture sessions: before issue #934 redirected
development runs to `<checkout>/.praxis-dev-telemetry`, invoking a shell test
directly wrote straight into the production ledger. Re-measuring the same window
gives **751 session ids read, 285 synthetic (37.9%), 466 human** and **53,654
synthetic records of 2,958,085 (1.81%)**. The 743 → 751 gap on the read side is
the snapshot boundary — the original figure was taken 2026-08-03T07:5xZ, part-way
through the window's last day.

`bypass-review fire-rate` now drops synthetic records on read and prints both
figures under `Record provenance`, so this correction does not have to be
remembered. The ledger is append-only; nothing was deleted.

Contamination is heavily skewed by hook, so the correction is not uniform
(re-measured over the whole window, so the denominators run slightly above the
part-way snapshot the tables below use):

| Hook | Fires | Synthetic | Share |
| --- | --- | --- | --- |
| `retrospect-mix-check` | 7,837 | 6,285 | 80.2% |
| `completion-signal-gate` | 13,106 | 1,245 | 9.5% |
| `output-block-falsify-advisory` | 61,175 | 1,965 | 3.2% |
| `jq-config-empty-dict-advisory` | 61,676 | 1,124 | 1.8% |
| `askuserquestion-loop-signal` | 1,948 | 0 | 0.0% |
| `pytest-direct-exec-advisory` | 1,734 | 0 | 0.0% |

Per-hook figures below predate the filter and come from the part-way snapshot,
so re-running the command moves them: fire counts down (synthetic records leave)
and per-hook session counts either way (synthetic sessions leave, but the rest of
the last day arrives). `pytest-direct-exec-advisory`, for instance, reads 8
sessions below and 12 filtered over the whole window.

**The verdicts do not move.** They rest on escalation counts, and re-aggregating
the three Axis 4 escalation-free candidates with synthetic sessions excluded
leaves all three still escalation-free:

| Hook | Sessions (filtered) | Decisions | Escalations |
| --- | --- | --- | --- |
| `askuserquestion-loop-signal` | 192 | `pass` 1,948 | 0 |
| `jq-config-empty-dict-advisory` | 403 | `pass` 60,552 | 0 |
| `pytest-direct-exec-advisory` | 12 | `pass` 1,734 | 0 |

Fire counts below are a snapshot taken 2026-08-03T07:5xZ; the ledger is
append-only and live, so re-running the command minutes later moves every
`Fires` figure up by tens. The block/ask/advise counts the verdicts actually
rest on are stable at this resolution — where a number matters to a verdict,
it is an escalation count, not a fire count.

The ledger carries 96 hook names; `hooks/manifest.json` registers **81** across
90 entries (a name repeats when one hook binds several events). The 15 extra
ledger names are excluded from every table below:

- test fixtures from `tests/test_fire_ledger.py` — `adv`, `ask`, `deny`,
  `crash`, `pass`, `p1`, `p2`, `boom`, `boom_mem`, `boom_rec`, `real_block`,
  `allow`, `_lib`;
- two hooks that existed during the window and have since left the manifest —
  `external-write-falsify-check` (last seen 2026-08-01),
  `verdict-gap-coexistence-gate` (last seen 2026-07-28). Their rows are
  history, not verdict targets.

### What changed since the first audit

The roster grew from 58 registered hooks to 81, and the sample from 49
sessions to 466. Two of the first audit's structural claims no longer hold —
see Axis 1 and the Axis 4 update below.

## Axis 1 — never-fired

**Result: none.** All 81 registered hooks fired at least once in the window.

The first audit carved out 4 shell hooks (`codex-review-route`,
`completion-verify`, `retrospect-mix-check`, `strike-counter`) as
*unmeasurable*, on the ground that a `body: impl.sh` hook reaches no recording
chokepoint. **That is no longer true.** Issue #892 gave shell bodies
`hooks/_lib/record_fire.sh`, and all four now record:

| Hook | Fires (30d) | Block | Advise |
| --- | --- | --- | --- |
| `retrospect-mix-check` | 7,680 | 3,026 | 0 |
| `strike-counter` | 3,359 | 75 | 75 |
| `codex-review-route` | 2,001 | 0 | 189 |
| `completion-verify` | 1,801 | 195 | 0 |

`bypass-review` itself carried the stale claim: `roster_split()` classified by
file extension, so the report printed "these 4 emit NO fire events" directly
below a table tabulating nearly 15,000 of them. The classification now follows the
chokepoint — Bash-dispatch-group membership, or an anchored instrumentation
statement in the hook's body (`@fail_open`, an import of `fail_open`, a
`source`/`.` of `record_fire.sh`) — and the extension test survives only as the
fallback for an unreadable body. Anchoring matters as much as the marker: every
shell hook carries `# shellcheck source=…/record_fire.sh` one line above its
real source line, so a substring test would keep calling a body instrumented
after the executable line was deleted. With that fix the *uninstrumented*
roster is empty: every registered hook can produce fire events.

> **2026-09-05 note (issue #1304).** `codex-review-route` was ported from
> `impl.sh` to `impl.py`, so the shell roster above is now three
> (`completion-verify`, `retrospect-mix-check`, `strike-counter`). Its
> ledger shape is unchanged — one RICH `advise` per emitted advisory via
> `record_session_fire`, coarse `pass` otherwise — so the row and counts
> above stand as measured; only the recording path moved. The three
> remaining ports are tracked in the same issue.

## Axis 2 — advise-ignored-rate high

`Observed` counts advise fires with a later same-hook fire in the same session
to compare against; `Ignored` means that later fire was `advise` again — the
flagged condition recurred unchanged.

> **The metric this axis was scored from no longer exists (issue #1238).** Its
> whole inference is "the next fire of this hook was a `pass`, so the advisory
> was heeded", and since #1238 a `pass` is not a row in the stream at all — it
> is a per-session counter, which carries no position relative to the advise
> that preceded it. The numbers below stand as the measurement that was taken;
> `bypass-review fire-rate` no longer prints an `Advise-Ignored Detail`
> section, so they cannot be re-derived from a ledger written after that
> change. Re-deriving them needs the ordered stream back, which is the cost
> this axis was traded against.

| Hook | Ignored / Observed | Rate | Verdict |
| --- | --- | --- | --- |
| `pipefail-advisory` | 250 / 1056 | 24% | **Keep — and the single largest advisory load.** See the ADVISE-tier note below. |
| `pre-gh-pr-create-dedup-gate` | 86 / 361 | 24% | **Investigate** (carried over) — 30% on the first sample, 24% on a 15× larger one, so the rate is real and stable, not small-n noise. The open question is unchanged: does the advisory say what to *do* next, or only that something is wrong? |
| `commit-title-length-check` | 11 / 60 | 18% | Keep — recurrence here is cheap (retitle and retry) and the gate is exact. |
| `cli-flag-incompat-advisory` | 1 / 9 | 11% | Keep — n too small to read. |
| `destructive-bash-guard` | 17 / 191 | 9% | Keep. |
| `external-write-path-existence-check` | 10 / 111 | 9% | Keep. |
| `count-assertion-verify` | 12 / 206 | 6% | Keep. |
| `fallback-negative-warn` | 4 / 71 | 6% | Keep. |
| `inspection-chain-advisory` | 34 / 643 | 5% | Keep. |
| `source-citation-probe-gate` | 3 / 120 | 2% | Keep. |
| `momentum-rule-retrieval-gate` | 7 / 510 | 1% | Keep. |
| `pre-output-falsification-gate`, `bash-worktree-existence-advisory`, `perf-multiplier-evidence-advisory`, `output-block-falsify-advisory`, `pre-commit-staged-file-enumeration`, `model-routing-advisory` | 0 / n | 0% | Keep. |
| `block-unmatched-glob` | 3 / 5 | 60% | Not scoreable — n=5. |

### The ADVISE tier is not inert (falsifies issue #874's premise)

Issue #874 opened on a single session (2026-07-27, `5d46110f`) where 42 ADVISE
fires produced no observable behaviour change, and inferred that the tier's
effect is zero because advisories go to stderr where the model cannot see them.

Across 466 sessions the recurrence rates above **do not support that
inference**. `pipefail-advisory` — the highest-volume advisory, and the one
the issue named first — recurs 24% of the time, meaning roughly three in four
advises are followed by the hook no longer flagging. `momentum-rule-retrieval-gate`
recurs 1% of 510 observed fires.

Two caveats keep this from being a clean refutation:

- The metric is the hook's own re-evaluation, not a literal behaviour diff.
  A later `pass` can also mean the session moved to commands the matcher does
  not cover, which would inflate the apparent heed rate.
- Right-censored fires (the last advise of a session, with nothing after it to
  compare against) are excluded, and that exclusion is not random — a session
  that ends right after an advisory is exactly the case where nothing was done
  about it.

The honest reading: the single-session "effect = 0" observation does not
generalise, and the ADVISE tier should not be deleted or promoted wholesale on
that basis. The delivery-channel question the issue raises (stderr vs.
`systemMessage`) stands on its own and is not settled by this data either way —
it needs an experiment, not a larger window.

## Axis 3 — coverage-duplicate

Two known duplicate-*code* pairs from the 2026-06-04 quality audit
(`project_praxis_audit_spec` Cluster B) were cross-checked against fire-rate
behavior to see if the duplication also shows up as duplicate *coverage*:

| Pair | Fire-rate behavior | Verdict |
| --- | --- | --- |
| `pre-output-falsification-gate` (advise ×161, block ×0 / 59,172 fires) vs. `output-block-falsify-advisory` (block ×547, ask ×460, advise ×7 / 59,457 fires) | Both scan for the same "self-authored proposal without falsification" pattern (Cluster B3 — shared evaluative-marker/`Falsified:`-phrase matcher, not yet extracted to `hooks/_lib/`). The 30-day window resolves the first audit's open question: `output-block-falsify-advisory` is **not** a narrower duplicate that never fires — it is the deny/ask path (547 block + 460 ask), while `pre-output-falsification-gate` carries the advisory load (161 advises, zero block and zero ask). The split is by severity, and both halves are live. | **Do not merge.** The first audit called the merge "premature" pending more data; the data arrived and argues against merging at all. Cluster B3's code dedup (shared `_lib` matcher) remains worth doing on its own terms — that is a code-duplication fix, not a hook merge. |
| `commit-title-length-check` (ask ×418, advise ×60 / 53,212) vs. `commit-title-format-check` (block ×4,868 / 63,709) | Different escalation levels (ask vs. block) gating different failure modes (length vs. format) that share a git-title-parsing helper (Cluster B2). | **Not coverage-duplicate** — keep both hooks; only the shared parser code is a dedup target. |

**False-positive check (naming-only clustering, ruled out):** `pre-merge-approval-gate`,
`merge-state-claim-gate`, `merge-menu-review-options-advisory`, and
`pr-state-refetch-gate` all contain "merge" in their name and could look like
a 4-way duplicate cluster from naming alone. They are **not** — each gates a
distinct point in the merge lifecycle: pre-merge ask-surface (PreToolUse),
post-hoc claim verification (Stop), AskUserQuestion menu-option advisory
(PreToolUse), and live PR-state re-fetch (PreToolUse, issue #719). All four
now carry real load on the 30-day window (343 ask / 174 block + 1,812 advise /
662 block / 153 block respectively). Defense-in-depth across different event
types, not redundant coverage. No action.

**Reversed by issue #1650 (merge-gate).** The verdict above held on coverage:
the four hooks do gate different points. It did not weigh maintenance, and
that is what changed. One `gh pr merge` was judged by three separate
PreToolUse(Bash) hooks (`pre-merge-approval-gate`, `momentum-rule-retrieval-gate`'s
merge trigger, `gh-merge-worktree-precondition`), two of which loaded each
other's code to agree on what the user approved. The six merge-lifecycle
hooks are now one hook, `merge-gate`, with each former hook kept as a check
module and its verdicts, messages and environment variables unchanged; the
coverage this audit counted is all still there, at the same events.

## Axis 4 — advisory-only-never-escalated

**Scope restriction (premise-verification):** a coarse-only hook records just
block-vs-pass — its ask/advise fold into `Pass` and are invisible here, so
scoring one on this axis reports a false "never escalates" for a hook whose
escalations are simply unmeasured. The axis population is therefore every
registered hook that emits **at least one rich record**, because a rich record
carries the real decision and makes the block/ask/advise counts exact. That is
**63 of the 81** registered hooks; the other **18 are coarse-only** and stay out
of this axis (`memory-hint`, `external-api-literal-trigger`,
`block-personal-asset-leak`, `protected-paths-guard`, `worktree-edit-gate`,
`secret-print-redaction-advisory`, `pre-edit-md-escape-advisory`,
`pre-edit-protected-branch-guard`, `advisory-wrapper-signature-verify`,
`bulk-write-memory-checkpoint`, `path-probe-gate`, `exclusion-probe-gate`,
`push-remote-ref-verify`, `write-decision-consistency-gate`, `bypass-telemetry`,
`postcompact-context`, `retrospect-active-marker`, `builtin-task-postuse`).

This is wider than the Bash dispatch group alone (45 hooks). Issue #847 gave
the completion-verify Stop gates a real `record_session_fire` at their emit
point and #892 did the same for shell bodies, so those hooks now record their
escalations exactly and belong **inside** the population — the first audit's
Stop/UserPromptSubmit exclusion is closed, not merely noted. Pre-#847 "never
escalates" reads on them were measurement-absent and are not carried forward.

**Result: 3 of 63** logged zero block, zero ask, and zero advise across the
window — and none of the three is a prune signal.

| Hook | Fires | Sessions | Purpose (verified via spec.md) | Verdict |
| --- | --- | --- | --- | --- |
| `jq-config-empty-dict-advisory` | 60,634 | 402 | Warns before `jq` reads a size-0 or malformed config, where `jq` returns the literal `empty` on stdout instead of erroring and downstream code silently takes a wrong default (issue #323). | **KEEP** — the trigger is "a config file that is empty or invalid *at the moment* a `jq` command reads it". 60k clean reads is the healthy state. A guard for a silent-failure mode is supposed to sit quiet. |
| `askuserquestion-loop-signal` | 1,930 | 189 | **Observe-only** PostToolUse recorder (issue #740): appends one ledger record per `AskUserQuestion` call to feed the re-clarification-loop outcome proxy. | **KEEP — not a finding.** It has no escalation path at all, so zero escalations is its specification, not evidence about it. An instrumentation-only hook cannot be scored on this axis and should not be read as inert. |
| `pytest-direct-exec-advisory` | 1,030 | 8 | Nudges away from invoking `pytest` directly instead of the repo's runner. | **KEEP — not scoreable.** 8 sessions is measurement-thin; revisit next audit. |

Every other hook in the population escalated at least once. Excluding the
observe-only recorder and the thin-sample hook, **no hook with an escalation
path and an adequate sample sat inert** — there is nothing here to drop.

> **`version-bump-evidence-check` — the first audit kept it for the wrong
> reason.** That audit read it as gating praxis's own `VERSION` bump and
> excused its zero count by noting no release landed inside the window. The
> hook actually targets **external dependency** bump prose (`v24 → v25`,
> `bump SDK from 3.0 to 4.0`) in agent-authored `gh issue/pr` bodies; the 7
> `chore(main): release` PRs in this window are irrelevant to it either way,
> being authored by release-please. It sat at zero escalations for most of
> this audit and then logged its first `advise` before the audit finished, so
> it is no longer in the table above — the trigger is rare, not absent.

**Observer effect.** The ledger is append-only and live, and the session
writing this audit is one of the sessions being counted.
`version-bump-evidence-check` and `caller-probe-gate` both moved from zero
escalations to non-zero while the audit was being written. Treat single-digit
escalation counts as provisional.

## Summary verdict table

| Verdict | Count | Hooks |
| --- | --- | --- |
| **Keep** (active, or narrow safety net whose quiet is by design) | 60 | Every rich-recording hook not listed below |
| **Investigate** (non-drop follow-up) | 1 | `pre-gh-pr-create-dedup-gate` — 24% ignored on 361 observed advises; is the advisory actionable? |
| **Keep, but not scoreable on Axis 4** | 2 | `askuserquestion-loop-signal` (observe-only by design — no escalation path), `pytest-direct-exec-advisory` (8 sessions) |
| **Keep, but coarse-recorded — Axis 4 cannot see them** | 18 | The coarse-only list under Axis 4, including `memory-hint` (68,799 fires against 12 memories declaring `hookable: true`; its 0 escalations are *measurement-absent*, so the open question — do its `hookKeywords` match real tool-call text? — stays open) |
| **Unmeasurable — instrument first** | 0 | — (closed by #847 + #892; see Axis 1) |
| **Drop** | 0 hooks; 3 *registrations* | The `mcp__.*slack.*\|mcp__.*notion.*` entries of `caller-probe-gate`, `composed-command-gate` and `source-citation-probe-gate`, removed 2026-09-06 (#1359). No hook NAME was dropped; all three keep their Bash registration |
| **Total** | 81 | Matches `hooks/manifest.json`'s 81 distinct names (60+1+2+18) |

## Bottom line

No hook meets the bar for removal, on a sample 15× larger than the first
audit's. The roster grew 58 → 81 in a month, and that growth is still not
visibly dead weight: 60 of the 63 hooks whose escalations are exactly recorded
fired a real decision at least once in 30 days, and of the three that did not,
one is an observe-only recorder with no escalation path and one has an 8-session
history. Only `jq-config-empty-dict-advisory` is genuinely inert — and it guards
a silent-failure mode, so quiet is what it looks like when it works.

What the larger window did change is which *claims* survive:

1. The four shell hooks are no longer unmeasurable — #892 instrumented them,
   and `bypass-review` was reporting the opposite of its own data until this
   audit. Fixed here.
2. The falsification-gate pair should **not** merge. The first audit deferred
   the call for more data; the data shows a live severity split, not overlap.
3. Issue #874's "ADVISE tier effect = 0" does not generalise past the single
   session it was drawn from. The delivery-channel question is still open, but
   it needs an experiment rather than a bigger window.
4. `version-bump-evidence-check` was kept for the wrong reason and stays kept
   for the right one — it gates external-dependency bump prose, not praxis's
   own release, and it logged its first `advise` before this audit finished.
5. Axis 4's population is no longer the Bash dispatch group alone. #847 and
   #892 made 63 of the 81 hooks exactly scoreable, and widening the axis to
   all of them is what surfaced `askuserquestion-loop-signal` — a hook whose
   zero escalations are its specification, not a signal about it.

### What this audit still cannot answer

Every axis here scores *firing*, because firing is what the ledger records.
Whether a fire changed the outcome is inferred at best — Axis 2's heed rate is
the hook re-evaluating itself, not a behaviour diff. So this document can say
which hooks are inert and which are loud; it cannot rank hooks by value, and a
verdict of "keep" here means "no evidence for removal", not "demonstrated
worth". Closing that gap needs outcome instrumentation, not a longer window.

Remaining follow-ups: finish Cluster B3's code dedup (independent of the hook
verdict), look at why `pre-gh-pr-create-dedup-gate`'s advisory recurs 24% of
the time, and confirm `memory-hint`'s keyword sets match real tool-call text.

## Sunset re-audit (2026-12)

The `review_by` dates and rule 26 were removed in #1779, after two more dates
passed and broke CI on every open pull request. This section stays as the
record of the 2026-12 audit; the dates it sets are no longer read.

Issue #1683. Rule 26 of `scripts/check-plugin-manifests.py` (#1300) failed CI
on `main` from 2026-12-05 with 90 `REVIEW_BY OVERDUE` lines: 89 hooks whose
`review_by` was `2026-12-04` and one (`settings-path-advisory`) whose
`review_by` was `2026-12-05`. This section re-audits exactly those 90 hooks
on the axes above, with one rule applied to every hook, and records a
verdict for each. It does not edit the August sections above.

### Data source

```bash
./skills/bypass-review/bypass-review fire-rate -d 30
./skills/bypass-review/bypass-review fire-rate -d 30 --dir <hermes-checkout>/.praxis-dev-telemetry
```

Both reports were taken on 2026-12-07.

| Ledger | Window with data | Records counted | Sessions counted | Synthetic dropped |
| --- | --- | --- | --- | --- |
| Default ledger (`~/.praxis/telemetry`), Claude Code sessions | 2026-11-08 to 2026-12-07 | 11,703 | 175 | 0 |
| Hermes ledger (the checkout's `.praxis-dev-telemetry`) | 2026-11-25 to 2026-12-07 | 197,658 | 2,471 | 172 records, 1 session |

**Why `Last Seen` reads 2026-12-02 on the default ledger.** Hermes runs are
not missing from the telemetry; they are in a different file. The Hermes
bridge runs praxis out of a git checkout, and `_fire_ledger._checkout_root()`
(issue #934) treats any hook running from a git checkout as development, so
every Hermes fire lands in that checkout's `.praxis-dev-telemetry` instead
of `~/.praxis/telemetry`. Claude Code use on the measured machine fell to a
few records a day after 2026-12-02, so the default ledger alone would score
most of these hooks on about 105 sessions. This audit therefore reads both
ledgers. The routing itself (production Hermes fires filed as development
telemetry) is outside this re-audit.

Coverage limits that follow from the two ledgers:

- 39 of the 90 hooks have no Hermes row. Their `hosts` exclude Hermes, or
  their event is one the Hermes bridge does not run; every overdue `Stop`
  hook is in this group. Those hooks are scored on the Claude Code ledger
  alone (about 103 to 175 sessions).
- The Hermes window is 13 days, not 30.
- Axis 2 cannot be re-scored. Its metric needs the ordered pass stream that
  issue #1238 replaced with per-session counters (see the note under Axis 2).

### Rule applied to every hook

Escalations = `block` + `ask` + `rewrite` + `advise`, summed over both
ledgers. No overdue hook recorded a `rewrite`. Checks run in this order and
the first that matches decides:

1. **Axis 1.** No fire on any ledger: `drop`. (No hook matched.)
2. **Any escalation** in the window: `keep`.
3. **Not scoreable on Axis 4**: `keep`. Three cases, as in the August audit:
   coarse-only on every ledger (ask/advise are not recorded, so zero is
   measurement-absent); observe-only, either by manifest
   `mode.observe_only` or by a spec that defines the hook as a recorder
   with no escalation path (`bypass-telemetry`, whose spec calls it an
   "observe-only PostToolUse(Bash) hook" although the manifest flag is not
   set); thin, meaning fewer than 30 sessions carry a rich or mixed record
   (the August audit called 8 sessions thin and 189 adequate).
4. **Axis 4 with Axis 3.** A rich-recorded hook with an adequate sample and
   zero escalations is on the Investigate list under `CONTRIBUTING.md` →
   *Evidence and sunset review* rule 3. This audit closes that
   investigation with a verdict. If the hook's spec, or its partner's,
   names another hook as covering the same failure on the same tool
   surface, and that partner escalated in the window: `merge` into the
   partner. Otherwise: `drop`.

A `drop` or `merge` verdict here means "no recorded escalation in the
window, so no evidence the hook changed anything". It is not a removal.
Several of the dropped hooks guard rare, high-cost events (credential
edits, pushes that did not land), and the August audit kept a hook of that
kind (`jq-config-empty-dict-advisory`) because its quiet looked like
success. Rule 3 above was added after that audit so that quiet alone is no
longer a keep ground; whether a given guard is worth its per-call cost
anyway is the removal decision, and it is left to the maintainer.

### Per-hook verdicts

Cell format: `Fires · block/ask/advise · Sessions · Last seen`. `G` is the
recording granularity per ledger (`R` rich, `M` mixed, `C` coarse, `-` no
row), Claude Code first, Hermes second.

| Hook | G | Claude Code ledger | Hermes ledger | Axis | Verdict |
| --- | --- | --- | --- | --- | --- |
| `anchor-comment-gate` | R/M | 3,837 · 2/0/4 · 105 · 12-02 | 184,908 · 278/0/501 · 2,464 · 12-07 | - | **keep** - 785 escalations |
| `approval-premise-reread-gate` | M/R | 1,976 · 0/0/0 · 105 · 12-02 | 199,457 · 0/2052/0 · 2,466 · 12-07 | - | **keep** - 2052 escalations |
| `artifact-verdict-evidence-gate` | R/- | 281 · 0/0/3 · 103 · 12-02 | - | - | **keep** - 3 escalations |
| `askuserquestion-loop-signal` | M/- | 44 · 0/0/0 · 10 · 12-02 | - | Axis 4 n/a | **keep** - observe-only: no escalation path |
| `bash-worktree-existence-advisory` | R/R | 1,972 · 0/0/7 · 105 · 12-02 | 184,626 · 0/0/705 · 2,464 · 12-07 | - | **keep** - 712 escalations |
| `block-ask-end-option` | C/R | 23 · 0/0/0 · 0 · 12-02 | 39 · 0/0/0 · 22 · 12-07 | Axis 4 n/a | **keep** - thin: 22 sessions |
| `block-child-repo-issue-create` | R/R | 1,971 · 0/0/0 · 105 · 12-02 | 184,547 · 0/0/0 · 2,464 · 12-07 | Axis 4 | **drop** - 0 escalations in 2569 sessions |
| `block-commit-without-codex-review` | R/- | 1,971 · 0/0/23 · 105 · 12-02 | - | - | **keep** - 23 escalations |
| `block-gh-issue-create-without-dup-search` | R/R | 1,971 · 0/0/0 · 105 · 12-02 | 184,612 · 65/0/0 · 2,464 · 12-07 | - | **keep** - 65 escalations |
| `block-gh-state-all` | R/R | 1,999 · 0/0/0 · 105 · 12-02 | 185,055 · 2/0/0 · 2,465 · 12-07 | - | **keep** - 2 escalations |
| `block-manufactured-action-menu` | C/R | 23 · 0/0/0 · 0 · 12-02 | 39 · 0/0/0 · 22 · 12-07 | Axis 4 n/a | **keep** - thin: 22 sessions |
| `block-personal-asset-leak` | R/R | 2,240 · 0/0/0 · 105 · 12-02 | 235,565 · 0/0/114 · 2,469 · 12-07 | - | **keep** - 114 escalations |
| `block-pr-without-caller-evidence` | R/R | 1,978 · 0/0/1 · 105 · 12-02 | 185,053 · 0/0/5 · 2,465 · 12-07 | - | **keep** - 6 escalations |
| `block-pr-without-precommit-evidence` | R/R | 1,978 · 0/0/2 · 105 · 12-02 | 185,053 · 0/0/868 · 2,465 · 12-07 | - | **keep** - 870 escalations |
| `block-unmatched-glob` | R/- | 1,999 · 19/0/0 · 105 · 12-02 | - | - | **keep** - 19 escalations |
| `branch-name-check` | R/R | 1,976 · 0/0/6 · 105 · 12-02 | 184,959 · 0/0/179 · 2,464 · 12-07 | - | **keep** - 185 escalations |
| `builtin-task-postuse` | C/- | 4 · 0/0/0 · 0 · 12-02 | - | Axis 4 n/a | **keep** - coarse-only: escalations not recorded |
| `bulk-write-memory-checkpoint` | R/R | 237 · 0/0/1 · 60 · 12-02 | 51,016 · 0/0/75 · 2,219 · 12-07 | - | **keep** - 76 escalations |
| `bypass-telemetry` | R/- | 1,864 · 0/0/0 · 105 · 12-02 | - | Axis 4 n/a | **keep** - observe-only: no escalation path |
| `caller-probe-gate` | R/R | 1,971 · 0/0/0 · 105 · 12-02 | 184,547 · 0/0/341 · 2,464 · 12-07 | - | **keep** - 341 escalations |
| `cli-flag-incompat-advisory` | R/R | 1,972 · 0/0/2 · 105 · 12-02 | 184,626 · 0/0/172 · 2,464 · 12-07 | - | **keep** - 174 escalations |
| `codex-review-route` | C/- | 386 · 0/0/0 · 0 · 12-07 | - | Axis 4 n/a | **keep** - coarse-only: escalations not recorded |
| `commit-message-paren-check` | R/R | 1,976 · 0/0/0 · 105 · 12-02 | 184,961 · 2/0/0 · 2,464 · 12-07 | - | **keep** - 2 escalations |
| `commit-title-format-check` | R/R | 1,978 · 2/0/0 · 105 · 12-02 | 185,046 · 85/0/0 · 2,465 · 12-07 | - | **keep** - 87 escalations |
| `commit-title-length-check` | R/R | 1,978 · 0/0/0 · 105 · 12-02 | 185,046 · 0/291/120 · 2,465 · 12-07 | - | **keep** - 411 escalations |
| `completion-signal-gate` | R/- | 336 · 0/0/2 · 103 · 12-02 | - | - | **keep** - 2 escalations |
| `completion-verify` | R/- | 336 · 4/0/0 · 103 · 12-02 | - | - | **keep** - 4 escalations |
| `composed-command-gate` | R/R | 1,971 · 0/0/3 · 105 · 12-02 | 184,547 · 0/0/1600 · 2,464 · 12-07 | - | **keep** - 1603 escalations |
| `count-assertion-verify` | R/R | 1,972 · 0/0/25 · 105 · 12-02 | 184,612 · 0/0/936 · 2,464 · 12-07 | - | **keep** - 961 escalations |
| `cross-boundary-preflight` | R/R | 1,978 · 0/17/0 · 105 · 12-02 | 185,053 · 0/1334/0 · 2,465 · 12-07 | - | **keep** - 1351 escalations |
| `cwd-relative-exec-advisory` | R/R | 1,972 · 0/7/0 · 105 · 12-02 | 184,626 · 0/44/0 · 2,464 · 12-07 | - | **keep** - 51 escalations |
| `delegation-context-inject` | C/- | 1 · 0/0/0 · 0 · 12-02 | - | Axis 4 n/a | **keep** - coarse-only: escalations not recorded |
| `denied-action-report-gate` | R/- | 336 · 0/0/9 · 103 · 12-02 | - | - | **keep** - 9 escalations |
| `destructive-bash-guard` | R/R | 1,972 · 0/0/7 · 105 · 12-02 | 184,626 · 0/0/165 · 2,464 · 12-07 | - | **keep** - 172 escalations |
| `exclusion-probe-gate` | R/- | 241 · 0/0/0 · 61 · 12-02 | - | Axis 4 | **drop** - 0 escalations in 61 sessions |
| `external-api-literal-trigger` | R/R | 2,240 · 0/0/165 · 105 · 12-02 | 235,565 · 0/0/33820 · 2,469 · 12-07 | - | **keep** - 33985 escalations |
| `external-write-path-existence-check` | R/R | 1,972 · 0/0/0 · 105 · 12-02 | 184,612 · 0/0/542 · 2,464 · 12-07 | - | **keep** - 542 escalations |
| `fallback-negative-warn` | R/R | 1,972 · 0/0/0 · 105 · 12-02 | 184,626 · 0/0/7 · 2,464 · 12-07 | - | **keep** - 7 escalations |
| `fan-out-scope-gate` | M/R | 1,978 · 0/0/0 · 105 · 12-02 | 185,380 · 0/2/0 · 2,464 · 12-07 | - | **keep** - 2 escalations |
| `foreground-poll-loop-guard` | R/- | 1,980 · 2/0/0 · 105 · 12-02 | - | - | **keep** - 2 escalations |
| `gh-flag-verify` | R/- | 1,972 · 0/0/0 · 105 · 12-02 | - | Axis 4 + 3 | **merge** - 0 escalations in 105 sessions; fold into `cli-flag-incompat-advisory` (174 escalations) |
| `gh-json-validator` | R/- | 1,972 · 0/0/0 · 105 · 12-02 | - | Axis 4 | **drop** - 0 escalations in 105 sessions |
| `gh-label-verify` | R/- | 1,972 · 0/0/0 · 105 · 12-02 | - | Axis 4 | **drop** - 0 escalations in 105 sessions |
| `inspection-chain-advisory` | R/R | 1,972 · 0/0/29 · 105 · 12-02 | 184,626 · 0/0/1322 · 2,464 · 12-07 | - | **keep** - 1351 escalations |
| `joint-liability-attribution-gate` | R/- | 336 · 0/0/18 · 103 · 12-02 | - | - | **keep** - 18 escalations |
| `long-foreground-call-advisory` | R/- | 1,972 · 0/0/159 · 105 · 12-02 | - | - | **keep** - 159 escalations |
| `memory-distillation-fields-gate` | C/R | 44 · 0/0/0 · 0 · 12-02 | 27,937 · 0/0/0 · 2,190 · 12-07 | Axis 4 | **drop** - 0 escalations in 2190 sessions |
| `memory-hint` | M/R | 2,263 · 0/0/164 · 105 · 12-02 | 236,105 · 0/0/5216 · 2,469 · 12-07 | - | **keep** - 5380 escalations |
| `menu-mutation-tier-advisory` | C/R | 23 · 0/0/0 · 0 · 12-02 | 39 · 0/15/0 · 22 · 12-07 | - | **keep** - 15 escalations |
| `model-routing-advisory` | R/- | 1,972 · 0/0/0 · 105 · 12-02 | - | Axis 4 | **drop** - 0 escalations in 105 sessions |
| `momentum-rule-retrieval-gate` | R/R | 1,972 · 1/0/1 · 105 · 12-02 | 184,612 · 0/0/5 · 2,464 · 12-07 | - | **keep** - 7 escalations |
| `n1-quantitative-claim-advisory` | R/R | 1,972 · 0/0/0 · 105 · 12-02 | 184,626 · 0/0/200 · 2,464 · 12-07 | - | **keep** - 200 escalations |
| `negative-existence-verdict-gate` | R/- | 281 · 0/0/0 · 103 · 12-02 | - | Axis 4 | **drop** - 0 escalations in 103 sessions |
| `output-block-falsify-advisory` | M/R | 1,995 · 0/24/2 · 105 · 12-02 | 184,651 · 0/263/83 · 2,464 · 12-07 | - | **keep** - 372 escalations |
| `parallel-gated-mutation-gate` | C/- | 2,259 · 0/0/0 · 0 · 12-02 | - | Axis 4 n/a | **keep** - coarse-only: escalations not recorded |
| `path-probe-gate` | R/- | 237 · 0/0/42 · 60 · 12-02 | - | - | **keep** - 42 escalations |
| `perf-multiplier-evidence-advisory` | R/R | 1,972 · 0/0/0 · 105 · 12-02 | 184,626 · 0/0/17 · 2,464 · 12-07 | - | **keep** - 17 escalations |
| `pipefail-advisory` | R/R | 1,972 · 0/0/2 · 105 · 12-02 | 184,626 · 0/0/1341 · 2,464 · 12-07 | - | **keep** - 1343 escalations |
| `postcompact-context` | C/- | 8 · 0/0/0 · 0 · 12-02 | - | Axis 4 n/a | **keep** - coarse-only: escalations not recorded |
| `pr-anchor-existence-gate` | R/- | 281 · 0/0/0 · 103 · 12-02 | - | Axis 4 | **drop** - 0 escalations in 103 sessions |
| `pr-claim-mutation-gate` | R/- | 281 · 4/0/0 · 103 · 12-02 | - | - | **keep** - 4 escalations |
| `pr-report-destination-gate` | R/- | 281 · 0/0/0 · 103 · 12-02 | - | Axis 4 | **drop** - 0 escalations in 103 sessions |
| `pr-thread-resolve-advisory` | R/- | 1,864 · 0/0/2 · 105 · 12-02 | - | - | **keep** - 2 escalations |
| `pre-commit-staged-file-enumeration` | R/R | 1,972 · 0/0/4 · 105 · 12-02 | 184,626 · 0/0/175 · 2,464 · 12-07 | - | **keep** - 179 escalations |
| `pre-edit-md-escape-advisory` | C/- | 479 · 0/0/0 · 0 · 12-02 | - | Axis 4 n/a | **keep** - coarse-only: escalations not recorded |
| `pre-edit-protected-branch-guard` | R/R | 241 · 4/0/0 · 61 · 12-02 | 51,034 · 18/0/0 · 2,220 · 12-07 | - | **keep** - 22 escalations |
| `pre-gh-pr-create-dedup-gate` | R/R | 1,978 · 0/0/2 · 105 · 12-02 | 185,053 · 7/0/943 · 2,465 · 12-07 | - | **keep** - 952 escalations |
| `pre-output-falsification-gate` | M/R | 1,994 · 0/0/11 · 105 · 12-02 | 184,586 · 0/0/850 · 2,464 · 12-07 | - | **keep** - 861 escalations |
| `proposal-premise-gate` | R/- | 281 · 0/0/3 · 103 · 12-02 | - | - | **keep** - 3 escalations |
| `prose-option-menu-advisory` | R/- | 281 · 0/0/3 · 103 · 12-02 | - | - | **keep** - 3 escalations |
| `protected-paths-guard` | R/R | 241 · 0/0/0 · 61 · 12-02 | 51,034 · 0/0/0 · 2,220 · 12-07 | Axis 4 | **drop** - 0 escalations in 2281 sessions |
| `push-remote-ref-verify` | R/- | 1,864 · 0/0/0 · 105 · 12-02 | - | Axis 4 | **drop** - 0 escalations in 105 sessions |
| `readonly-verify-deferral-gate` | R/- | 281 · 0/0/0 · 103 · 12-02 | - | Axis 4 | **drop** - 0 escalations in 103 sessions |
| `rejected-mutation-reconsent-gate` | M/R | 1,980 · 0/0/0 · 105 · 12-02 | 185,474 · 0/0/0 · 2,465 · 12-07 | Axis 4 | **drop** - 0 escalations in 2570 sessions |
| `response-language-nudge` | C/- | 2,516 · 0/0/0 · 0 · 12-02 | - | Axis 4 n/a | **keep** - coarse-only: escalations not recorded |
| `runtime-state-claim-gate` | R/- | 281 · 0/0/4 · 103 · 12-02 | - | - | **keep** - 4 escalations |
| `second-failure-advisory` | C/- | 36 · 0/0/0 · 0 · 12-02 | - | Axis 4 n/a | **keep** - coarse-only: escalations not recorded |
| `secret-print-redaction-advisory` | R/R | 2,240 · 0/0/0 · 105 · 12-02 | 235,565 · 0/0/54 · 2,469 · 12-07 | - | **keep** - 54 escalations |
| `session-intent` | M/R | 2,358 · 0/0/0 · 105 · 12-07 | 184,612 · 0/0/0 · 2,464 · 12-07 | Axis 4 | **drop** - 0 escalations in 2569 sessions |
| `settings-path-advisory` | R/R | 241 · 0/0/0 · 61 · 12-02 | 51,016 · 0/0/0 · 2,219 · 12-07 | Axis 4 | **drop** - 0 escalations in 2280 sessions |
| `side-effect-scan` | R/R | 1,999 · 0/15/38 · 105 · 12-02 | 185,055 · 0/675/3394 · 2,465 · 12-07 | - | **keep** - 4122 escalations |
| `source-citation-probe-gate` | R/R | 1,971 · 0/0/0 · 105 · 12-02 | 184,547 · 0/0/429 · 2,464 · 12-07 | - | **keep** - 429 escalations |
| `strike-counter` | R/- | 850 · 0/0/0 · 175 · 12-07 | - | Axis 4 | **drop** - 0 escalations in 175 sessions |
| `unenforced-step-advisory` | R/- | 1,971 · 0/0/32 · 105 · 12-02 | - | - | **keep** - 32 escalations |
| `verify-commit-flag-override` | R/R | 1,972 · 0/0/0 · 105 · 12-02 | 184,626 · 14/0/0 · 2,464 · 12-07 | - | **keep** - 14 escalations |
| `version-bump-evidence-check` | R/- | 1,972 · 0/0/0 · 105 · 12-02 | - | Axis 4 | **drop** - 0 escalations in 105 sessions |
| `worktree-edit-gate` | R/R | 241 · 0/0/0 · 61 · 12-02 | 51,016 · 0/0/0 · 2,219 · 12-07 | Axis 4 + 3 | **merge** - 0 escalations in 2280 sessions; fold into `pre-edit-protected-branch-guard` (22 escalations) |
| `worktree-prune-snapshot-gate` | R/R | 1,972 · 0/0/0 · 105 · 12-02 | 184,629 · 3/0/0 · 2,464 · 12-07 | - | **keep** - 3 escalations |
| `write-decision-consistency-gate` | R/R | 241 · 0/0/0 · 61 · 12-02 | 51,016 · 5/0/0 · 2,219 · 12-07 | - | **keep** - 5 escalations |
| `zsh-dialect-advisory` | R/- | 1,972 · 0/60/13 · 105 · 12-02 | - | - | **keep** - 73 escalations |

### Axis 3 pairs from the August audit

Both pairs the August audit checked are among the 90 and both halves still
escalate, so its "do not merge" reading stands:

| Pair | Escalations (both ledgers) |
| --- | --- |
| `pre-output-falsification-gate` / `output-block-falsify-advisory` | 861 / 372 |
| `commit-title-length-check` / `commit-title-format-check` | 411 / 87 |

### Merge and drop verdicts

| Hook | What it guards (from its spec) | Verdict ground |
| --- | --- | --- |
| `gh-flag-verify` | Denies `gh <subcommand>` calls that pass a flag outside the subcommand's accepted set | **merge** into `cli-flag-incompat-advisory`, whose spec describes it as the advisory counterpart of the deny-mode `gh-flag-verify` (174 escalations vs 0) |
| `worktree-edit-gate` | Opt-in (`PRAXIS_WORKTREE_ENFORCED_REPOS`), blocks source-file edits while a configured repo sits on a base branch | **merge** into `pre-edit-protected-branch-guard`, the existing edit guard its spec says it complements on the same tool surface (22 escalations vs 0) |
| `block-child-repo-issue-create` | Blocks `gh issue create` against a hub-mediated org's child repo | **drop**, 0 in 2,569 sessions |
| `exclusion-probe-gate` | Flags unprobed exclusion claims in written file content | **drop**, 0 in 61 sessions |
| `gh-json-validator` | Denies `gh ... --json` with field names the subcommand does not have | **drop**, 0 in 105 sessions |
| `gh-label-verify` | Blocks `gh issue/pr create/edit` labels missing from the target repo | **drop**, 0 in 105 sessions |
| `memory-distillation-fields-gate` | Blocks a memory-entry `Write` missing its distillation fields | **drop**, 0 in 2,190 sessions |
| `model-routing-advisory` | Advises when a delegation's `--model` tier mismatches the task | **drop**, 0 in 105 sessions |
| `negative-existence-verdict-gate` | Stop gate on absence verdicts without enumeration | **drop**, 0 in 103 sessions |
| `pr-anchor-existence-gate` | Stop gate on a PR opened this session with no verification anchor | **drop**, 0 in 103 sessions |
| `pr-report-destination-gate` | Stop nudge when PR verification results stayed in a local file | **drop**, 0 in 103 sessions |
| `protected-paths-guard` | Warns on edits to credential-shaped files (`.env`, keys, SSH config) | **drop**, 0 in 2,281 sessions |
| `push-remote-ref-verify` | After `git push`, checks the remote tip equals the pushed SHA | **drop**, 0 in 105 sessions |
| `readonly-verify-deferral-gate` | Stop nudge when a turn offers a read-only check instead of running it | **drop**, 0 in 103 sessions |
| `rejected-mutation-reconsent-gate` | Asks again when a command targets something the user refused | **drop**, 0 in 2,570 sessions |
| `session-intent` | Flags a mutation pivot in a session declared read-only | **drop**, 0 in 2,569 sessions |
| `settings-path-advisory` | Announces edits to Claude Code settings files | **drop**, 0 in 2,280 sessions |
| `strike-counter` | Session three-strike counter; escalates only once strikes are declared | **drop**, 0 in 175 sessions |
| `version-bump-evidence-check` | Warns on external version-bump prose without evidence in `gh` bodies | **drop**, 0 in 105 sessions |

### Summary and new `review_by`

| Verdict | Count | New `review_by` |
| --- | --- | --- |
| keep | 71 | `2027-03-07` |
| merge | 2 | `2027-01-06` |
| drop | 17 | `2027-01-06` |
| **Total** | **90** | |

- **keep** follows `CONTRIBUTING.md` → *Evidence and sunset review* rule 2,
  "merge date + 90 days", counted from this re-audit (2026-12-07 + 90 days
  = 2027-03-07).
- **merge** and **drop** get 30 days instead of 90. The hooks stay
  registered until the removal decision is made, and Rule 26 is what brings
  that decision back: a 90-day bump would shelve a drop verdict for a full
  cycle, while 30 days fails CI again on 2027-01-07 if nothing was decided.
  Whoever acts on the decision either removes the hook or records a keep
  ground and sets `review_by` to that date + 90 days.

### Removal decision (issue #1685)

The maintainer chose to act on the merge and drop verdicts above in one PR,
re-checking each hook first and keeping the core enforcement hooks where the
ground for removing them was weak. Before each removal this PR re-read who
depends on the hook (skill bodies, the rule-enforcement map's token grounds,
other hooks' specs and code, tests) and its fires on both ledgers.

Result: 13 removed, 2 merged, 4 kept.

| Hook | Decision | Ground |
| --- | --- | --- |
| `gh-flag-verify` | **merged** into `cli-flag-incompat-advisory` as `gh_flags.py` | Deny and rewrite behaviour, block prefix, `PRAXIS_GH_FLAG_VERIFY_REWRITE` and the claude/codex host scope are unchanged |
| `worktree-edit-gate` | **merged** into `pre-edit-protected-branch-guard` as `worktree_check.py` | Same rule on the same tool surface; block prefix and `PRAXIS_WORKTREE_*` / `PRAXIS_HOOK_BYPASS_WORKTREE_GATE` unchanged; both now share one 10 s timeout |
| `block-child-repo-issue-create` | removed | 0 escalations; its org list (`docs/hub-mediated-orgs.md`) goes with it. `cross-boundary-preflight` still covers cross-boundary repo writes |
| `exclusion-probe-gate` | removed | 0 escalations |
| `gh-json-validator` | removed | 0 escalations; `gh` itself rejects an unknown `--json` field and lists the valid ones (`Unknown JSON field: "nosuchfield"` / `Available fields:`, gh 2.106.0) |
| `gh-label-verify` | removed | 0 escalations |
| `memory-distillation-fields-gate` | removed | 0 escalations in 2,190 sessions; `scripts/check-memory-frontmatter.py` still checks the fields in CI |
| `model-routing-advisory` | removed | 0 escalations; the routing table other hooks cite moves to [`skill-agent-routing.md`](skill-agent-routing.md) |
| `pr-anchor-existence-gate` | removed | 0 escalations. `anchor-comment-gate` (785 escalations) still checks every anchor that is posted; nothing now checks that a PR got one |
| `pr-report-destination-gate` | removed | 0 escalations |
| `push-remote-ref-verify` | removed | 0 escalations; `_git_push_target.py`, extracted from it, stays for `pr-thread-resolve-advisory` |
| `readonly-verify-deferral-gate` | removed | 0 escalations |
| `session-intent` | removed | 0 escalations in 2,569 sessions; with it go its UserPromptSubmit registration and its state file |
| `settings-path-advisory` | removed | 0 escalations; [`RULE-BACKSTOP-GAPS.md`](hook/RULE-BACKSTOP-GAPS.md) records that the settings-file lane has no hook again |
| `version-bump-evidence-check` | removed | 0 escalations |
| `strike-counter` | **kept** | The `strike`, `strikes` and `reset-strikes` skills write and read its state, and its Stop path is the strike-3 block. It escalates only after a strike is declared, so zero escalations means no strike was declared, not that the hook did nothing |
| `negative-existence-verdict-gate` | **kept** | The only hook behind the `E2` token of *Negative Claims State Their Scan Scope* (the rule-enforcement map grades it `Default → block`). Removing it would leave that token false. It is a Stop hook, so it has no Hermes row and was scored on 103 Claude Code sessions |
| `protected-paths-guard` | **kept** | Guards credential-shaped files (`.env`, keys, SSH config): a rare, high-cost event of the kind the rule above says quiet does not settle. It is one of the two grounds of the *Scope Discipline* token |
| `rejected-mutation-reconsent-gate` | **kept** | The only hook behind *Approval Premises Are Re-read at Execution*'s "a rejected command stays rejected"; it fires only after a refusal, which is rare by design |

The four kept hooks get `review_by: 2027-03-07` (this decision, 2026-12-07,
plus 90 days), the keep rule of `CONTRIBUTING.md` → *Evidence and sunset
review* rule 2.

Outside this repository: three rules lose the only hook their `E1` token
named (*Failure, Stall & Concealment* → `pr-report-destination-gate`; *User
Instructions Are Not Downstream of Self-Imposed Verification* →
`readonly-verify-deferral-gate`; *Push before you switch context* →
`push-remote-ref-verify`), and the rule-enforcement map's grounds for
*CLI Binary Verification*, *Scope Discipline* and *Cross-boundary repo writes*
name removed hooks next to ones that stay. Those tokens live in the rule
file, not here; this PR does not change them.

### `bypass-route-signal` re-audit (2026-12-08)

Its `review_by` (2026-12-08) came due while this PR was open, and the
maintainer chose to settle it here. Same data source and rule as above,
both reports re-taken on 2026-12-08:

| Hook | G | Claude Code ledger | Hermes ledger | Axis | Verdict |
| --- | --- | --- | --- | --- | --- |
| `bypass-route-signal` | R/- | 281 · 0/0/0 · 103 · 12-02 | - | Axis 4 n/a | **keep** - observe-only: no escalation path |

It is a `Stop` hook, so the Hermes bridge does not run it and it has no
Hermes row. Its spec defines it as a frequency meter that "never blocks,
never emits a decision the model can read, and never tells the user
anything", the same case as `bypass-telemetry` under rule 3, so zero
escalations is the designed output. The meter's own output is the
`bypass-route-events-*` family: 3 records in the window (files dated
2026-11-09, 2026-11-26 and 2026-12-02 in `~/.praxis/telemetry`), so it is
recording. Whether those counts justify the prompt hook of issue #1338 is
that issue's decision, not this audit's.

New `review_by`: `2027-03-08` (2026-12-08 plus 90 days, the keep rule).
