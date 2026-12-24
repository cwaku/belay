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

Plan review (`codex-plan-review`): T1 always, T2 for multi-phase plans, T3 skip.

Reviewer routing, by the term the ladder uses. A reviewer is a fresh subagent that did not write the work:

| Ladder term | Model | Effort |
|-------------|-------|--------|
| "spot-check", and a re-review of a fix at any level, L4 included | `sonnet` | `medium` |
| "review" or "single review pass" on an L1 to L3 task | `opus` | `high` |
| "phase gate" or whole-branch review, and the first review of an L4 task | `opus` | `xhigh` |

A fix that rewrites a module or replaces a mechanism (the locking, a state machine) is new work: give it a first review at the task's level. In the ledgers behind this rule, an `opus` re-review of an L4 fix found a blocking problem 2 times in 13, both on rewrites.

## Step 4: Record and dispatch

Record `level`, `route`, and `tier` in the task brief (or task list item) before dispatching, so routing is auditable. Pass `model` and `effort` explicitly on the Agent/Workflow call.

Check each blocking finding from a reviewer against the code before acting on it: only a confirmed finding starts a fix wave, escalates a task or goes on the ledger.

After each review, add one line to the checkpoint's review ledger: task type, level, reviewer route, number of confirmed blocking findings.

## Escalation and downgrade

- **Effort first, model second.** On the worker's *first* failure against acceptance criteria on `sonnet`, and again on `opus`, retry the same model one effort tier up (`low`→`medium`→`high`→`xhigh`), an effort bump is far cheaper than a model jump and often sufficient.
- **Escalate one level** (model jump) when: the effort-bumped retry also fails; the diff grows >2× the estimate; the worker reports material spec ambiguity; review finds a confirmed correctness (not style) defect. Record `escalated_from`.
- **Above `opus` is `fable`.** A worker already on `opus` has no bigger model one level up, so any trigger above gets it one retry on `opus` at `xhigh` first. When that retry fails too, or the worker was already at `xhigh`, send the task once to a `fable` worker at `high`, at the same level and review. If that fails too, stop: the user decides.
- **Downgrade one level** for a task type after it passes 3 consecutive reviews/gates with zero confirmed blocking findings at its current level. Count them from the review ledger, not from memory.
- Duplicate-implementation (two independent workers, compare outputs) is an L4/T1-only tactic, never use it for deterministic tasks.
