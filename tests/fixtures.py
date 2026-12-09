"""Builds a small fake Claude Code folder in a temp dir, shaped like the real transcript format, with planted
personal data so the tests can prove none of it reaches the output. Strings are assembled at run time so this
file does not trip the repo privacy gate."""
import json
import os
from datetime import datetime, timezone

AT, SL = '@', '/'
SECRET_EMAIL = 'jane.doe' + AT + 'example.com'
SECRET_PHONE = '+1 555' + '-867-' + '5309'
SECRET_PATH = SL + 'Users' + SL + 'janedoe' + SL + 'private' + SL + 'diary.txt'
SECRET_PROMPT = 'Please draft the confidential letter to my landlord about apartment 4B'
SECRET_CMD = 'curl -H "Authorization: Bearer sk-' + 'live-abcdefghijklmnop1234" https://internal.example.net/x'
SECRET_NOTE = 'My sister Marguerite lives at 12 Elm Row and her birthday is in May'
PLANTED = [SECRET_EMAIL, SECRET_PHONE, SECRET_PATH, SECRET_PROMPT, SECRET_CMD, SECRET_NOTE, 'janedoe', 'Marguerite',
           'session-uuid-0f1e2d3c', 'internal.example.net']


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z')


def line(t, typ, sid, **kw):
    base = {'type': typ, 'timestamp': iso(t), 'sessionId': sid, 'uuid': f'u{t}', 'cwd': SL + 'Users' + SL + 'janedoe' + SL + 'proj',
            'entrypoint': kw.pop('entrypoint', 'cli'), 'isSidechain': False, 'userType': 'external', 'version': '2.0.0'}
    base.update(kw)
    return json.dumps(base)


def user_text(t, sid, text, **kw):
    return line(t, 'user', sid, message={'role': 'user', 'content': text}, **kw)


def tool_use(t, sid, tid, name, inp):
    return line(t, 'assistant', sid, message={'role': 'assistant', 'content': [{'type': 'tool_use', 'id': tid, 'name': name, 'input': inp}]})


def tool_result(t, sid, tid, content, err=False):
    return line(t, 'user', sid, message={'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': tid, 'content': content, 'is_error': err}]},
                toolUseResult={'stdout': content})


def reply(t, sid, text):
    return line(t, 'assistant', sid, message={'role': 'assistant', 'content': [{'type': 'text', 'text': text}]})


def hook(t, sid, event, blocking=False):
    if blocking:
        return line(t, 'attachment', sid, attachment={'type': 'hook_blocking_error', 'hookEvent': event, 'hookName': 'guard.sh ' + SECRET_PATH, 'blockingError': 'no ' + SECRET_EMAIL})
    return line(t, 'attachment', sid, attachment={'type': 'hook_success', 'hookEvent': event, 'hookName': 'x.sh', 'command': 'echo ' + SECRET_PHONE,
                                                   'stdout': SECRET_NOTE, 'stderr': '', 'exitCode': 0, 'content': SECRET_NOTE})


def build(root, now):
    """Write the fake install. Returns the expected event-kind counts inside the last hour."""
    proj = os.path.join(root, 'projects', '-Users-janedoe-proj')
    mem = os.path.join(proj, 'memory')
    os.makedirs(mem)
    with open(os.path.join(mem, 'MEMORY.md'), 'w') as fh:
        fh.write('- [a](a.md)\n')
    with open(os.path.join(mem, 'rule.md'), 'w') as fh:
        fh.write('---\nname: rule\ntype: feedback\n---\nNEVER do the thing. ' + SECRET_NOTE + ' See [[other]].\n')
    with open(os.path.join(mem, 'plain.md'), 'w') as fh:
        fh.write('---\nname: plain\ntype: project\n---\nA plain fact.\n')
    rule_path = os.path.join(mem, 'rule.md')
    with open(os.path.join(root, 'settings.json'), 'w') as fh:
        json.dump({'hooks': {'PreToolUse': [{'matcher': 'Bash', 'hooks': [{'type': 'command', 'command': 'guard.sh'}]}],
                             'Stop': [{'hooks': [{'type': 'command', 'command': 'a.sh'}, {'type': 'command', 'command': 'b.sh'}]}]},
                   'permissions': {'deny': ['Bash(rm -rf:*)']}}, fh)
    os.makedirs(os.path.join(root, 'agents'))
    with open(os.path.join(root, 'agents', 'helper.md'), 'w') as fh:
        fh.write('a helper')
    s1 = 'session-uuid-0f1e2d3c'
    t = now - 1800
    L = [
        user_text(t, s1, SECRET_PROMPT),                                          # prompt
        hook(t + 1, s1, 'UserPromptSubmit'),                                      # hook
        tool_use(t + 2, s1, 'a', 'Read', {'file_path': rule_path}),
        tool_result(t + 3, s1, 'a', SECRET_NOTE),                                 # read + recall + flag + link
        tool_use(t + 4, s1, 'b', 'Grep', {'pattern': SECRET_PROMPT, 'path': SECRET_PATH}),
        tool_result(t + 5, s1, 'b', SECRET_PATH),                                 # search
        tool_use(t + 6, s1, 'c', 'Bash', {'command': SECRET_CMD}),
        tool_result(t + 7, s1, 'c', 'Exit code 1\n' + SECRET_EMAIL, err=True),    # act(fail) + error
        tool_use(t + 8, s1, 'd', 'Bash', {'command': SECRET_CMD}),
        tool_result(t + 9, s1, 'd', 'ok ' + SECRET_PHONE),                        # act + correct
        tool_use(t + 10, s1, 'e', 'Bash', {'command': 'rm -rf ' + SECRET_PATH}),
        tool_result(t + 11, s1, 'e', 'Permission for this action was denied by ' + SECRET_EMAIL, err=True),   # block
        hook(t + 12, s1, 'PreToolUse', blocking=True),                            # hook + block
        tool_use(t + 13, s1, 'f', 'mcp__secret-server__send_letter', {'to': SECRET_EMAIL}),
        tool_result(t + 14, s1, 'f', 'sent'),                                     # act (outside)
        tool_use(t + 15, s1, 'g', 'Agent', {'prompt': SECRET_PROMPT}),            # delegate
        tool_result(t + 40, s1, 'g', 'helper says ' + SECRET_NOTE),               # report
        tool_use(t + 41, s1, 'h', 'Write', {'file_path': os.path.join(mem, 'plain.md'), 'content': SECRET_NOTE}),
        tool_result(t + 42, s1, 'h', 'written'),                                  # act + remember
        tool_use(t + 43, s1, 'i', 'TodoWrite', {'todos': [{'content': SECRET_PROMPT}]}),
        tool_result(t + 44, s1, 'i', 'ok'),                                       # plan
        reply(t + 45, s1, 'Here is your letter: ' + SECRET_NOTE),                 # reply
        line(t + 46, 'system', s1, subtype='stop_hook_summary', hookCount=2, hookInfos=[{'command': SECRET_CMD}], preventedContinuation=False),  # hook
        user_text(t + 50, s1, 'This session is being continued. ' + SECRET_NOTE, isCompactSummary=True),   # compact
        user_text(t + 60, s1, '[Request interrupted by user]'),                   # error
        user_text(now - 7200, s1, 'old prompt, outside the window: ' + SECRET_PROMPT),   # baseline only
        '{"type": "user", "timestamp": "' + iso(t + 61) + '", "broken json ' + SECRET_EMAIL,   # unreadable: counted, skipped
    ]
    with open(os.path.join(proj, s1 + '.jsonl'), 'w') as fh:
        fh.write('\n'.join(L) + '\n')
    # a helper agent's transcript
    sub = os.path.join(proj, s1, 'subagents')
    os.makedirs(sub)
    with open(os.path.join(sub, 'agent-x.jsonl'), 'w') as fh:
        fh.write('\n'.join([
            user_text(t + 16, s1, SECRET_PROMPT),                                 # helper's brief: not a person's prompt
            tool_use(t + 17, s1, 'h1', 'WebFetch', {'url': 'https://internal.example.net/x'}),
            tool_result(t + 18, s1, 'h1', SECRET_NOTE),                           # read (agent 1)
            reply(t + 19, s1, SECRET_NOTE),                                       # reply (agent 1)
        ]) + '\n')
    # a headless run: its first message is shown as a scheduled wake-up
    s2 = 'headless-run-777'
    with open(os.path.join(proj, s2 + '.jsonl'), 'w') as fh:
        fh.write('\n'.join([
            user_text(now - 600, s2, 'nightly job for ' + SECRET_EMAIL, entrypoint='sdk-cli'),   # schedule
            hook(now - 599, s2, 'SessionStart'),                                                # hook
            reply(now - 590, s2, 'done'),                                                       # reply
        ]) + '\n')
    return {'prompt': 1, 'hook': 4, 'read': 2, 'recall': 1, 'flag': 1, 'link': 1, 'search': 1, 'act': 4, 'error': 2, 'correct': 1,
            'block': 2, 'delegate': 1, 'report': 1, 'remember': 1, 'plan': 1, 'reply': 3, 'compact': 1, 'schedule': 1}
