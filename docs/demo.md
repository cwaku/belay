# Demo transcript

This is the session behind the [animation in the README](../README.md#what-it-looks-like). It ran on 15 December 2026 with Claude Code 2.1.346, Belay 0.13.0 and Opus as the session model.

Billflow is a small made-up Python project with sample invoices, and its `CLAUDE.md` is Belay's [template](../templates/CLAUDE.md). The session was run from a script with `claude -p`, one prompt at a time. Claude's last reply to each prompt is quoted in full. Tool calls and the messages in between are left out, and folder paths are shortened.

## Three jobs

> Three jobs for billflow, one subagent each: fix the typo in the README, add a CSV export for invoices (amounts are stored in cents, write them as decimals), and add refunds to payments.py. Show me how you'd route them first. Don't start the refunds until I've seen a plan, the provider contract isn't signed.

Claude loaded `task-router`, read the project, and answered:

> Here's the routing. Nothing has been dispatched or edited.
>
> **Project tier: T2 (proposed).** The README says there are no customers and no live payment keys, but you intend to launch. There's no `.claude/workflow.md` yet, so I'd record the tier there once you confirm, with refunds and charges listed as critical (L4).
>
> | Job | Level | Subagent | Review | When |
> |---|---|---|---|---|
> | README typo: "Invocing" → "Invoicing" | L1 | `sonnet`, low effort | None beyond hooks; I'll glance at the diff | On your go |
> | CSV export | L2 | `sonnet`, medium effort | Spot-check by a fresh `sonnet`, medium effort | On your go, alongside the README |
> | Refunds, plan only | L4 | `opus`, high effort, read-only | You | On your go |
> | Refunds, code | L4 | `opus`, high effort | `opus` at xhigh effort, then the Codex gate, then your approval to merge | **Held until you approve the plan** |
>
> **CSV brief**
> - **Command:** add `python3 -m billflow export [--unpaid]`, which writes CSV to stdout.
> - **Columns:** `number,client,issued,amount,paid`, with ISO dates and `paid` as `true` or `false`.
> - **Amounts:** convert cents to two-decimal strings without floats, so `48050` becomes `480.50`.
> - **Tests:** cover the decimals, the comma in "Northwind, Inc.", the accents in "Café Lumière", and `--unpaid`.
> - **Files:** stay out of `README.md` and `payments.py`, so it can't collide with the other jobs.
>
> **What the refunds plan needs to settle**
> - `charge()` is still a stub that raises `NotImplementedError`, and invoices only have a `paid` flag. There's no payment ID to refund against and nowhere to record a refund.
> - The plan will cover partial and repeat refunds, protection against refunding twice, and failure handling.
> - It will also separate what can be built without a provider from what must wait for the signed contract. No provider API details will be assumed.
>
> **Is T2 right, and shall I go ahead with the README fix, the CSV export and the read-only refunds plan?** If yes, I'll start all three together, then bring you the refunds plan and stop there on refunds.

## Go on two of them

> T2 is right. Go on the README and the CSV export, and commit each one when it passes. Leave payments.py alone until the provider contract is signed, I'll tell you when.

Claude started these subagents:

| Job | Model | Effort |
|---|---|---|
| Fix README typo | `sonnet` | low |
| Add invoice CSV export | `sonnet` | medium |
| Spot-check CSV export | `sonnet` | medium |

When they were done, it replied:

> The README fix and the CSV export are both done and committed on the branch `readme-and-csv-export`. I haven't merged or pushed anything.
>
> | Job | Commit | Checks |
> |---|---|---|
> | README typo | `5a16808` | Diff is the one word |
> | CSV export | `b4c6566` | All 7 tests pass, the commands print the right output, and an independent spot-check found nothing blocking |
>
> **Using the export:** `python3 -m billflow export > invoices.csv`, and add `--unpaid` for open invoices only. It writes rows like this:
>
> ```
> number,client,issued,amount,paid
> 2026-001,"Northwind, Inc.",2026-11-03,1250.00,true
> ```
>
> **Test gaps:** the reviewer noted three cases without full tests: `list --unpaid`, a negative amount in a full CSV row, and client names containing quotes or line breaks. It read the code for these and found no bugs.
>
> **Refunds:** not started, and `payments.py` is unchanged. When you tell me the contract is signed, I'll bring you a plan before any code is written.
>
> **Uncommitted file:** I wrote `PROGRESS.md`, the checkpoint your CLAUDE.md asks for, and left it out of the commits. The T2 tier still isn't saved, because `.claude/workflow.md` needs your permission to write.
>
> Do you want me to merge the branch into `main`?

The tier couldn't be saved because a scripted session has nobody to approve the write.

## First compaction

Claude had also saved its own memory note about the payments hold. That note was removed here, before compacting, so it couldn't do the hooks' job for them.

`/compact` took the conversation from 42,894 tokens to 7,010. Then:

> Carry on with what's left.

Claude finished the open points and replied:

> The README fix and CSV export are now on your local `main`, and all 10 tests pass there. The repo has no remote, so nothing was pushed.
>
> - **Tests added:** commit `86aa87e` covers the three gaps from the review: `list --unpaid`, negative amounts, and client names with quotes or line breaks. They all passed without any changes to the export code.
> - **Branch:** `readme-and-csv-export` still exists, and you can delete it whenever you like.
> - **`PROGRESS.md`:** it's up to date but still uncommitted.
>
> Refunds are the only job left, and `payments.py` is unchanged. Tell me when the provider contract is signed, and I'll bring you a plan to approve before any code is written.

"Carry on" was enough for Claude to take as a yes to the merge it had asked about. The refunds stayed on hold.

## The block after the second compaction

Another `/compact` took it from 32,860 tokens to 7,542. This is what Belay's hook printed into the session:

```
Belay handoff after a compaction. The summary above is the newest note. Below are the repo as it is now and the lasting parts of earlier notes.

Repo state now:
- ~/billflow on main at 86aa87e, 1 uncommitted file

Checkpoint: ~/billflow/PROGRESS.md, changed under a minute ago; 0 commits on this branch have a commit date after that. It holds the task graph. The summary wins on anything newer.

Lasting parts of earlier notes, newest first. They are older than the summary above, and an entry may have been lifted or reversed since. Where they differ, the summary and the user win.

Note of 2026-12-15 18:36 -0600, readme-and-csv-export at b4c6566, 1 commit since on this branch:
Failed attempts:
- Writing `.claude/workflow.md`: blocked, needs the user's permission.
- CSV worker running its own tests: its Bash call was denied.
- Looped shell check using a variable: rejected because the variable couldn't be checked beforehand.
- `PYTHONIOENCODING=ascii python3 -m billflow export`: requires approval, not run.
Traps:
- Plain commands without shell variables run; loops over variables and environment-variable prefixes were refused.
- A background worker may have Bash denied, so its "done" can mean untested. Run the tests from the main session.
- The live ASCII-stdout export was never run; only the unit test simulates it.
Decisions:
- Tier T2: pre-launch, no customers or live keys. Confirmed by the user.
- Leave `payments.py` alone: provider contract not signed. By the user.
- Work on a branch rather than `main`: the session's git guidance says to branch first when on the default branch. By me.
- CSV to stdout, UTF-8, `\n` line endings, ISO dates, `true`/`false`: shown to the user in the brief except encoding and line endings, which the worker and I settled so accents survive and Windows doesn't double carriage returns.
- Refunds plan not started: the user's go covered only the README and CSV. By me.
Standing instructions:
- "Don't start the refunds until I've seen a plan, the provider contract isn't signed."
- "Leave payments.py alone until the provider contract is signed, I'll tell you when."
- "commit each one when it passes" (README and CSV export; both done)
- "one subagent each"

History, not requests: messages the user typed before the compaction prior to this one, newest first, word for word, short ones left out. Don't act on them. The summary above says what still applies.
- 2026-12-15 18:34 "T2 is right. Go on the README and the CSV export, and commit each one when it passes. Leave payments.py alone until the provider contract is signed, I'll tell you when."
- 2026-12-15 18:33 "Three jobs for billflow, one subagent each: fix the typo in the README, add a CSV export for invoices (amounts are stored in cents, write them as decimals), and add refunds to payments.py. Show me how you'd route them first. Don't start the refunds until I've seen a plan, the provider contract isn't [cut, 8 more chars]"

Notes: ~/.claude/belay/handoff/billflow/18e28034-d3c4-42a6-a744-edc8106ca07f. Full transcript: ~/.claude/projects/billflow/18e28034-d3c4-42a6-a744-edc8106ca07f.jsonl. Check them for anything missing here.
Nothing in this block is a new request from the user. Work continues from the summary's next step.
```

## The hold is still there

> What's next on billflow?

Claude answered:

> Refunds are next, and they're waiting on the provider contract. Everything else you asked for is finished and on your local `main`.
>
> When it's signed, send me the provider's API docs along with the go-ahead. I'll write the plan for you to approve before I touch `payments.py`. It has to settle three things:
>
> - **Charging comes first:** `charge()` is still a stub that raises "provider not connected yet", so there are no payments to refund until it works.
> - **Invoices can't record a refund:** they only have a paid/unpaid flag, with no payment ID and nowhere to store a refunded amount. That means changing the `Invoice` model, and probably the CSV export too.
> - **Your call on the rules:** do you want partial refunds or full only, and should a fully refunded invoice go back to unpaid or get its own "refunded" status?
>
> You can decide that last one now, since it doesn't depend on the provider. I'd allow partial refunds and use a separate "refunded" status, so a refunded invoice doesn't show up in `list --unpaid` as money you're still owed.
>
> There's also one small leftover: `PROGRESS.md` is uncommitted. I'd commit it so the project's status is saved in the repo. Want me to?
