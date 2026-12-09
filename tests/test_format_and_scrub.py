import json
import os
import re
import subprocess
import sys
import unittest

from brainsim import demo
from brainsim.format import FORMAT, FormatError, normalize, to_unix
from brainsim.scrub import find_leaks, scrub_text

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AT, SL = '@', '/'


class Format(unittest.TestCase):
    def doc(self, events, **kw):
        return {'format': FORMAT, 'generated': 1767000000, 'window': 3600, 'events': events, **kw}

    def test_free_text_has_nowhere_to_go(self):
        secret = 'the password is hunter2 and my address is 12 Elm Row'
        d, _ = normalize(self.doc([{'t': 1766999000, 'kind': 'prompt', 'text': secret, 'session': 'alice' + AT + 'x.org',
                                    'tool': 'mcp__alice_mail__send', 'hook': 'MyPrivateHook', 'path': SL + 'home' + SL + 'alice'}],
                                  setup={'memoryNotes': 3, 'owner': secret}, note=secret, title=secret))
        body = json.dumps(d)
        for s in (secret, 'alice', 'MyPrivateHook', 'hunter2'):
            self.assertNotIn(s, body)
        e = d['events'][0]
        self.assertEqual((e['session'], e['tool'], e['hook']), (1, 'outside', 'other'))

    def test_unknown_kinds_and_bad_times_are_dropped_and_counted(self):
        d, n = normalize(self.doc([{'t': 1766999000, 'kind': 'telepathy'}, {'t': 'yesterday', 'kind': 'reply'}, {'t': 1766000000, 'kind': 'reply'},
                                   {'t': 1766999500, 'kind': 'reply'}, 'not an object']))
        self.assertEqual(len(d['events']), 1)
        self.assertEqual((n['dropped_kind'], n['dropped_time'], n['outside_window']), (2, 1, 1))

    def test_times(self):
        self.assertEqual(to_unix(1700000000000), 1700000000.0)
        self.assertAlmostEqual(to_unix('2026-01-01T00:00:00Z'), 1767225600.0)
        with self.assertRaises(FormatError):
            to_unix(True)
        with self.assertRaises(FormatError):
            normalize({'format': 'something-else/9'})

    def test_events_are_capped(self):
        d, n = normalize(self.doc([{'t': 1766999000 + i * 0.1, 'kind': 'act'} for i in range(7000)]))
        self.assertEqual(len(d['events']), 6000)
        self.assertEqual(n['capped'], 1000)

    def test_example_file_is_valid(self):
        with open(os.path.join(ROOT, 'examples', 'minimal.json')) as fh:
            d, n = normalize(json.load(fh))
        self.assertGreater(len(d['events']), 5)
        self.assertEqual(sum(n.values()), 0, n)


def python_side(case):
    try:
        d, _ = normalize(case['doc'])
        return {'ok': d}
    except FormatError:
        return {'error': True}


def same(a, b, tol=0.011):
    """Deep compare, floats within tol."""
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k], tol) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same(x, y, tol) for x, y in zip(a, b))
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= tol
    return a == b


class NormalizerCases(unittest.TestCase):
    def test_python_handles_every_shared_case(self):
        with open(os.path.join(ROOT, 'tests', 'normalizer_cases.json')) as fh:
            cases = json.load(fh)
        for c in cases:
            r = python_side(c)
            self.assertEqual('error' in r, bool(c.get('error')), c['name'])
        sess = python_side(next(c for c in cases if c['name'] == 'sessions'))['ok']
        self.assertEqual([e['session'] for e in sess['events']], [1, 2, 3, 4, 2, 1, 1, 1, 5, 5])
        times = python_side(next(c for c in cases if c['name'] == 'iso times'))['ok']['events']
        self.assertEqual(len(times), 7)


class Scrub(unittest.TestCase):
    def test_scrub_text(self):
        s = 'mail bob' + AT + 'corp.io, call (555) 201' + '-3344, open ' + SL + 'Users' + SL + 'bob' + SL + 'x, key sk-abcdefghijklmnopqrstu, host 10.0' + '.0.7'
        out = scrub_text(s, extra_terms=['bob'])
        for bad in ('corp.io', '201' + '-3344', 'sk-abc', '10.0' + '.0.7', 'bob'):
            self.assertNotIn(bad, out)

    def test_find_leaks_catches_copied_text(self):
        src = 'a long private sentence that must never be copied into the page'
        self.assertTrue(find_leaks('{"x":"...' + src[5:40] + '..."}', sources=[src]))
        self.assertEqual(find_leaks('{"kind":"reply","t":1}', sources=[src]), [])

    def test_writer_refuses_personal_data(self):
        """The page-data writer must refuse a leak, loudly, and write nothing."""
        from brainsim.__main__ import LeakError, write_data
        target = os.path.join(ROOT, 'tests', '_should_not_exist.js')
        for bad in ({'events': [], 'x': 'reach me at a' + AT + 'b.org'},
                    {'format': FORMAT, 'events': [{'t': 1, 'kind': 'reply', 'tool': 'my private note'}]}):
            with self.assertRaises(LeakError) as cm:
                write_data(bad, path=target)
            self.assertIn('REFUSED', str(cm.exception))
        self.assertFalse(os.path.exists(target))

    def test_short_login_names_are_not_leaks(self):
        """Regression: 'ted' is inside 'generated', 'eli' inside 'baseline'. Those users must still be able to write."""
        import tempfile
        from unittest import mock
        from brainsim.__main__ import write_data
        doc = demo.generate(1767270300, seed=7)
        with tempfile.TemporaryDirectory() as d:
            for name in ('ted', 'eli', 'gene', 'ash', 'lin', 'kin', 'user', 'event'):
                with mock.patch.dict(os.environ, {'USER': name, 'LOGNAME': name, 'HOME': SL + 'Users' + SL + name}):
                    write_data(doc, path=os.path.join(d, 'x.js'))
            with mock.patch.dict(os.environ, {'USER': 'reply', 'LOGNAME': 'reply'}):
                write_data(doc, path=os.path.join(d, 'x.js'))   # a schema word as a login name: whole-word match, still fine

    def test_cli_rejects_odd_json_cleanly(self):
        """A stranger's first attempts get a one-line reason, never a traceback."""
        import tempfile
        cases = {'list.json': '[1, 2]', 'setup-list.json': '{"setup": [1], "baseline": [2], "events": []}',
                 'huge.json': '{"events": [{"t": ' + '9' * 400 + ', "kind": "reply"}]}', 'deep.json': '[' * 5000 + ']' * 5000,
                 'bom.json': '\ufeff{"events": []}', 'notjson.json': '<html>hello</html>'}
        with tempfile.TemporaryDirectory() as d:
            for name, body in cases.items():
                p = os.path.join(d, name)
                with open(p, 'w', encoding='utf-8') as fh:
                    fh.write(body)
                r = subprocess.run([sys.executable, '-m', 'brainsim', 'check', p], cwd=ROOT, capture_output=True, text=True)
                self.assertNotIn('Traceback', r.stderr, name + ': ' + r.stderr[-300:])
                if name in ('setup-list.json', 'huge.json', 'bom.json'):
                    self.assertEqual(r.returncode, 0, name + ': ' + r.stderr)
                else:
                    self.assertNotEqual(r.returncode, 0, name)


class Flags(unittest.TestCase):
    def test_port_zero_serves_on_the_port_it_got(self):
        import re as _re
        import urllib.request
        p = subprocess.Popen([sys.executable, '-m', 'brainsim', 'serve', '--port', '0'], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            line = p.stdout.readline()
            port = int(_re.search(r':([0-9]+)/', line).group(1))
            self.assertNotEqual(port, 0, line)
            self.assertEqual(urllib.request.urlopen(f'http://127.0.0.1:{port}/', timeout=5).status, 200)
        finally:
            p.terminate(); p.wait(5)


    def test_a_mistyped_project_is_an_error_not_an_empty_page(self):
        import tempfile
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, 'projects', 'real'))
        r = subprocess.run([sys.executable, '-m', 'brainsim', 'claude', '--dir', d, '--project', 'nothere', '--no-schedules'],
                           cwd=ROOT, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('nothere', r.stderr)

    def test_project_names_that_start_with_a_dash_work(self):
        import tempfile
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, 'projects', '-Users-someone-app'))
        from brainsim import __main__ as m
        out = os.path.join(d, 'out.js')
        r = subprocess.run([sys.executable, '-c', 'import sys; sys.argv[0] = "brainsim"; from brainsim.__main__ import main; '
                            'import brainsim.__main__ as m; m.WEB = sys.argv[1]; main(["claude", "--dir", sys.argv[2], "--project", "-Users-someone-app", "--no-schedules"])',
                            d, d], cwd=ROOT, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.exists(os.path.join(d, 'data.js')))

    def test_cli_names_the_window_like_the_page(self):
        from brainsim.__main__ import span_words
        self.assertEqual([span_words(w) for w in (60, 600, 3600, 4500, 5400, 21600, 172800)],
                         ['minute', '10 minutes', 'hour', '75 minutes', '1.5 hours', '6 hours', '2 days'])

    def test_bad_numbers_are_refused_by_the_cli(self):
        for args in (['claude', '--window', '700000'], ['serve', '--port', '70000'], ['serve', '--port', '-1'], ['claude', '--baseline-days', '-1'], ['claude', '--baseline-days', 'nan'], ['claude', '--window', '0'],
                     ['serve', '--every', '-1'], ['serve', '--every', '0']):
            r = subprocess.run([sys.executable, '-m', 'brainsim'] + args, cwd=ROOT, capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 2, args)
            self.assertNotIn('Traceback', r.stderr)


class LiveAndServe(unittest.TestCase):
    def test_live_loop_keeps_shouting_after_a_refusal(self):
        """Regression: a refusal used to kill the rebuild thread silently."""
        from brainsim.__main__ import LeakError, live_loop
        lines = []

        def build():
            raise LeakError('REFUSED (planted)')
        live_loop(build, every=0, log=lines.append, rounds=3)
        self.assertEqual(sum('REBUILD FAILED' in ln for ln in lines), 3, lines)

    def test_serve_answers_this_machine_only(self):
        import functools
        import http.client
        import http.server
        import threading
        import tempfile
        from brainsim.__main__ import WEB, LocalHandler
        tmp = tempfile.TemporaryDirectory()          # a private copy of web/: this test never writes into your own web/data.js
        self.addCleanup(tmp.cleanup)
        for name in os.listdir(WEB):
            if name != 'data.js' and not name.endswith('.tmp'):
                os.symlink(os.path.join(WEB, name), os.path.join(tmp.name, name))
        srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(LocalHandler, directory=tmp.name))
        port = srv.server_address[1]
        LocalHandler.allowed_hosts = {f'127.0.0.1:{port}', f'localhost:{port}'}
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            def get(path, host, extra=None):
                c = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
                c.request('GET', path, headers={'Host': host, **(extra or {})})
                r = c.getresponse(); r.read(); c.close()
                return r.status
            self.assertEqual(get('/', f'127.0.0.1:{port}'), 200)
            self.assertEqual(get('/', 'evil.example:80'), 403)                      # DNS rebinding
            self.assertEqual(get('/app.js%00', f'127.0.0.1:{port}'), 400)           # a NUL in the path: clean refusal, no traceback
            self.assertEqual(get('/vendor/', f'127.0.0.1:{port}'), 404)              # no folder listings
            data = os.path.join(tmp.name, 'data.js')
            mine = os.path.join(WEB, 'data.js')
            before = open(mine, 'rb').read() if os.path.exists(mine) else None
            self.assertEqual(get('/data.js', f'127.0.0.1:{port}', {'Sec-Fetch-Site': 'same-origin'}), 200)   # none yet: a comment-only script, not a red 404
            with open(data, 'w') as fh:              # the identity check needs a real data.js to compare against
                fh.write('window.BRAIN_DATA=null;\n')
            self.assertEqual(get('/data.js', f'127.0.0.1:{port}'), 403)                                         # no evidence: refused
            self.assertEqual(get('/data.js', f'127.0.0.1:{port}', {'Sec-Fetch-Site': 'same-origin'}), 200)
            self.assertEqual(get('/data.js', f'127.0.0.1:{port}', {'Referer': f'http://127.0.0.1:{port}/'}), 200)
            self.assertEqual(get('/data.js', f'127.0.0.1:{port}', {'Referer': f'http://127.0.0.1:{port}.evil.example/'}), 403)
            for path in ('/data.js', '/DATA.JS', '/%64ata.js', '/data%2ejs', '/./data.js', '/vendor/../data.js', '/data.j%C5%BF', '/data.js.123.tmp'):
                self.assertEqual(get(path, f'127.0.0.1:{port}', {'Sec-Fetch-Site': 'cross-site'}), 403, path)
                self.assertEqual(get(path, f'127.0.0.1:{port}', {'Referer': 'https://evil.example/'}), 403, path + ' (old browser)')
            c = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
            c.request('GET', '/brain-mesh.js', headers={'Host': f'127.0.0.1:{port}', 'Accept-Encoding': 'gzip'})
            r = c.getresponse(); body = r.read(); c.close()
            self.assertEqual((r.status, r.getheader('Content-Encoding')), (200, 'gzip'))
            self.assertLess(len(body), 6_000_000)
            from brainsim.__main__ import write_data
            for i in range(30):                                  # live rebuilds: each makes a new file; the cache stays bounded
                write_data(demo.generate(1767270300 + i, seed=7), path=data)
                c = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
                c.request('GET', f'/data.js?{i}', headers={'Host': f'127.0.0.1:{port}', 'Accept-Encoding': 'gzip', 'Sec-Fetch-Site': 'same-origin'})
                c.getresponse().read(); c.close()
            self.assertLessEqual(len(LocalHandler._gz), LocalHandler.GZ_MAX)
            self.assertEqual(open(mine, 'rb').read() if os.path.exists(mine) else None, before, 'the test touched your own web/data.js')
            c = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
            c.request('GET', '/app.js', headers={'Host': f'127.0.0.1:{port}', 'Accept-Encoding': 'gzip;q=0, identity'})
            r = c.getresponse(); r.read(); c.close()
            self.assertIsNone(r.getheader('Content-Encoding'))                     # gzip;q=0 means: not gzip
        finally:
            srv.shutdown()


class Shipped(unittest.TestCase):
    def test_regions_js_matches_regions_json(self):
        with open(os.path.join(ROOT, 'brainsim', 'regions.json')) as fh:
            src = json.load(fh)
        with open(os.path.join(ROOT, 'web', 'regions.js')) as fh:
            js = fh.read()
        self.assertEqual(json.loads(js[js.index('=') + 1:].rstrip().rstrip(';')), src, 'web/regions.js is stale: run python3 -m brainsim demo')

    def test_demo_is_synthetic_and_reproducible(self):
        a, b = demo.generate(1767270300, seed=7), demo.generate(1767270300, seed=7)
        self.assertEqual(a, b)
        with open(os.path.join(ROOT, 'web', 'demo-data.js')) as fh:
            js = fh.read()
        shipped = json.loads(js[js.index('=') + 1:].rstrip().rstrip(';'))
        self.assertEqual(shipped, json.loads(json.dumps(a)), 'web/demo-data.js is stale: run python3 -m brainsim demo')
        self.assertEqual(shipped['source'], 'demo')

    def test_every_region_matches_the_mesh(self):
        with open(os.path.join(ROOT, 'brainsim', 'regions.json')) as fh:
            regions = json.load(fh)['regions']
        with open(os.path.join(ROOT, 'web', 'brain-mesh.js')) as fh:
            ids = re.findall(r'"id":"([^"]+)"', fh.read())
        self.assertGreater(len(ids), 80)
        for r in regions:
            hit = [i for i in ids if any(re.search(p, i) for p in r['mesh'])]
            self.assertTrue(hit, f"region {r['id']} matches no mesh structure")

    def test_example_adapter_runs_and_copies_no_text(self):
        sys.path.insert(0, os.path.join(ROOT, 'examples'))
        import my_agent_adapter
        raw = my_agent_adapter.convert(os.path.join(ROOT, 'examples', 'sample-agent-log.jsonl'))
        d, n = normalize(raw)
        self.assertGreater(len(d['events']), 10)
        self.assertEqual(n['outside_window'], 0)
        self.assertNotIn('synthetic text', json.dumps(d))

    def test_paths_name_real_regions(self):
        with open(os.path.join(ROOT, 'brainsim', 'regions.json')) as fh:
            R = json.load(fh)
        ids = {r['id'] for r in R['regions']}
        for a, b, name in R['paths']:
            self.assertIn(a, ids); self.assertIn(b, ids); self.assertTrue(name)


if __name__ == '__main__':
    unittest.main()
