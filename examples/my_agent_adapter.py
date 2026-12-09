#!/usr/bin/env python3
"""A complete adapter for a made-up agent framework, in about 40 lines. Copy it and change MAP and read_log().

The made-up framework writes one JSON line per step, like:
  {"ts": 1767268800.5, "run": "r-17", "step": "tool_call", "tool": "shell", "status": "failed"}

usage: python3 examples/my_agent_adapter.py examples/sample-agent-log.jsonl > my-hour.json
       python3 -m brainsim json my-hour.json      (or drag my-hour.json onto the open page)
"""
import json
import sys
import time

# your framework's step names -> brain-sim kinds (docs/EVENT-FORMAT.md)
MAP = {'user_message': 'prompt', 'assistant_message': 'reply', 'plan': 'plan', 'memory_lookup': 'recall',
       'memory_write': 'remember', 'spawn': 'delegate', 'subtask_done': 'report', 'cron_start': 'schedule'}
TOOLS = {'shell': ('act', 'Bash'), 'edit_file': ('act', 'Edit'), 'open_file': ('read', 'Read'), 'grep': ('search', 'Grep')}


def read_log(path):
    with open(path) as fh:
        for ln in fh:
            if ln.strip():
                yield json.loads(ln)


def convert(path, now=None, window=3600):
    events = []
    for s in read_log(path):
        base = {'t': s['ts'], 'session': s['run'], 'agent': s.get('depth', 0)}   # 'run' is replaced by 1, 2, 3 later
        if s['step'] == 'tool_call':
            kind, tool = TOOLS.get(s['tool'], ('act', 'other'))
            ok = s.get('status') != 'failed'
            events.append({**base, 'kind': kind, 'tool': tool, 'ok': ok})
            if not ok:
                events.append({**base, 'kind': 'error', 'tool': tool})
        elif s['step'] in MAP:
            events.append({**base, 'kind': MAP[s['step']]})
        # anything else (and every text field in the log) is simply not copied
    now = now or (max(e['t'] for e in events) if events else time.time())   # the window ends at the last step
    return {'format': 'brain-sim/1', 'generated': now, 'window': window, 'events': events,
            'setup': {'memoryNotes': 1, 'hooks': 0, 'schedules': 1}}


if __name__ == '__main__':
    if len(sys.argv) == 2 and sys.argv[1] in ('-h', '--help'):
        print(__doc__)
        sys.exit(0)
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    json.dump(convert(sys.argv[1]), sys.stdout, indent=1)
