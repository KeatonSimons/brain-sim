"""Adapter: a Claude Code install (default ~/.claude) -> brain-sim/1 events.

Read-only. It opens:
  * projects/*/*.jsonl                      session transcripts (only lines inside the window, plus the baseline days)
  * projects/*/<session>/subagents/*.jsonl  helper-agent transcripts
  * projects/*/memory/*.md                  memory notes (only to count them and to tell a note's type)
  * settings.json, settings.local.json      hooks and permission deny rules (counted, never copied)
  * agents/*.md, skills/*/                  counted
  * scheduled-tasks/                        counted (directory names only), unless schedules=False

What leaves: event kinds, times, tool names from a fixed list, hook event names from a fixed list, and counts.
No prompt, reply, path, command, note text or tool output is ever put in an event (there is no field for it).
"""
import glob
import json
import os
import re
import time
from datetime import datetime

from ..format import FORMAT, HOOK_EVENTS, TOOLS, normalize

READ_TOOLS = {'Read', 'WebFetch', 'NotebookRead', 'BashOutput', 'TaskGet', 'TaskList'}
SEARCH_TOOLS = {'Grep', 'Glob', 'LS', 'WebSearch', 'ToolSearch'}
PLAN_TOOLS = {'TodoWrite', 'TaskCreate', 'TaskUpdate', 'ExitPlanMode', 'EnterPlanMode'}
AGENT_TOOLS = {'Task', 'Agent'}
WRITE_TOOLS = {'Write', 'Edit', 'MultiEdit', 'NotebookEdit'}
MCP_READ = re.compile(r'(read|get|list|search|find|fetch|screenshot|query|view)', re.I)
BLOCKED = re.compile(r"^\s*(?:<tool_use_error>)?\s*(?:Blocked\b|Permission for this action was denied|The user doesn't want to proceed|.{0,40}hook.{0,40}block)", re.I)
INTERRUPT = re.compile(r'^\[Request interrupted by user', re.I)
TS = re.compile(r'"timestamp"\s*:\s*"([0-9T:.\-+Z]+)"')     # a fast pre-filter only; the event time is the parsed top-level key
IMPORTANT = re.compile(r'^\s*(type:\s*feedback|.*\bIMPORTANT\b|.*\bNEVER\b|.*\bALWAYS\b)', re.M)
LINK = re.compile(r'\[\[[^\]\n]{1,80}\]\]')


def _ts(s):
    try:
        return datetime.fromisoformat(s.replace('Z', '+00:00')).timestamp()
    except (ValueError, AttributeError):
        return None


def _tool_kind(name):
    if name in AGENT_TOOLS:
        return 'delegate'
    if name in PLAN_TOOLS:
        return 'plan'
    if name in READ_TOOLS:
        return 'read'
    if name in SEARCH_TOOLS:
        return 'search'
    if name.startswith('mcp__'):
        return 'read' if MCP_READ.search(name.split('__')[-1]) else 'act'
    return 'act'


def _tool_name(name):
    if name in TOOLS:
        return name
    return 'outside' if name.startswith('mcp__') else 'other'


class NoteIndex:
    """Knows which files are memory notes and what kind they are. Reads note text only to classify it."""

    def __init__(self, claude_dir):
        self.notes = {}
        for p in glob.glob(os.path.join(glob.escape(claude_dir), 'projects', '*', 'memory', '*.md')):
            if os.path.basename(p) == 'MEMORY.md':
                continue
            try:
                with open(p, errors='ignore') as fh:
                    head = fh.read(4000)
            except OSError:
                continue
            self.notes[os.path.realpath(p)] = (bool(IMPORTANT.search(head)), bool(LINK.search(head)))

    def is_memory_path(self, path):
        if not isinstance(path, str):
            return False
        p = path.replace('\\', '/')
        return '/memory/' in p and p.endswith('.md') or p.endswith('/CLAUDE.md') or p == 'CLAUDE.md'

    def info(self, path):
        try:
            return self.notes.get(os.path.realpath(os.path.expanduser(path)), (False, False))
        except (TypeError, ValueError):
            return (False, False)

    def counts(self):
        return {'memoryNotes': len(self.notes), 'importantNotes': sum(1 for a, _ in self.notes.values() if a),
                'linkedNotes': sum(1 for _, b in self.notes.values() if b)}


def _setup(claude_dir, notes, schedules=True, stats=None):
    hooks = guards = 0
    for name in ('settings.json', 'settings.local.json'):
        path = os.path.join(claude_dir, name)
        if not os.path.lexists(path):
            continue                     # absent is fine; a dangling link is NOT absent, so it is reported below
        try:
            with open(path) as fh:
                s = json.load(fh)
        except (OSError, ValueError, RecursionError):
            s = None
        if not isinstance(s, dict):      # unreadable or the wrong shape: counted as no hooks, never a crash, and SAID
            if stats is not None:
                stats.setdefault('settings_unreadable', []).append(name)
            continue
        events = s.get('hooks') if isinstance(s.get('hooks'), dict) else {}
        for event, matchers in events.items():
            for m in matchers if isinstance(matchers, list) else []:
                hs = m.get('hooks') if isinstance(m, dict) else None
                n = sum(1 for h in hs if isinstance(h, dict)) if isinstance(hs, list) else 0
                hooks += n
                if event == 'PreToolUse':
                    guards += n
        perms = s.get('permissions') if isinstance(s.get('permissions'), dict) else {}
        deny = perms.get('deny')
        guards += len(deny) if isinstance(deny, list) else 0
    setup = {**notes.counts(), 'hooks': hooks, 'guards': guards,
             'agents': len(glob.glob(os.path.join(glob.escape(claude_dir), 'agents', '*.md'))),
             'skills': len(glob.glob(os.path.join(glob.escape(claude_dir), 'skills', '*', 'SKILL.md'))), 'predictions': 0}
    if schedules:
        d = os.path.join(claude_dir, 'scheduled-tasks')
        setup['schedules'] = len([x for x in os.listdir(d) if not x.startswith('.')]) if os.path.isdir(d) else 0
    return setup


def _content_text(c):
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return ' '.join(b.get('text', '') for b in c if isinstance(b, dict) and isinstance(b.get('text'), str))
    return ''


def parse_transcript(path, since, until, notes, session_key, agent=0, stats=None):
    """Yield raw events (dicts) from one transcript file, only for lines timed inside [since, until]."""
    pending = {}            # tool_use id -> (tool name, kind, memory path or None)
    last_fail = {}          # tool name -> time of its last failure
    state = {'prompted': False, 'headless': None}
    out = []
    try:
        fh = open(path, errors='ignore')
    except OSError:
        if stats is not None:
            stats['unreadable'] += 1
        return out
    with fh:
        for ln in fh:
            stamps = [_ts(x) for x in TS.findall(ln)]
            if not stamps or all(x is None or x < since for x in stamps):
                continue                     # no timestamp at all (titles, metadata), or every one of them is too old
            try:
                o = json.loads(ln)
            except (ValueError, RecursionError):
                o = None
            if not isinstance(o, dict):
                if stats is not None:
                    stats['bad_lines'] += 1     # not JSON, or JSON that is not an object
                continue
            t = _ts(o.get('timestamp')) if isinstance(o.get('timestamp'), str) else None
            if t is None:
                continue                        # a metadata line (its only timestamp is nested): normal, not damage
            if t < since or t > until:
                continue
            try:
                _line(o, t, out, pending, last_fail, notes, session_key, agent, state)
            except (AttributeError, TypeError, KeyError, ValueError):
                if stats is not None:
                    stats['bad_lines'] += 1     # a line of the wrong shape is counted and skipped, never fatal
    return out


def _line(o, t, out, pending, last_fail, notes, session_key, agent, state):
    """Turn one parsed transcript line into events. Raises on a wrong-shaped line; the caller counts and skips it."""
    if state['headless'] is None and isinstance(o.get('entrypoint'), str):
        state['headless'] = o['entrypoint'].startswith('sdk') or o['entrypoint'] in ('print', 'headless')
    a = agent
    ev = lambda kind, **kw: out.append({'t': t, 'kind': kind, 'session': session_key, 'agent': a, **kw})
    typ = o.get('type')
    if typ == 'assistant':
        msg = o.get('message') if isinstance(o.get('message'), dict) else {}
        content = msg.get('content') or []
        said = False
        for b in content if isinstance(content, list) else []:
            if not isinstance(b, dict):
                continue
            if b.get('type') == 'text' and not said and (b.get('text') or '').strip():
                ev('reply'); said = True
            elif b.get('type') == 'tool_use' and isinstance(b.get('name'), str):
                name = b['name']; kind = _tool_kind(name)
                inp = b.get('input') if isinstance(b.get('input'), dict) else {}
                fp = inp.get('file_path') or inp.get('notebook_path') or inp.get('path')
                mem = fp if notes.is_memory_path(fp) else None
                if isinstance(b.get('id'), str):
                    pending[b['id']] = (name, kind, mem)
                if kind == 'delegate':
                    ev('delegate', tool=_tool_name(name))
    elif typ == 'user':
        if o.get('isCompactSummary'):
            ev('compact'); return
        msg = o.get('message') if isinstance(o.get('message'), dict) else {}
        c = msg.get('content')
        results = [b for b in c if isinstance(b, dict) and b.get('type') == 'tool_result'] if isinstance(c, list) else []
        if results:
            for b in results:
                tid = b.get('tool_use_id')
                name, kind, mem = pending.pop(tid, ('other', 'act', None)) if isinstance(tid, str) else ('other', 'act', None)
                tool = _tool_name(name)
                if b.get('is_error'):
                    text = _content_text(b.get('content'))
                    if BLOCKED.search(text[:300]):
                        ev('block', tool=tool)
                    else:
                        ev(kind if kind != 'delegate' else 'report', tool=tool, ok=False)
                        ev('error', tool=tool)
                        last_fail[name] = t
                    continue      # next result in this message
                if kind == 'delegate':
                    ev('report', tool=tool)
                else:
                    ev(kind, tool=tool, ok=True)
                if name in last_fail and t - last_fail.pop(name) < 300:
                    ev('correct', tool=tool)
                if mem:
                    important, linked = notes.info(mem)
                    ev('remember' if name in WRITE_TOOLS else 'recall', tool=tool)
                    if important:
                        ev('flag')
                    if linked and name not in WRITE_TOOLS:
                        ev('link')
            return
        if o.get('isMeta'):
            return
        text = _content_text(c)
        if INTERRUPT.search(text or ''):
            ev('error'); return
        if text.strip():
            if not state['prompted'] and state['headless'] and agent == 0:
                ev('schedule')
            elif agent == 0:
                ev('prompt')
            state['prompted'] = True
    elif typ == 'attachment':
        at = o.get('attachment') if isinstance(o.get('attachment'), dict) else {}
        ty = at.get('type', '')
        if ty in ('hook_success', 'hook_additional_context', 'hook_cancelled', 'hook_non_blocking_error'):
            hk = at.get('hookEvent'); ev('hook', hook=hk if hk in HOOK_EVENTS else 'other')
        elif ty == 'hook_blocking_error':
            hk = at.get('hookEvent'); ev('hook', hook=hk if hk in HOOK_EVENTS else 'other'); ev('block')
    elif typ == 'system':
        st = o.get('subtype')
        if st == 'stop_hook_summary':
            ev('hook', hook='Stop')
            if o.get('preventedContinuation'):
                ev('block')
        elif st == 'api_error':
            ev('error')
        elif st == 'compact_boundary':
            pass  # the summary message right after it is counted as 'compact'


def collect(claude_dir='~/.claude', now=None, window=3600, baseline_days=7, schedules=True, project=None, stats=None):
    """Read a Claude Code install and return a normalized brain-sim/1 document for the window ending at `now`."""
    claude_dir = os.path.expanduser(claude_dir)
    now = time.time() if now is None else now
    stats = stats if stats is not None else {}
    stats.update({'files': 0, 'unreadable': 0, 'bad_lines': 0})
    if not os.path.isdir(os.path.join(claude_dir, 'projects')):
        raise FileNotFoundError(f'no Claude Code projects folder under {claude_dir}')
    if not (isinstance(window, (int, float)) and window > 0):
        raise ValueError('window must be a positive number of seconds')
    if not (isinstance(baseline_days, (int, float)) and baseline_days == baseline_days and baseline_days >= 0):
        raise ValueError('baseline_days must be 0 or more')
    notes = NoteIndex(claude_dir)
    since = now - window
    since_base = since - baseline_days * 86400     # the baseline is the days BEFORE the window; 0 = no baseline
    pattern = os.path.join(glob.escape(claude_dir), 'projects', glob.escape(project) if project else '*')
    if project and not glob.glob(pattern):
        raise FileNotFoundError(f'no folder named {project!r} under {os.path.join(claude_dir, "projects")}')
    files = []
    for pdir in glob.glob(pattern):
        for f in glob.glob(os.path.join(glob.escape(pdir), '*.jsonl')):
            files.append((f, os.path.basename(f)[:-6], 0))
        for f in glob.glob(os.path.join(glob.escape(pdir), '*', 'subagents', '*.jsonl')):
            sid = os.path.basename(os.path.dirname(os.path.dirname(f)))
            files.append((f, sid, None))
    files = [x for x in files if _mtime(x[0]) >= since_base]
    files.sort(key=lambda x: (x[1], x[0]))
    helpers = {}
    events, base = [], []
    for f, sid, agent in files:
        if agent is None:
            helpers.setdefault(sid, []).append(f)
            agent = len(helpers[sid])
        stats['files'] += 1
        evs = parse_transcript(f, since_base, now, notes, sid, agent, stats)
        for e in evs:
            (events if e['t'] >= since else base).append(e)
    baseline = {}
    span_h = max(1.0, (since - since_base) / 3600.0)     # (with no baseline days, base is empty and so is the baseline)
    for e in base:
        baseline[e['kind']] = baseline.get(e['kind'], 0) + 1
    baseline = {k: v / span_h for k, v in baseline.items()}
    # order sessions by first activity, so session 1 is the first one seen in the window
    events.sort(key=lambda e: e['t'])
    doc = {'format': FORMAT, 'source': 'claude-code', 'generated': now, 'window': window,
           'setup': _setup(claude_dir, notes, schedules, stats), 'baseline': baseline, 'events': events}
    clean, n = normalize(doc)
    stats.update(n)
    return clean


def _mtime(p):
    try:
        return os.path.getmtime(p)
    except OSError:
        return 0
