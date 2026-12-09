# Writing an adapter

An adapter turns your agent setup's logs into a [brain-sim/1](EVENT-FORMAT.md) document. That is all it does. The page handles regions, pathways, brightness and the replay.

There are three ways to feed brain-sim, from easiest to most built-in:

1. **Drag a JSON file onto the open page.** It is read in that tab and never uploaded.
2. **`python3 -m brainsim json FILE`** writes `web/data.js`, so the page opens on your data.
3. **A Python adapter in `brainsim/adapters/`** with its own subcommand, like the Claude Code one.

## The 40-line version

[`examples/my_agent_adapter.py`](../examples/my_agent_adapter.py) is a complete adapter for a made-up framework that logs one JSON line per step. Try it:

```sh
python3 examples/my_agent_adapter.py examples/sample-agent-log.jsonl > ~/my-hour.json
python3 -m brainsim json ~/my-hour.json && open web/index.html
```

It shows the whole pattern:

- **Map your step names to kinds.** `user_message → prompt`, `memory_lookup → recall`, `spawn → delegate`, and so on. Tool calls map to `act`, `read` or `search`, with a tool name from the known list. When a call fails, also emit an `error` event.
- **Copy only times, kinds and keys.** Your log has text in it: prompts, file names, commands. Never copy it. The normalizer drops unknown fields anyway, but an adapter that never reads text into an event cannot leak it.
- **Fill `setup` with what you know.** Report memory notes, hooks, guards and schedules. A region whose capability is 0 shows **dark**, with a card that says how to light it. This is how the picture tells you what your setup lacks.
- **Add a `baseline` if you can.** That is events per kind in a usual hour. With it, brightness means "busier or quieter than usual". Without it, regions are compared with each other.

## Mapping guide

| your setup has… | emit |
|---|---|
| a person's message | `prompt` |
| the agent's answer | `reply` |
| a plan, a to-do list, a task list update | `plan` |
| a command, edit, write, API call that changes something | `act` (+ `tool`, `ok`) |
| opening a file or page, a screenshot | `read` |
| grep, glob, web search, a vector search over code | `search` |
| a memory or note retrieved into context | `recall` |
| a memory or note written | `remember` |
| a memory marked important (a correction, a rule) | `flag` (alongside the recall/remember) |
| a retrieved note that links to other notes | `link` |
| a hook, callback or middleware that runs on its own | `hook` (+ `hook` name if it is one of the known ones) |
| a guard, policy or permission check that stops something | `block` |
| a failure, exception, timeout, interruption | `error` |
| a retry that worked after a failure | `correct` |
| a sub-agent or worker started | `delegate` (helper's own events use `agent: 1, 2…`) |
| a sub-agent's result returned | `report` |
| context summarized or compacted | `compact` |
| a cron job, timer or headless run starting | `schedule` |
| an outcome that differed from a recorded prediction | `surprise` |

## The Claude Code adapter, as a reference

`brainsim/adapters/claude_code.py` reads `~/.claude` read-only:

| source | becomes |
|---|---|
| `projects/*/*.jsonl` (sessions) | prompts, replies, tool calls by name, tool errors, blocked tools, compaction, interruptions |
| `projects/*/<session>/subagents/*.jsonl` | the helper agents' own steps (`agent: 1, 2…`) |
| hook attachments in transcripts | `hook` (and `block` for a blocking hook) |
| `Read`/`Write` of `…/memory/*.md` or `CLAUDE.md` | `recall` / `remember`, plus `flag` for `type: feedback` or IMPORTANT/NEVER/ALWAYS notes, plus `link` for notes with `[[links]]` |
| an error followed by the same tool succeeding within 5 min | `correct` |
| a headless run (`claude -p`, SDK) | its first message is a `schedule` |
| `settings.json` and `settings.local.json` | `hooks` (count), `guards` (PreToolUse hooks + `permissions.deny` rules) |
| `projects/*/memory/*.md`, `agents/*.md`, `skills/*/SKILL.md`, `scheduled-tasks/` | counts |
| the 7 days before the window (`--baseline-days`, 0 = none) | `baseline` |

It reads note files only to classify them (important? linked?). The text never leaves the function. Lines without a timestamp (titles, metadata) are skipped. A line that is not valid JSON, or is valid JSON of the wrong shape, is counted in the summary as a bad line, never fatal. An event's time is the line's own top-level `timestamp`, never one nested inside a tool's input. The tests build a fake install in the real transcript format, with planted personal data, and check exact counts and zero leaks: `tests/fixtures.py`.

**Known limits:** it cannot tell a cron job from a script that runs `claude -p`, so both show as "a scheduled job woke up". Memory recalled by a hook that injects text (rather than a `Read`) is not seen. MCP tool names (`mcp__…`) show as "an outside tool"; other names outside the known list show as "other" ("took an action"). A `settings.json` that cannot be read counts as no hooks, and the command says so.

## Testing your adapter

Run `python3 -m brainsim check my-hour.json`. It prints how many events it kept and what it dropped or renamed, with reasons, as counts only. A clean run drops nothing. Then open the page and press the arrow keys through the regions: every card says how many events lit it.
