import json
import os
import tempfile
import time
import unittest

from brainsim.adapters import claude_code
from brainsim.scrub import find_leaks
from tests import fixtures


class ClaudeCodeAdapter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.now = time.time()
        cls.expected = fixtures.build(cls.tmp.name, cls.now)
        cls.stats = {}
        cls.doc = claude_code.collect(cls.tmp.name, now=cls.now, stats=cls.stats)
        cls.body = json.dumps(cls.doc)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def kinds(self):
        k = {}
        for e in self.doc['events']:
            k[e['kind']] = k.get(e['kind'], 0) + 1
        return k

    def test_every_event_kind_is_counted_exactly(self):
        self.assertEqual(self.kinds(), self.expected)

    def test_sessions_are_numbers_not_ids(self):
        self.assertEqual(self.doc['sessions'], 2)
        self.assertEqual(sorted({e['session'] for e in self.doc['events']}), [1, 2])
        self.assertEqual(sorted({e['agent'] for e in self.doc['events']}), [0, 1])

    def test_outside_tool_names_are_hidden(self):
        tools = {e.get('tool') for e in self.doc['events'] if 'tool' in e}
        self.assertIn('outside', tools)
        self.assertNotIn('secret-server', self.body)

    def test_setup_counts(self):
        s = self.doc['setup']
        self.assertEqual((s['memoryNotes'], s['importantNotes'], s['linkedNotes']), (2, 1, 1))
        self.assertEqual((s['hooks'], s['guards'], s['agents']), (3, 2, 1))   # guards: 1 PreToolUse hook + 1 deny rule
        self.assertEqual(s['schedules'], 0)

    def test_baseline_comes_from_before_the_window(self):
        self.assertIn('prompt', self.doc['baseline'])
        self.assertGreater(self.doc['baseline']['prompt'], 0)

    def test_bad_lines_are_counted_not_fatal(self):
        self.assertEqual(self.stats['bad_lines'], 1)
        self.assertEqual(self.stats['files'], 3)

    def test_no_planted_personal_data_reaches_the_output(self):
        for s in fixtures.PLANTED:
            self.assertNotIn(s, self.body, f'planted string leaked: {s!r}')
        sources = [fixtures.SECRET_PROMPT, fixtures.SECRET_NOTE, fixtures.SECRET_CMD]
        self.assertEqual(find_leaks(self.body, sources=sources, extra_terms=['janedoe']), [])

    def test_output_holds_only_schema_fields(self):
        allowed = {'t', 'kind', 'session', 'agent', 'tool', 'hook', 'ok'}
        for e in self.doc['events']:
            self.assertLessEqual(set(e), allowed)
            for k, v in e.items():
                self.assertIsInstance(v, (int, float, bool, str))
        self.assertEqual(set(self.doc), {'format', 'source', 'generated', 'window', 'setup', 'baseline', 'sessions', 'counts', 'events'})
        self.assertEqual(sum(self.doc['counts'].values()), len(self.doc['events']))

    def test_wrong_shaped_lines_are_counted_never_fatal(self):
        """Valid JSON of the wrong shape (a list, a string message, a list attachment, an unhashable id) is skipped and counted."""
        d = tempfile.mkdtemp()
        now = time.time()
        proj = os.path.join(d, 'projects', 'p')
        os.makedirs(proj)
        ts = fixtures.iso(now - 60)
        lines = ['[{"timestamp": "%s"}]' % ts,
                 '{"type": "assistant", "timestamp": "%s", "message": "hi"}' % ts,
                 '{"type": "assistant", "timestamp": "%s", "message": [1, 2]}' % ts,
                 '{"type": "user", "timestamp": "%s", "message": "hi"}' % ts,
                 '{"type": "attachment", "timestamp": "%s", "attachment": "x"}' % ts,
                 '{"type": "assistant", "timestamp": "%s", "message": {"content": [{"type": "tool_use", "id": ["a"], "name": "Bash", "input": {}}]}}' % ts,
                 fixtures.reply(now - 30, 's', 'ok')]
        with open(os.path.join(proj, 's.jsonl'), 'w') as fh:
            fh.write('\n'.join(lines) + '\n')
        stats = {}
        doc = claude_code.collect(d, now=now, stats=stats)
        self.assertEqual([e['kind'] for e in doc['events']], ['reply'])
        self.assertGreaterEqual(stats['bad_lines'], 1)

    def test_settings_of_any_shape_never_crash(self):
        for body in ('[]', 'null', '"x"', '{"hooks": ["x"]}', '{"permissions": "x"}', '{"permissions": {"deny": 5}}',
                     '{"hooks": {"Stop": [{"hooks": "abc"}]}}', '{"hooks": {"Stop": "x"}}'):
            d = tempfile.mkdtemp()
            os.makedirs(os.path.join(d, 'projects', 'p'))
            with open(os.path.join(d, 'settings.json'), 'w') as fh:
                fh.write(body)
            doc = claude_code.collect(d, now=time.time())
            self.assertEqual(doc['setup']['hooks'], 0, body)

    def test_unreadable_settings_are_reported(self):
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, 'projects', 'p'))
        with open(os.path.join(d, 'settings.json'), 'w') as fh:
            fh.write('{"hooks": {"PreToolUse": [{"hooks": [{"type": "command", "command": "x"}]}]},}')   # trailing comma
        stats = {}
        claude_code.collect(d, now=time.time(), stats=stats)
        self.assertEqual(stats.get('settings_unreadable'), ['settings.json'])

    def test_a_dangling_settings_link_is_reported(self):
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, 'projects', 'p'))
        os.symlink(os.path.join(d, 'nowhere', 'settings.json'), os.path.join(d, 'settings.json'))
        stats = {}
        claude_code.collect(d, now=time.time(), stats=stats)
        self.assertEqual(stats.get('settings_unreadable'), ['settings.json'])

    def test_metadata_lines_are_not_called_damage(self):
        d = tempfile.mkdtemp()
        now = time.time()
        proj = os.path.join(d, 'projects', 'p')
        os.makedirs(proj)
        snap = json.dumps({'type': 'file-history-snapshot', 'snapshot': {'timestamp': fixtures.iso(now - 60)}})
        with open(os.path.join(proj, 's.jsonl'), 'w') as fh:
            fh.write(snap + '\n' + fixtures.reply(now - 30, 's', 'ok') + '\n')
        stats = {}
        claude_code.collect(d, now=now, stats=stats)
        self.assertEqual(stats['bad_lines'], 0)

    def test_a_nested_timestamp_does_not_move_the_event(self):
        d = tempfile.mkdtemp()
        now = time.time()
        proj = os.path.join(d, 'projects', 'p')
        os.makedirs(proj)
        nested = fixtures.line(now - 60, 'assistant', 's', message={'content': [{'type': 'tool_use', 'id': 'x', 'name': 'Bash',
                               'input': {'timestamp': fixtures.iso(now - 30 * 86400)}}]})
        nested = nested.replace('"type": "assistant"', '"payload": {"timestamp": "%s"}, "type": "assistant"' % fixtures.iso(now - 30 * 86400), 1)
        with open(os.path.join(proj, 's.jsonl'), 'w') as fh:
            fh.write(nested + '\n' + fixtures.tool_result(now - 59, 's', 'x', 'ok') + '\n')
        doc = claude_code.collect(d, now=now)
        self.assertEqual([e['kind'] for e in doc['events']], ['act'])
        self.assertAlmostEqual(doc['events'][0]['t'], now - 59, delta=1)

    def test_baseline_days_never_cut_the_window(self):
        for days in (0, 0.01, 7):
            doc = claude_code.collect(self.tmp.name, now=self.now, baseline_days=days)
            self.assertEqual(len(doc['events']), len(self.doc['events']), days)
        self.assertEqual(claude_code.collect(self.tmp.name, now=self.now, baseline_days=0)['baseline'], {})
        with self.assertRaises(ValueError):
            claude_code.collect(self.tmp.name, now=self.now, baseline_days=float('nan'))

    def test_missing_folder_is_loud(self):
        with self.assertRaises(FileNotFoundError):
            claude_code.collect(os.path.join(self.tmp.name, 'nope'))


if __name__ == '__main__':
    unittest.main()
