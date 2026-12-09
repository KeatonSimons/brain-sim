"""Synthetic demo data. Nothing here comes from a real person or a real machine: every event is drawn from a
seeded random generator that imitates the shape of one busy hour of an agent setup (three people-driven
sessions, one with helper agents, plus a scheduled job every half hour)."""
import random

from .format import FORMAT, normalize

SETUP = {'memoryNotes': 48, 'importantNotes': 9, 'linkedNotes': 17, 'hooks': 6, 'guards': 2,
         'schedules': 2, 'agents': 3, 'skills': 4, 'predictions': 0}


class _Session:
    def __init__(self, rng, out, sid):
        self.rng, self.out, self.sid = rng, out, sid

    def ev(self, t, kind, agent=0, **kw):
        self.out.append({'t': t, 'kind': kind, 'session': self.sid, 'agent': agent, **kw})
        return t + self.rng.uniform(1.5, 9.0)

    def tools(self, t, agent=0, n=(3, 7), fail=0.12):
        r = self.rng
        for _ in range(r.randint(*n)):
            pick = r.random()
            if pick < 0.22:
                t = self.ev(t, 'search', agent, tool=r.choice(['Grep', 'Glob', 'Grep', 'WebSearch']), ok=True)
            elif pick < 0.52:
                t = self.ev(t, 'read', agent, tool=r.choice(['Read', 'Read', 'Read', 'WebFetch']), ok=True)
            else:
                tool = r.choice(['Edit', 'Edit', 'Bash', 'Bash', 'Write', 'outside'])
                if r.random() < fail:
                    t = self.ev(t, 'act', agent, tool=tool, ok=False)
                    t = self.ev(t, 'error', agent, tool=tool)
                    t = self.ev(t + r.uniform(4, 20), 'act', agent, tool=tool, ok=True)
                    t = self.ev(t, 'correct', agent, tool=tool)
                else:
                    t = self.ev(t, 'act', agent, tool=tool, ok=True)
                    if tool == 'Bash' and r.random() < 0.6:
                        t = self.ev(t, 'hook', agent, hook='PostToolUse')
            t += r.uniform(2, 14)
        return t

    def recall(self, t):
        r = self.rng
        t = self.ev(t, 'hook', hook='UserPromptSubmit')
        for _ in range(r.randint(1, 3)):
            t = self.ev(t, 'recall')
            if r.random() < 0.35:
                t = self.ev(t, 'flag')
            if r.random() < 0.3:
                t = self.ev(t, 'link')
        return t


def generate(now, seed=7, window=3600):
    """Return a normalized brain-sim/1 document for the hour ending at `now` (unix seconds)."""
    rng = random.Random(seed)
    out = []
    start = now - window

    # sessions 1 and 3: a person working with the agent, a turn every few minutes
    for sid, gap in ((1, (240, 520)), (3, (420, 900))):
        s = _Session(rng, out, sid)
        t = start + rng.uniform(5, 160)
        turns = 0
        while t < now - 40:
            t = s.ev(t, 'prompt')
            t = s.recall(t)
            if rng.random() < 0.55:
                t = s.ev(t, 'plan', tool='TodoWrite')
            if rng.random() < 0.07:
                t = s.ev(t, 'act', tool='Bash', ok=False)
                t = s.ev(t, 'block', tool='Bash', hook='PreToolUse')
            t = s.tools(t)
            if rng.random() < 0.25:
                t = s.ev(t, 'remember', tool='Write', ok=True)
                if rng.random() < 0.5:
                    t = s.ev(t, 'flag')
            t = s.ev(t, 'reply')
            t = s.ev(t, 'hook', hook='Stop')
            turns += 1
            if sid == 1 and turns == 5:
                t = s.ev(t + 20, 'hook', hook='PreCompact')
                t = s.ev(t, 'compact')
            t += rng.uniform(*gap)

    # session 2: a person hands bigger jobs to helper agents
    s = _Session(rng, out, 2)
    t = start + rng.uniform(300, 600)
    while t < now - 200:
        t = s.ev(t, 'prompt')
        t = s.recall(t)
        t = s.ev(t, 'plan', tool='TodoWrite')
        helpers = rng.randint(1, 3)
        ends = []
        for a in range(1, helpers + 1):
            t = s.ev(t, 'delegate', tool='Agent')
            ends.append(s.tools(t + rng.uniform(2, 8), agent=a, n=(4, 9)))
        t = max(ends)
        for a in range(1, helpers + 1):
            t = s.ev(t, 'report', agent=a, tool='Agent')
        t = s.ev(t, 'reply')
        t = s.ev(t, 'hook', hook='Stop')
        t += rng.uniform(600, 1100)

    # session 4 and up: a scheduled job on the hour and the half hour
    sid = 4
    tick = start - (start % 1800) + 1800
    while tick < now - 30:
        s = _Session(rng, out, sid)
        t = tick + rng.uniform(0, 3)
        t = s.ev(t, 'schedule')
        t = s.ev(t, 'hook', hook='SessionStart')
        t = s.ev(t, 'recall')
        t = s.tools(t, n=(2, 4), fail=0.2)
        if rng.random() < 0.6:
            t = s.ev(t, 'remember', tool='Write', ok=True)
        t = s.ev(t, 'reply')
        tick += 1800
        sid += 1

    counts = {}
    for e in out:
        if start <= e['t'] <= now:
            counts[e['kind']] = counts.get(e['kind'], 0) + 1
    baseline = {k: round(v * rng.uniform(0.55, 1.5), 1) for k, v in counts.items()}
    doc = {'format': FORMAT, 'source': 'demo', 'generated': now, 'window': window, 'setup': dict(SETUP),
           'baseline': baseline, 'events': out}
    clean, _ = normalize(doc)
    return clean
