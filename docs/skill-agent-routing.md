# Skill & Agent Routing

Which skill, agent, or model tier to reach for, by task phase. This is
on-demand reference knowledge, kept out of always-loaded rule files. It used
to live in the `model-routing-advisory` hook spec; that hook was removed in
#1685 (no recorded escalation in the 2026-12 sunset re-audit), and the table
moved here unchanged because other rules and hooks cite it.

## Plan (decide what/how)

| Condition (match top-to-bottom) | Skill/Agent | Notes |
| --- | --- | --- |
| Requirements ambiguous (no files/criteria) | `oh-my-claudecode:deep-interview` | Socratic, math-gated |
| Investigation + requirements | `oh-my-claudecode:research` | canonical research lane |
| Generic planning | `oh-my-claudecode:plan` | optional interview |
| Project-specific planning | see project CLAUDE.md | example-dev-hub:*, praxis:*, etc. |

## Execute (write code)

| Condition | Skill/Mode | Notes |
| --- | --- | --- |
| Setup from scratch (issue+branch+worktree) | manual (`gh issue create` + `git worktree add`) | follow the Issue-Driven Worktree Workflow in AGENTS.md |
| Full-cycle autonomous (plan→code→QA) | `oh-my-claudecode:autopilot` | includes ralph |
| Persist until done | `oh-my-claudecode:ralph` | loop with verification |
| 5+ independent parallel tasks | `oh-my-claudecode:execute` | `team` for coordinated workers |
| Coordinated agent team | `oh-my-claudecode:team` | native Claude Code |
| Documentation lookup | `context7` | library docs |

## Verify (mandatory before completion)

Before any completion claim, run the project's tests + lint and paste the actual
output. No skill wraps this — same-turn evidence in the assistant message is what
the Stop hook gates on.

## Deliver (PR → merge → cleanup)

| Condition | Skill | Notes |
| --- | --- | --- |
| Project-specific review/PR | see project CLAUDE.md | example-dev-hub:code-review, example-dev-hub:create-hub-pr, etc. |
| Code review (general, MANDATORY before commit) | `oh-my-claudecode:code-reviewer` agent | spec compliance + security + logic + SOLID, severity-rated |
| Second independent review (MANDATORY before commit) | `praxis:codex-review-wrap` skill | independent Codex pass, premise-verification gate + A→B→A flip detection |
| Security-sensitive change (auth / token / secret / SQL / XSS) | `oh-my-claudecode:security-reviewer` agent | additional pass beyond generic review |
| Pre-PR rebase + atomic commit splitting | `oh-my-claudecode:git-master` agent | `git fetch origin && git rebase origin/<base>` before `gh pr create`; `--force-with-lease` only |
| Branch cleanup after merge | manual (`gh pr merge --squash --delete-branch`, `git worktree remove`, `git branch -D`) | trivial, no skill wrapping |

## Debug (investigate problems)

| Condition | Skill/Agent | Notes |
| --- | --- | --- |
| Bug / test failure | read stack trace + `oh-my-claudecode:debugger` agent if non-trivial | direct diagnosis |
| Causal tracing (why did X happen) | `oh-my-claudecode:trace` | 3-lane hypothesis |
| Deep investigation + spec | `oh-my-claudecode:research` | canonical research lane |
| OMC session diagnosis | `oh-my-claudecode:debug` | session/runtime only |

## Agent Delegation (within execution)

| Complexity | Model | Agent Examples |
| --- | --- | --- |
| Simple (search, lookup) | haiku | `explore`, `executor-low`, `code-reviewer-low`, `architect-low` |
| Standard (implement, review) | sonnet | `executor`, `explore-medium` |
| Complex (design, security, incident) | opus | `architect`, `explore-high`, `executor-high`, `code-reviewer`, `security-reviewer` |
| **Default** | **sonnet** | |

## Model Routing tiers

| Tier | Model | When to use |
| --- | --- | --- |
| Low | `haiku` | file search, code lookup, status check, cleanup, rename, move |
| Medium | `sonnet` | feature implementation, test writing, review triage, bug fix, refactoring |
| High | `opus` | architecture, complex debugging, security review, incident, multi-repo design |

Default is `sonnet`, never opus. When spawning cmux workers
(`cmux new-workspace --command "claude -p …"`) always pass `--model <tier>`.

## Override Rules (keyword conflict resolution)

| Keyword | Priority Skill | Alternative (explicit only) |
| --- | --- | --- |
| `plan` | project planner skill (see project CLAUDE.md) | `oh-my-claudecode:plan` (generic context) |

## OMC Mode Keywords

| Keyword | Effect |
| --- | --- |
| `plan` | Start planning interview (routes via Override Rules) |
| `autopilot` | Autonomous implementation (workflow steps still apply) |
| `ralph` | Persistence loop — don't stop until verified complete |
| `eco` / `ecomode` | Token-efficient parallel execution |
| `stop` / `cancel` | Cancel any active OMC mode |
