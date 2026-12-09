"""The brain-sim event format (brain-sim/1): the one contract between adapters and the page.

Privacy by construction: a normalized document holds only numbers, booleans and words from the fixed
vocabularies below. Free text (prompts, file paths, commands, tool output, note contents) has no field to
live in, so it cannot reach the page. Anything outside the schema is dropped, never passed through.
See docs/EVENT-FORMAT.md for the full description.
"""
import calendar
import math
import re
import time
from datetime import datetime

FORMAT = 'brain-sim/1'

KINDS = (
    'prompt',    # a person sent a message
    'reply',     # the agent answered in words
    'plan',      # the agent wrote or updated its plan / to-do list
    'act',       # a tool that changes something ran (shell, edit, write, outside tool)
    'read',      # a tool that looks at something ran (read a file, fetch a page)
    'search',    # a tool that finds things ran (grep, glob, web search)
    'recall',    # a long-term memory note was read into a session
    'remember',  # a long-term memory note was written
    'flag',      # a note marked important (a correction, a hard rule) was recalled or written
    'link',      # a recalled note linked to other notes
    'hook',      # a hook (reflex) ran
    'block',     # a guard stopped an action (blocking hook, denied permission)
    'error',     # something failed (tool error, API error, interruption)
    'correct',   # after an error, the same tool was retried and succeeded
    'delegate',  # work was handed to a helper agent
    'report',    # a helper agent reported back
    'compact',   # the agent summarized its own context
    'schedule',  # a scheduled or headless job woke up
    'surprise',  # an outcome differed from a recorded prediction
)

# Tool names the page may show. Anything else becomes 'outside' (an MCP or custom tool) or 'other'.
TOOLS = (
    'Bash', 'Edit', 'Write', 'MultiEdit', 'NotebookEdit', 'Read', 'Grep', 'Glob', 'LS', 'WebFetch', 'WebSearch',
    'TodoWrite', 'Task', 'Agent', 'ToolSearch', 'Skill', 'BashOutput', 'KillShell', 'ExitPlanMode', 'EnterPlanMode',
    'TaskCreate', 'TaskUpdate', 'TaskList', 'TaskGet', 'TaskStop', 'NotebookRead', 'outside', 'other',
)

HOOK_EVENTS = (
    'SessionStart', 'SessionEnd', 'UserPromptSubmit', 'PreToolUse', 'PostToolUse', 'PostToolUseFailure', 'Stop',
    'SubagentStart', 'SubagentStop', 'Notification', 'PreCompact', 'PostCompact', 'PermissionRequest', 'other',
)

SETUP_KEYS = ('memoryNotes', 'importantNotes', 'linkedNotes', 'hooks', 'guards', 'schedules', 'agents', 'skills', 'predictions')
SOURCES = ('demo', 'claude-code', 'json')
MAX_EVENTS = 6000
MAX_SESSIONS = 99


class FormatError(ValueError):
    pass


ISO = re.compile(r'^([0-9]{4})-([0-9]{2})-([0-9]{2})(?:[Tt ]([0-9]{2}):([0-9]{2})(?::([0-9]{2})(?:[.,]([0-9]+))?)?)?[ \t]*([Zz]|[+-][0-9]{2}(?::?[0-9]{2})?)?$')
YEAR_MIN, YEAR_MAX = 946684800, 4102444800        # 2000-01-01 .. 2100-01-01: anything outside is a mistake, not a date


def to_unix(v):
    """Unix seconds, unix milliseconds, or ISO 8601 (any number of fraction digits; Z, +hh:mm or +hhmm; no zone = UTC;
    a date alone = UTC midnight). The page parses times with the same rules (web/app.js toUnix)."""
    if isinstance(v, bool):
        raise FormatError('time must be a number or an ISO 8601 string')
    if isinstance(v, (int, float)):
        try:
            f = float(v)
        except OverflowError:
            raise FormatError('time is too large') from None
        if not math.isfinite(f):
            raise FormatError('time is not finite')
        f = f / 1000.0 if f > 1e11 else f
    elif isinstance(v, str):
        m = ISO.match(v.strip(' \t\r\n'))
        if not m:
            raise FormatError('time string is not ISO 8601')
        y, mo, d, h, mi, sec, frac, tz = m.groups()
        try:
            base = calendar.timegm((int(y), int(mo), int(d), int(h or 0), int(mi or 0), int(sec or 0), 0, 0, 0))
            datetime(int(y), int(mo), int(d), int(h or 0), int(mi or 0), int(sec or 0))   # rejects month 13, Feb 30 ...
        except ValueError:
            raise FormatError('time string is not a real date') from None
        f = base + (float('0.' + frac) if frac else 0.0)
        if tz and tz not in 'Zz':
            sign = -1 if tz[0] == '+' else 1
            digits = tz[1:].replace(':', '')
            f += sign * (int(digits[:2]) * 3600 + int(digits[2:4] or 0) * 60)
    else:
        raise FormatError('time must be a number or an ISO 8601 string')
    if not YEAR_MIN <= f <= YEAR_MAX:
        raise FormatError('time is outside 2000-2100')
    return f


def r2(x):
    """Round half up on the binary value, exactly as the page does (Math.round(x * 100) / 100)."""
    return math.floor(x * 100 + 0.5) / 100


def r3(x):
    return math.floor(x * 1000 + 0.5) / 1000


def _num(v):
    """A finite float, or None. Huge integers and non-numbers are None."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        f = float(v)
    except OverflowError:
        return None
    return f if math.isfinite(f) else None


def _int(v, lo, hi, default):
    f = _num(v)
    return default if f is None else max(lo, min(hi, int(f)))


def normalize(doc, now=None):
    """Validate any brain-sim/1 document and return a clean copy holding only schema fields.

    Unknown kinds, tools and hook names are mapped to safe values or dropped; strings never pass through.
    Returns (clean_doc, notes) where notes lists what was dropped (counts only)."""
    if not isinstance(doc, dict):
        raise FormatError('the document must be a JSON object')
    fmt = doc.get('format', FORMAT)
    if fmt != FORMAT:
        raise FormatError(f'unknown format {fmt!r}; expected {FORMAT!r}')
    generated = to_unix(doc['generated']) if 'generated' in doc else (now if now is not None else time.time())
    window = _int(doc.get('window', 3600), 60, 7 * 86400, 3600)
    notes = {'dropped_kind': 0, 'dropped_time': 0, 'outside_window': 0, 'tool_renamed': 0, 'capped': 0, 'sessions_merged': 0}
    raw = doc.get('events', [])
    if not isinstance(raw, list):
        raise FormatError('events must be a list')
    if 'format' in doc and doc['format'] != FORMAT:
        raise FormatError(f'unknown format; expected {FORMAT!r}')
    sessions = {}
    out = []
    for e in raw:
        if not isinstance(e, dict) or e.get('kind') not in KINDS:
            notes['dropped_kind'] += 1
            continue
        try:
            t = to_unix(e.get('t'))
        except FormatError:
            notes['dropped_time'] += 1
            continue
        if t > generated + 1 or t < generated - window:
            notes['outside_window'] += 1
            continue
        s = e.get('session', 1)
        if isinstance(s, str):
            key = ('string', s)
        elif _num(s) is not None:
            key = ('number', _num(s))          # 2 and 2.0 are one session, 1 and "1" are two: the same rule as the page
        else:
            key = ('number', 1.0)
        if key not in sessions:
            sessions[key] = min(len(sessions) + 1, MAX_SESSIONS)   # pseudonymize: 1, 2, 3 in order of first appearance
            if len(sessions) > MAX_SESSIONS:
                notes['sessions_merged'] += 1                      # session 100 and later all show as session 99
        ev = {'t': r2(t), 'kind': e['kind'], 'session': sessions[key], 'agent': _int(e.get('agent', 0), 0, 99, 0)}
        if 'tool' in e:
            tool = e['tool'] if e['tool'] in TOOLS else ('outside' if isinstance(e['tool'], str) and e['tool'].startswith('mcp__') else 'other')
            if tool != e['tool']:
                notes['tool_renamed'] += 1
            ev['tool'] = tool
        if 'hook' in e:
            ev['hook'] = e['hook'] if e['hook'] in HOOK_EVENTS else 'other'
        if isinstance(e.get('ok'), bool):
            ev['ok'] = e['ok']
        out.append(ev)
    out.sort(key=lambda x: x['t'])
    counts = {}
    for ev in out:                     # true totals per kind, counted BEFORE any thinning, so cards never undercount
        counts[ev['kind']] = counts.get(ev['kind'], 0) + 1
    c0 = doc.get('counts') if isinstance(doc.get('counts'), dict) else {}
    for k in KINDS:                    # a document that was already thinned keeps its true totals
        v = _num(c0.get(k))
        if v is not None and v > counts.get(k, 0):
            counts[k] = min(10 ** 9, int(v))
    if len(out) > MAX_EVENTS:      # thin evenly across the whole window (the page does the same)
        notes['capped'] = len(out) - MAX_EVENTS
        step = len(out) / MAX_EVENTS
        out = [out[int(i * step)] for i in range(MAX_EVENTS)]
    setup = {}
    s0 = doc.get('setup') if isinstance(doc.get('setup'), dict) else {}
    for k in SETUP_KEYS:
        v = s0.get(k)
        if isinstance(v, bool):
            setup[k] = int(v)
        elif _num(v) is not None:
            setup[k] = max(0, min(10 ** 9, int(_num(v))))
    baseline = {}
    b0 = doc.get('baseline') if isinstance(doc.get('baseline'), dict) else {}
    for k, v in b0.items():
        if k in KINDS and _num(v) is not None and _num(v) >= 0:
            baseline[k] = r3(min(_num(v), 1e9))
    src = doc.get('source') if doc.get('source') in SOURCES else 'json'
    clean = {'format': FORMAT, 'source': src, 'generated': r2(generated), 'window': window,
             'setup': setup, 'baseline': baseline, 'sessions': min(max(len(sessions), _int(doc.get('sessions'), 0, MAX_SESSIONS, 0)), MAX_SESSIONS), 'counts': counts, 'events': out}
    return clean, notes
