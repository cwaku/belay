# Routing

`task-router` decides three things before a job goes to a subagent: which model does it, at what effort, and how much review the result gets. It looks at the project's tier and the task's level.

## Project tiers

| Tier | What it means | Examples |
|---|---|---|
| **T1** Production | Real money, real users, credentials, or data you can't get back | a deployed API, a live trading system |
| **T2** Personal product | You mean to keep it or ship it, but nothing outside breaks yet | a side project before launch, an internal tool |
| **T3** Throwaway | Good enough is fine | coursework, a prototype, a one-off |

## Task levels

Any one of these is enough to put a task at that level.

| Level | What puts a task there | Worker |
|---|---|---|
| **L1** Mechanical | The spec is fully written, it follows a pattern, and a mistake is obvious and cheap | `sonnet`, low effort |
| **L2** Standard | A defined feature with existing patterns, three modules or fewer, and criteria you can test | `sonnet`, medium effort |
| **L3** Complex | An unclear spec, four or more modules, concurrency, performance, or a new algorithm | `opus`, high effort |
| **L4** Critical | It can't be undone, it touches credentials or security, production users see it, or it would fail silently | `opus`, high effort |

The model and the effort are both set on every call, so a worker doesn't inherit your session's model by accident. The session can also do a task itself when it takes about five edits or fewer, or when it's L4 work and the session runs on `opus` or `fable`.

## Review

| | T1 | T2 | T3 |
|---|---|---|---|
| **L1** | hooks and a spot-check | hooks only | hooks only |
| **L2** | one full review | spot-check | tests only |
| **L3** | full review, then a phase-gate review | one full review | spot-check |
| **L4** | full review, phase gate, Codex, your approval | full review, Codex, your approval | one full review |

An L1 or L2 task skips its own review when a later gate or whole-branch review will read its diff. The session reads the diff and runs the tests instead. If another skill you use has its own review steps, such as superpowers' subagent-driven development, this table replaces them, except for its final whole-branch review.

"Hooks" here means the checks your own project runs, such as a formatter or a linter. Belay doesn't add any.

Reviewers are fresh subagents that didn't write the work, and they're routed too. A spot-check runs on `sonnet` at medium effort. A full review runs on `opus` at high effort, or extra high for a phase gate or the first review of an L4 task.

A reviewer's blocking finding is checked against the code before anything is done about it. Only confirmed findings start a fix or go on the review ledger.

A fix gets a second reviewer only when it's risky. A rewrite is reviewed as new work. A fix that changes concurrency, auth, secrets, money or stored data goes to `opus`. For anything else the session reads the fix and runs its tests. A task gets two re-reviews at most, then you decide.

During a task only the tests for the change are run. The full suite runs before a gate starts, and again before the merge if code changed after it.

Plans get a Codex review on every T1 project, and on T2 when the plan has more than one phase.

## When a worker fails

The first failure on `sonnet`, and the first on `opus`, is retried on the same model with more effort, because that costs much less than a bigger model. If that fails too, the task moves up one level. It also moves up when a review finds a real defect, when the worker says the spec is unclear, or when the diff grows to more than twice the estimate.

A task that is already on `opus` has no bigger model one level up. Whatever the reason it has to move up, it first gets one more try on `opus` at extra high effort, unless it has already had one. When that fails, it goes once to `fable` at high effort. If that fails too, Belay stops and asks you.

It works the other way as well. A type of task that passes three reviews in a row with no confirmed blocking findings moves down one level.

## Session model

Belay compares your session's model to the tier: `opus` for T1 and T2, `sonnet` for T3. If you're running above that, it says so once and carries on. It never switches the model.

`fable` isn't on that list. Anthropic's [advice on choosing a model](https://platform.claude.com/docs/en/about-claude/models/choosing-a-model) is to start on Opus and move to Fable when Opus at its highest effort still falls short. So Belay keeps `fable` for a task that has already failed on `opus`, and for a session you choose to leave running for hours.

## The project file

The tier is kept in `.claude/workflow.md` in each project. Belay writes it after you confirm the tier, or you can copy the [template](../templates/workflow.md).

```markdown
tier: T2
l4-examples: auth endpoints, data deletion, payment webhooks
checkpoint-file: PROGRESS.md
notes: squash merges, branch from main
```

- `l4-examples` names the parts of this project that always count as L4.
- `checkpoint-file` is where `handoff-checkpoint` writes.
- `notes` holds standing rules for the project.

Writing inside `.claude/` can need your approval. If it's refused, Belay uses the tier for that session and asks again in the next one.

## The Codex reviews

Both review skills run `codex exec` with a read-only sandbox, so Codex can read the repo and can't change it.

They use two model families. Astra does the first pass of a gate, and the first review of a plan with L4 work. Sol does every other review. The newest model in each family is looked up in the Codex CLI's own list when the review runs.

A plan gets two passes at most, and only once you've said you want it built. If the second pass finds as much as the first, or something that changes the design, Belay suggests splitting the plan.

A gate starts with a real run of the change, on real inputs where that's safe. Then:

- A finding blocks only if something can really set it off. The rest are written down as advice.
- After each pass, Belay searches the whole diff for other cases of each confirmed fault and fixes them together.
- A third or fourth pass runs only if the last one found something that touches money, stored data, secrets, access control, anything an attacker can use, or normal use, and the count is falling. If nothing it found touches those, Belay fixes what's left and closes the gate. Otherwise you decide when the count stops falling, when a rejected finding comes back, or after pass four.

Two optional tools help:

- `jq` does that lookup. Without it, Codex uses its configured default.
- `timeout` (or `gtimeout`) stops a review that hangs, after 20 minutes. Without it there's no limit.

To use a different reviewer, edit the command in [`codex-plan-review`](../plugin/skills/codex-plan-review/SKILL.md) and [`codex-gate-review`](../plugin/skills/codex-gate-review/SKILL.md).
