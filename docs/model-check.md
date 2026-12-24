# Model check

A subagent doesn't always run on the model it asked for. Claude Code can move a request to another model when a safety classifier flags it, and to a fallback model you've set when the first one is overloaded. The subagent's report reads the same either way, so the session that routed the work can't tell.

Belay checks each subagent when it stops. It reads the subagent's transcript and looks for three things:

- a reply that came from a different model than the one requested
- replies from more than one model in the same run
- a reply the model refused

When it finds one, two things happen.

1. It hands Claude Code a warning for you:

   ```
   Belay: subagent general-purpose (a1b2c3) did not run as routed. Asked for claude-opus-5-6, but 3 of 5 replies came from claude-opus-4-8.
   ```

2. When the main session next finishes a turn, it gets the same line. It's told to tell you, and not to count that work as done by the model it asked for: it should run the work again or say which model did it.

A clean run prints nothing.

The model asked for comes from the first request in the subagent's transcript. Claude Code also writes a requested model on each reply, but after a fallback that field names the fallback model, so the check can't rely on it alone. A reply is flagged when its model differs from either one.

## What was checked

On the author's machine, with Claude Code 2.1.357:

- In a real session, both hooks ran, and a subagent that got the model it asked for produced no output.
- In a real session with a made-up line waiting, the main session got the line once, reported it, and stopped.
- The check stayed quiet on 8 real subagent transcripts. It flagged a copy of one after 5 of its lines were edited to name another model.
- Against a mock API on localhost that answers the first request with a model-not-found error, Claude Code fell back from `claude-opus-5-6` to `claude-opus-4-8`. The check flagged the subagent, and the main session got the line once.
- Against the same mock, a subagent that fell back partway through a run was flagged: 1 of its 2 replies came from the fallback model.
- With 4 subagent checks and 2 reports running at once, 600 warnings were written and 600 were delivered, in each of three runs.

No real fallback has been caught yet, because none happened. A mock API makes Claude Code treat the connection as a gateway, so a fallback on Anthropic's own API may be recorded differently.

The refusal check has not fired on anything Claude Code wrote. In the mock runs, a refusal that ended the subagent didn't run the `SubagentStop` hook at all, and the main session got an API error instead. When a fallback model answered a refused request, the transcript kept only the fallback's reply, and the run was flagged as a model change.

## Limits

- The warning in step 1 may not show in the main conversation. In a mock run it was stored in the subagent's own transcript. The line the main session gets at the end of its turn is the one to count on.
- In `claude -p`, the line for the main session adds a turn, and the printed result is that turn's reply.
- The check compares the model requested with the model that answered. If `opus` points at an older version on your machine, both sides agree and nothing is flagged.
- Only model IDs that start with `claude-` are compared. IDs in another form, such as `us.anthropic.claude-...`, are skipped. A refusal is counted whatever its model ID.
- A transcript with no request line falls back to the requested model on each reply, which misses a fallback on the first request.
- The main session isn't checked. Claude Code shows its own notice when it switches that one.
- Claude Code's transcript format is internal and can change. If it does, the check goes quiet. It never blocks a subagent or a turn.
- A subagent that is resumed and stops again is checked again, so the same subagent can be reported twice with different counts.
- A subagent resumed after an alias such as `opus` has moved to a newer model is flagged, and the line says it asked for the older one. The model asked for is read once, from the first request.
- One message to the main session holds about 7,800 bytes. Lines past that wait for the end of the next turn, and the message says how many.
- A hook waits up to 3 seconds for another hook to finish with the waiting file. After that the check still warns you but leaves no line for the main session, and the report tries again at the end of the next turn.
- On a system with no file lock (Windows, or a filesystem that refuses `flock`), a line added while the report runs can be lost. That path is tested with a stand-in and has not run on Windows.
- Without python3, nothing is checked.

The line for the main session waits in `~/.claude/belay/handoff/model-check/<session>.txt`, or wherever `CLAUDE_CONFIG_DIR` or `BELAY_HANDOFF_DIR` put the handoff folder. It's deleted as it's handed over. One that is never handed over is deleted after 7 days. Errors go to `errors.log` in the `handoff` folder.

## Stopping the switch

To make Claude Code ask before it switches models on a flagged request, set `"switchModelsOnFlag": false` in your `settings.json`. Claude Code's [docs](https://code.claude.com/docs/en/model-config#automatic-model-fallback) say a flagged subagent then fails with an error and doesn't run on the fallback model. That wasn't tested here.
