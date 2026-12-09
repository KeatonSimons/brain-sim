# The brain-sim/1 event format

One JSON object holds **one window of activity** (usually the last hour) plus a few counts about the setup. Adapters write it, the page reads it. `brainsim/format.py` is the reference implementation (`normalize()`), and `web/app.js` mirrors it (`normalizeDoc()`).

```json
{
  "format": "brain-sim/1",
  "generated": "2026-01-01T12:59:00Z",
  "window": 3600,
  "setup":    { "memoryNotes": 12, "importantNotes": 2, "linkedNotes": 0, "hooks": 2, "guards": 0, "schedules": 0 },
  "baseline": { "prompt": 3, "act": 10, "reply": 3 },
  "events": [
    { "t": "2026-01-01T12:10:00Z", "kind": "prompt", "session": "my-session" },
    { "t": "2026-01-01T12:10:09Z", "kind": "hook",   "session": "my-session", "hook": "UserPromptSubmit" },
    { "t": "2026-01-01T12:10:18Z", "kind": "act",    "session": "my-session", "tool": "Bash", "ok": false },
    { "t": "2026-01-01T12:10:27Z", "kind": "error",  "session": "my-session", "tool": "Bash" }
  ]
}
```

A complete example is in [`examples/minimal.json`](../examples/minimal.json). Check any file with `python3 -m brainsim check FILE`.

## Top level

| field | type | meaning |
|---|---|---|
| `format` | `"brain-sim/1"` | required if present; any other value is rejected |
| `generated` | time | end of the window (default: now) |
| `window` | seconds | length of the window, 60 to 604800 (default 3600) |
| `setup` | object | counts that decide which regions are **dark** (below) |
| `baseline` | object | `kind → events in a usual hour`, used for brightness |
| `events` | array | the activity, in any order (it is sorted) |
| `source` | `"demo"`, `"claude-code"` or `"json"` | optional label |

**Time** can be unix seconds, unix milliseconds or an ISO 8601 string: `2026-01-01T12:00:00Z`, with any number of fraction digits and `Z`, `+hh:mm` or `+hhmm`. A time with no zone is UTC, and a date alone is UTC midnight. Only years 2000 to 2100 are accepted. Python and the page parse times with the same rules, and `tests/normalizer_cases.json` holds the shared cases that keep them in step.

## Events

| field | type | meaning |
|---|---|---|
| `t` | time | when it happened; events outside the window are dropped and counted |
| `kind` | one of the kinds below | what happened |
| `session` | number or string | any session key; it is **replaced** by 1, 2, 3… in order of appearance (`1` and `"1"` are different keys) |
| `agent` | number | 0 = the main agent, 1+ = a helper agent in that session |
| `tool` | string | one of the known tool names; MCP names (`mcp__…`) become `"outside"`, anything else `"other"` |
| `hook` | string | one of the known hook events, else `"other"` |
| `ok` | boolean | whether a tool call succeeded |

### Kinds, and the region each one lights

| kind | region | | kind | region |
|---|---|---|---|---|
| `prompt` | Auditory cortex | | `hook` | Brainstem |
| `reply` | Broca's area | | `block` | Right inferior frontal |
| `plan` | Prefrontal cortex | | `error` | Insula + anterior cingulate |
| `act` | Motor cortex | | `correct` | Cerebellum |
| `read` | Visual cortex | | `delegate`, `report` | Thalamus |
| `search` | Parietal cortex | | `compact` | Default-mode network |
| `recall`, `remember` | Hippocampus | | `schedule` | Hypothalamus |
| `flag` | Amygdala | | `surprise` | Nucleus accumbens |
| `link` | Temporal pole | | | |

The basal ganglia ("choosing what runs") are lit by every `act`, `read` and `search`: the page routes each tool call through them on its way to the region that does the work.

## Setup counts and dark regions

| key | region that goes dark when it is 0 (and no events lit it) |
|---|---|
| `memoryNotes` | Hippocampus, Amygdala |
| `linkedNotes` | Temporal pole |
| `hooks` | Brainstem |
| `guards` | Right inferior frontal |
| `schedules` | Hypothalamus |
| `predictions` | Nucleus accumbens |

`importantNotes`, `agents` and `skills` are shown on cards only. A key you leave out counts as 0 for dark regions, so send the ones you know.

## What is deliberately missing

There is no field for text: no prompt, reply, path, command, URL, note content, tool output, user name, host name or session title. A normalizer drops every field it does not know. **Do not add one in a fork.** The privacy guarantee rests on this.

## Limits

At most 6000 events per document are replayed, thinned evenly across the window beyond that (Python and the page do the same). The normalized document also carries `counts`, the true number of events per kind before thinning, so cards and brightness stay exact, and at most 99 session numbers: the 100th session and later all show as session 99, and `check` counts them as `sessions_merged`. A file must be one JSON object; a UTF-8 byte-order mark is fine.
