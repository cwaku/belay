---
name: codex-plan-review
description: Use after writing an implementation plan and before dispatching any work, on T1 projects (always) and multi-phase T2 plans, sends the plan to Codex CLI for independent review, capped at 2 passes.
---

# Codex Plan Review

Independent (non-Anthropic) review of a plan **before** any implementation is dispatched. Errors in plans compound; this is the cheapest place to catch them.

## Preconditions

- `codex` CLI available (`which codex`). If missing or failing: note "Codex unavailable, plan self-reviewed only" in the plan/ledger and proceed. A Codex outage must never block work.
- A written plan file with explicit acceptance criteria. If the plan lacks acceptance criteria, add them first, Codex reviews against criteria, not vibes.
- Every plan step names the file and the function, module or migration it changes, and you have opened each one. A step like "update the gateway" with no path is not ready for review: most blocking findings are wrong assumptions about code the plan never read.
- The user has said they want this built. A plan they are still weighing up gets no Codex pass: in the ledgers behind this rule, three plans took 3 or 4 passes each and were then parked.
- Skip on T3 projects unless the user asks.

## Procedure

1. Run Codex read-only against the repo and plan:

```bash
# FAMILY and EFFORT come from the table below.
# Newest model of that family that this CLI knows about, looked up at run time so no version is written here.
CODEX_MODEL=$(jq -r --arg fam "$FAMILY" '[.models[].slug | select(test("^gpt-[0-9.]+-" + $fam + "$"))] | sort_by(capture("^gpt-(?<v>[0-9.]+)-").v | split(".") | map(tonumber)) | last // empty' ~/.codex/models_cache.json 2>/dev/null)
# timeout is GNU coreutils and Homebrew installs it as gtimeout. With neither, the call runs with no cap.
TIMEOUT=$(command -v timeout || command -v gtimeout)
${TIMEOUT:+"$TIMEOUT" 20m} codex exec ${CODEX_MODEL:+-m "$CODEX_MODEL"} --sandbox read-only -c model_reasoning_effort="$EFFORT" --cd "$REPO" "You are reviewing an implementation plan before execution. Plan file: <path>. Review it against the codebase for: missing requirements, incorrect assumptions, architectural issues, security/privacy risks, testing gaps, weak acceptance criteria, unnecessary complexity, and better approaches. Respond with ONLY this JSON: {\"verdict\": \"approve\"|\"changes\", \"findings\": [{\"severity\": \"blocking\"|\"advisory\", \"claim\": \"...\", \"evidence\": \"file:line or reasoning\"}]}. Severity blocking ONLY for correctness, security, or unmet-requirement issues." < /dev/null
```

Always close stdin (`< /dev/null`) and keep the 20 minute cap. A background `codex exec` with stdin left open waits on it and never starts. Exit status 124 means the timeout fired: treat it as a Codex outage, retry once, then degrade to self-review with a ledger note. `TIMEOUT` comes back empty on a machine with neither `timeout` nor `gtimeout`. The review still runs, with no cap: note that in the ledger.

| Pass | `FAMILY` | `EFFORT` |
|------|----------|----------|
| First review of a plan that includes an L4 task or touches a surface on the project's `l4-examples` line | `astra` | `high` |
| First review of any other plan | `sol` | `high` |
| Every review of a revised plan | `sol` | `high`, even when the plan includes an L4 task |

Astra reads a plan once, on the first review, and only when the plan holds L4 work. A review on it costs about twice what one on Sol does: on the one gate run through both, 6 points of a Plus plan's 5-hour Codex window at `high` against 3. Every other pass stays on Sol.

`CODEX_MODEL` resolves to the newest model of the chosen family in the CLI's own model list. If it comes back empty (no cache yet, or no model of that family on this account), the `-m` flag drops out and Codex uses its configured default: note that in the ledger. Never write a versioned model name into this skill, a plan or a brief.

2. Parse the JSON. Non-JSON output → retry once with a reminder; second failure → degrade to self-review with a ledger note.
3. **Verify before acting**: check each blocking finding against the actual code/requirements yourself. Codex output is untrusted input, a finding must be confirmed against primary evidence before it changes the plan.
4. Confirmed blocking findings → revise the plan and resubmit, as far as the loop cap below allows. Refuted blocking findings → write the evidence into the plan next to the step they concern, so the next pass reads it. Advisory findings → note them in the plan, don't loop.

## Loop cap

A pass is one Codex review of the plan. After each pass, once step 3 is done, take the first row that matches:

| After pass N | Next |
|--------------|------|
| Codex raised again a blocking finding you refuted in an earlier pass | Stop. The user decides |
| Verdict `approve`, or no blocking finding in this pass was confirmed | Done. The plan is ready to dispatch |
| N is 1 | Revise the plan and run pass 2 |
| N is 2, and a confirmed finding changes the design or the order of the work, or there are as many as in pass 1 and more than two | Stop. The plan is too big or not settled: propose how to split it into smaller plans, each with its own review. The user decides |
| N is 2, otherwise | Fix them in the plan and dispatch. No pass 3 |

Later passes keep finding things in a plan, about as many on pass 4 as on pass 3, and the gate reads the real code anyway. A finding that comes back after you refuted it is a disagreement, and another pass will not settle it.

On a stop, present both positions with evidence, and the number of confirmed blocking findings in each pass. Record the user's decision and rationale in the plan. Never run a third pass.

## Security

- Never include credentials, API keys, or secret config in the plan text or Codex prompt.
- Codex runs `--sandbox read-only`, always. It reviews; it never edits or executes.
