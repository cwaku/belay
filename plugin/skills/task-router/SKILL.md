---
name: task-router
description: Use when dispatching subagents, executing a plan, delegating any implementation or review task, or choosing which model a session should run on. Routes by project risk tier and task level so no worker or reviewer inherits the session model by default.
---

# Task Router

Route every delegated task by **project tier × task level**. Never dispatch a subagent with an unconsidered (inherited) model.

## Step 1: Determine the project tier (once per project)

Read `.claude/workflow.md` in the project root. If it declares a tier, use it.

If it doesn't exist: infer a tier from the checklist below, confirm with the user in one question, then **persist the answer** by writing `.claude/workflow.md`:

```markdown
# Workflow config
tier: T1 | T2 | T3
l4-examples: <project-specific critical surfaces, e.g. "auth endpoints, data deletion">
checkpoint-file: <path, default PROGRESS.md or .superpowers/sdd/progress.md if SDD in use>
```

| Tier | Definition | Examples |
|------|-----------|----------|
| **T1 Production** | Real money, real users, credentials, or irreversible data. Failure has external cost. | A deployed SaaS API, a live trading system, anything holding customer data |
| **T2 Personal product** | Apps you intend to keep/ship but nothing external breaks yet. | Pre-launch side projects, internal tools |
| **T3 Throwaway / coursework** | Assignments, experiments, one-offs. Correct-enough beats hardened. | School assignments, prototypes, demos, spikes |

## Step 1b: Check the orchestrator (session) model

The orchestrator plans, writes briefs, rules on findings and keeps the checkpoint, so it is usually the largest single cost in a session. When the tier is set, compare the session model to this table:

| Tier | Session model |
|------|---------------|
| T1 | `opus` |
| T2 | `opus` |
| T3 | `sonnet` |

The order is `sonnet`, then `opus`, then `fable`. If the session runs above its row, say so once in one line and carry on. The user's choice of model always wins.

No tier has `fable` as its row. It is the user's pick for a session that runs unattended for hours, and the last rung of escalation, below.

Orchestrator-direct work is for L4, or for a task of about five edits or fewer. Anything larger at L1 to L3 goes to a worker at the routed model, even when doing it inline looks faster.

On a `sonnet` session an L4 task goes to an `opus` worker, whatever its size. Orchestrator-direct there would run critical work below the `opus` that the L4 row calls for.

## Step 2: Level the task

| Level | Criteria (any one qualifies) | Model | Effort |
|-------|------------------------------|-------|--------|
| **L1 Mechanical** | Spec fully written; single file or pattern-following; failure obvious and cheap | `sonnet` | `low` |
| **L2 Standard** | Defined feature, existing patterns, ≤3 modules, testable criteria | `sonnet` | `medium` |
| **L3 Complex** | Ambiguous spec; cross-cutting (≥4 modules or a language/service boundary); concurrency; performance-sensitive; novel algorithm | `opus` | `high` |
| **L4 Critical** | Irreversible actions, credentials/security, production user-facing surface, or failure that would be **silent** in production. Each project's `l4-examples` line names its own instances. | `opus`, or orchestrator-direct on an `opus` or `fable` session | `high` |

Pass **both** `model` and `effort` explicitly on every Agent/Workflow call, an unconsidered effort is the same mistake as an unconsidered model, just smaller.

Model names are family aliases: `sonnet`, `opus`, `fable`. Never write a versioned model ID in a call, a brief, a plan or `workflow.md`. An alias follows the newest version in its family, so nothing here changes when one ships. The Codex skills pick their model the same way.

## Step 3: Review ladder (tier shifts the whole ladder)

| | T1 | T2 | T3 |
|---|---|---|---|
| L1 | hooks + spot-check | hooks only | hooks only |
| L2 | single review pass | spot-check | none beyond tests |
| L3 | review + phase-gate review | single review pass | spot-check |
| L4 | review + phase gate + `codex-gate-review` + **human approval** | review + `codex-gate-review` + human approval | single review pass |

An L1 or L2 task gets no review of its own when a later phase gate, whole-branch review or `codex-gate-review` will read its diff. The orchestrator reads the diff and runs the task's tests. The L1 and L2 rows are for work with no such gate after it.

This ladder replaces the review steps of any skill that runs the plan. `superpowers:subagent-driven-development` says to never skip a task review and to end every fix round with a re-review: where this page calls for neither, do neither. Always keep that skill's final whole-branch review: L1 and L2 tasks rely on it.

Plan review (`codex-plan-review`): T1 always, T2 for multi-phase plans, T3 skip.

Reviewer routing, by the term the ladder uses. A reviewer is a fresh subagent that did not write the work:

| Ladder term | Model | Effort |
|-------------|-------|--------|
| "spot-check" | `sonnet` | `medium` |
| "review" or "single review pass" on an L1 to L3 task, and the re-review of a risky fix | `opus` | `high` |
| "phase gate" or whole-branch review, and the first review of an L4 task | `opus` | `xhigh` |

How a fix is checked depends on the fix, at every level:

| Fix | Check |
|-----|-------|
| Rewrites a module or replaces a mechanism (the locking, a state machine) | It is new work: a first review at the task's level |
| Risky: changes ordering or concurrency, auth, secrets, money, or how data is stored or deleted | `opus` re-review |
| Anything else | No reviewer. The orchestrator reads the fix's diff against the finding and runs the tests that cover it |

In the ledgers behind this rule, a `sonnet` re-review of a fix found a blocking problem 10 times in 132, and passed fixes that Codex then blocked. An `opus` one found something 43 times in 105.

A task gets two re-reviews at most. If the second still finds a confirmed blocking problem, stop: the user decides.

## Step 4: Record and dispatch

Record `level`, `route`, and `tier` in the task brief (or task list item) before dispatching, so routing is auditable. Pass `model` and `effort` explicitly on the Agent/Workflow call.

Check each blocking finding from a reviewer against the code before acting on it: only a confirmed finding starts a fix wave, escalates a task or goes on the ledger.

During a task, run the tests that cover the change. The full suite runs before the first pass of a gate, and again before the merge if code changed after that. Between gate passes, run the tests that cover the fixes. A commit that only changes comments or docs doesn't need a rerun. A test that fails and then passes with no change is flaky: record it and fix it as its own task, don't rerun the suite to get past it.

After each review, add one line to the checkpoint's review ledger: task type, level, reviewer route, number of confirmed blocking findings.

## Escalation and downgrade

- **Effort first, model second.** On the worker's *first* failure against acceptance criteria on `sonnet`, and again on `opus`, retry the same model one effort tier up (`low`→`medium`→`high`→`xhigh`), an effort bump is far cheaper than a model jump and often sufficient.
- **Escalate one level** (model jump) when: the effort-bumped retry also fails; the diff grows >2× the estimate; the worker reports material spec ambiguity; review finds a confirmed correctness (not style) defect. Record `escalated_from`.
- **Above `opus` is `fable`.** A worker already on `opus` has no bigger model one level up, so any trigger above gets it one retry on `opus` at `xhigh` first. When that retry fails too, or the worker was already at `xhigh`, send the task once to a `fable` worker at `high`, at the same level and review. If that fails too, stop: the user decides.
- **Downgrade one level** for a task type after it passes 3 consecutive reviews/gates with zero confirmed blocking findings at its current level. Count them from the review ledger, not from memory.
- Duplicate-implementation (two independent workers, compare outputs) is an L4/T1-only tactic, never use it for deterministic tasks.
