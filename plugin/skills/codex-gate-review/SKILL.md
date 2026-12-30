---
name: codex-gate-review
description: Use at phase gates on T1 projects and for L4 tasks on T1 and T2 projects, independent Codex completion review of the branch diff, test output, and acceptance criteria before merge. Dual sign-off instrument; not for per-task use.
---

# Codex Gate Review

Second, independent sign-off at **phase gates** (T1) and **L4 tasks** (T1 and T2). Runs alongside, never instead of, the internal `/code-review` pass. Do not run per-task on L1 to L3; evidence shows per-task dual review adds latency, not defect yield.

## Evidence package (primary evidence, never summaries)

Build before invoking Codex:
1. `git diff <base>...<branch> > /tmp/gate-review.diff` (the actual diff, not a description)
2. Executed test output (run the full suite before pass 1, and the tests that cover the fixes before each later pass; capture real output, "tests pass" claims are not evidence)
3. The acceptance criteria from the approved plan
4. A real run: what you ran, what you expected, what came back. See below
5. For L4: the production-shape/verification transcript if the project has one

**Run the change for real before pass 1.** Use the real app with real inputs: a live account, a real export, the data the feature will meet in use. Fixtures only hold the shapes someone thought of, and most bugs that got past every review in the ledgers behind this rule showed up on first real use. If a real run would spend money, send something, or change or delete live data, use the closest safe setup or ask the user first. Write down what you could not try. Keep real records and personal data out of what Codex reads: describe the result instead.

## Procedure

```bash
# FAMILY and EFFORT come from the table below.
# Newest model of that family that this CLI knows about, looked up at run time so no version is written here.
CODEX_MODEL=$(jq -r --arg fam "$FAMILY" '[.models[].slug | select(test("^gpt-[0-9.]+-" + $fam + "$"))] | sort_by(capture("^gpt-(?<v>[0-9.]+)-").v | split(".") | map(tonumber)) | last // empty' ~/.codex/models_cache.json 2>/dev/null)
# timeout is GNU coreutils and Homebrew installs it as gtimeout. With neither, the call runs with no cap.
TIMEOUT=$(command -v timeout || command -v gtimeout)
${TIMEOUT:+"$TIMEOUT" 20m} codex exec ${CODEX_MODEL:+-m "$CODEX_MODEL"} --sandbox read-only -c model_reasoning_effort="$EFFORT" --cd "$REPO" "You are the independent completion reviewer. Inputs: diff at /tmp/gate-review.diff, test log at <path>, real-run notes at <path>, acceptance criteria: <criteria>. Review for: correctness, completeness vs the criteria, code quality, architecture, security, test coverage, regression risk, and compliance with the approved plan. Inspect the diff and the codebase directly, do not trust any summary. Respond with ONLY this JSON: {\"verdict\": \"approve\"|\"blocked\", \"findings\": [{\"severity\": \"blocking\"|\"advisory\", \"claim\": \"...\", \"evidence\": \"file:line\", \"trigger\": \"the input, sequence or state that sets it off, and how it comes about in use\", \"criterion\": \"which acceptance criterion this affects, if any\"}]}. Blocking ONLY for correctness defects, unmet criteria, security exposure, or silent-in-production failure modes, and ONLY with a realistic trigger. An unmet acceptance criterion needs no trigger. For each blocking finding, look for other cases of the same fault in the diff and report them together." < /dev/null
```

Always close stdin (`< /dev/null`) and keep the 20 minute cap. A background `codex exec` with stdin left open waits on it and never starts. Exit status 124 means the timeout fired: treat it as a Codex outage, retry once, then degrade to internal review with a ledger note. `TIMEOUT` comes back empty on a machine with neither `timeout` nor `gtimeout`. The review still runs, with no cap: note that in the ledger.

| Run | `FAMILY` | `EFFORT` |
|-----|----------|----------|
| First pass of a gate | `astra` | `high`, or `xhigh` for an L4 task or a gate that covers a surface on the project's `l4-examples` line |
| Re-review after a fix wave or a rebuttal | `sol` | `high` at every level, L4 included |

Astra runs once per gate, on the pass that reads the whole diff. It costs about the same per token as Sol and reads more: on the one gate run through both, the first pass took 6 points of a Plus plan's 5-hour Codex window on Astra at `high` and 16 at `xhigh`, against 3 on Sol at `high`. The re-review checks the fixes against the first pass's findings.

The first pass has no cheaper tier: this skill only fires where risk already justified it. If latency or usage matters, the lever is whether the gate runs (task-router's ladder), never how hard the first pass thinks.

`CODEX_MODEL` resolves to the newest model of the chosen family in the CLI's own model list. If it comes back empty (no cache yet, or no model of that family on this account), the `-m` flag drops out and Codex uses its configured default: note that in the ledger. Never write a versioned model name into this skill, a plan or a brief.

- Parse JSON; retry once on malformed output; then degrade to internal-review-only with a ledger note. Codex outage never blocks shipping.
- **Verify each blocking finding against the code before acting.** It is confirmed when it is true in the code and has a realistic trigger: something a user, an attacker, another system or ordinary failure (a crash, a retry, a restart, two requests at once) can bring about. An unmet acceptance criterion needs no trigger. Refuted → one written rebuttal with evidence.
- True but with no realistic trigger → advisory. Write down why the trigger can't happen in use. It starts no fix wave. In the table below it counts as refuted, and that reason is its rebuttal.
- **Sweep before the next pass.** For each confirmed finding, name the kind of fault in a few words ("input reaches a shell unquoted"), then search the whole diff and the code it touches for every other case. Fix them all in one wave, routed per task-router, and put each kind and the number of cases found in the ledger. If a later pass finds another case of a kind already swept, the search was too narrow: widen it. Without the sweep each pass finds one more case and the loop doesn't converge. One gate went 9, 4, 5, 6, and the sweep, run only after pass 3, found 36 cases at once.

## Loop cap and completion

A pass is one Codex run on the gate. After each pass, once its blocking findings are checked against the code, take the first row that matches:

| After pass N | Next |
|--------------|------|
| Codex raised again a blocking finding it already got a written rebuttal for | Stop. The user decides |
| Verdict `approve` | Codex is done. The gate still has to meet the last line of this section |
| No blocking finding in this pass, confirmed or refuted, touches money, stored data, secrets, access control, anything an attacker can use, or normal use, and either N is 2 or more or none was confirmed | Sweep, fix every case found and close the gate with no further pass. If the sweep finds a case that does touch one of those, run the next pass, up to pass 4. Tell the user at the merge what Codex has not re-read and what you refuted |
| N is 2 or more, and this pass has as many confirmed blocking findings as pass N-1, or more | Stop. The user decides |
| N is 4 | Stop. The user decides |
| None of the above | Sweep and fix wave for the confirmed findings, a rebuttal for the refuted ones, then pass N+1 |

Normal use is a path a user or a scheduled job takes without something else going wrong first. Passes 3 and 4 are for gates where the last pass still found a defect that matters, and fewer of them than the one before. A finding that comes back after a rebuttal is a disagreement, and another pass will not settle it.

- On a stop, present both positions with evidence. Record the user's override, the rationale, the findings still open and the number of confirmed blocking findings in each pass in the ledger/PR description. Never run a fifth pass.
- A gate passes when: internal review clean (≥80-confidence findings fixed), Codex verdict `approve` (or a close by the third row above, or a documented user override), tests green with captured output, and the human confirms the merge. Merges are always human-confirmed.

## Security

- Redact credentials/secrets from every input file before they enter the package (grep the diff for key patterns first: `API_KEY`, `SECRET`, `PASSWORD`, tokens).
- Codex is read-only, never merge-authorized, never orchestration-authorized.
