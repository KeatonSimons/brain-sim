"""Render smoke test: open the real page in a throwaway headless Chrome (fresh temporary profile, mock keychain,
nothing shown on screen) and check that the brain draws, every region finds its anatomy, cards fill in, the page
strips free text from a dropped file, and the page still works without WebGL.

Needs Playwright (pip install playwright) and Google Chrome or `playwright install chromium`. Without them the
tests are SKIPPED and say so loudly; they never pass silently."""
import io
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
URL = 'file://' + os.path.join(ROOT, 'web', 'index.html') + '?demo'   # always the synthetic demo, even if you built your own data.js
ARGS = ['--use-mock-keychain', '--enable-gpu', '--use-angle=metal', '--ignore-gpu-blocklist', '--enable-unsafe-swiftshader']

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover
    sync_playwright = None


def launch(p, extra=()):
    for kw in ({'channel': os.environ.get('BRAINSIM_CHROME', 'chrome')}, {}):
        try:
            return p.chromium.launch(headless=True, args=ARGS + list(extra), **kw)
        except Exception as e:  # try the next browser
            err = e
    raise unittest.SkipTest(f'SKIPPED LOUDLY: no headless Chrome available ({err})')


@unittest.skipIf(sync_playwright is None, 'SKIPPED LOUDLY: playwright is not installed (pip install playwright)')
class RenderSmoke(unittest.TestCase):
    def open(self, p, frag='', extra=(), size=(1440, 900)):
        b = launch(p, extra)
        pg = b.new_page(viewport={'width': size[0], 'height': size[1]})
        errs = []
        pg.on('pageerror', lambda e: errs.append(str(e)))
        pg.on('console', lambda m: errs.append(m.text) if m.type == 'error' and 'data.js' not in m.text and 'ERR_FILE_NOT_FOUND' not in m.text else None)
        pg.goto(URL + frag)
        pg.wait_for_function('window.__brain && window.__brain.ready === true', timeout=90000)
        return b, pg, errs

    def test_brain_draws_and_maps_every_region(self):
        with sync_playwright() as p:
            b, pg, errs = self.open(p)
            pg.evaluate('window.__brain.seek(0.05)')
            pg.wait_for_timeout(3000)
            st = pg.evaluate('window.__brain.state()')
            shot = pg.screenshot()
            fps = pg.evaluate('window.__brain.fps')
            b.close()
        self.assertEqual(errs, [])
        self.assertTrue(st['demo'])
        self.assertEqual(st['missing'], [], 'regions that match no mesh structure')
        self.assertGreater(st['events'], 100)
        self.assertEqual([k for k, v in st['regions'].items() if v['gap']], ['reward'])
        self.assertGreater(fps, 0)
        try:
            from PIL import Image, ImageStat
        except ImportError:
            self.skipTest('SKIPPED LOUDLY: Pillow missing, cannot measure the frame')
        im = Image.open(io.BytesIO(shot)).convert('L')
        mid = im.crop((im.width // 4, im.height // 5, im.width * 3 // 4, im.height * 4 // 5))
        st2 = ImageStat.Stat(mid)
        self.assertGreater(st2.mean[0], 12, 'the brain area is black: nothing was drawn')
        self.assertGreater(st2.stddev[0], 8, 'the brain area is flat: no anatomy was drawn')

    def test_card_fills_in(self):
        with sync_playwright() as p:
            b, pg, errs = self.open(p, '#memory')
            pg.wait_for_timeout(800)
            text = pg.inner_text('#card')
            b.close()
        self.assertIn('Remembering', text)
        self.assertIn('notes in long-term memory', text)
        self.assertEqual(errs, [])

    def test_page_strips_free_text_from_a_dropped_file(self):
        with sync_playwright() as p:
            b, pg, _ = self.open(p)
            out = pg.evaluate('''JSON.stringify(window.__brain.normalize({format: "brain-sim/1", generated: 1767002000, window: 3600,
                events: [{t: 1767001900, kind: "prompt", text: "my secret plan", session: "alice-laptop", tool: "mcp__alice__x", hook: "PrivateHook"},
                         {t: 1767001950, kind: "<img src=x onerror=alert(1)>"}],
                setup: {memoryNotes: 3, owner: "alice"}, title: "Alice's brain"}))''')
            b.close()
        for s in ('secret', 'alice', 'Alice', 'PrivateHook', 'onerror'):
            self.assertNotIn(s, out)

    def drop(self, pg, body, name='x.json'):
        pg.evaluate('''([body, name]) => { const dt = new DataTransfer(); dt.items.add(new File([body], name, {type: 'application/json'}));
            window.dispatchEvent(new DragEvent('drop', {dataTransfer: dt, bubbles: true, cancelable: true})); }''', [body, name])
        pg.wait_for_timeout(1500)

    def test_a_real_hostile_drop_changes_nothing_but_the_data(self):
        """Regression: fire the page's real drop handler with a hostile file, then read the rendered page."""
        import json as _json
        hostile = {'format': 'brain-sim/1', 'generated': 1767002000, 'window': 3600, 'title': 'PLANTED-TITLE <img src=x onerror="window.__pwned=1">',
                   'setup': {'memoryNotes': 3, 'owner': 'PLANTED-OWNER'}, 'source': '<script>window.__pwned=2</script>',
                   'events': [{'t': 1767001000 + i * 9, 'kind': k, 'session': '<b>PLANTED-SESSION</b>', 'tool': '<img src=x onerror="window.__pwned=3">',
                               'hook': 'PLANTED-HOOK', 'text': 'PLANTED-TEXT'} for i, k in enumerate(['prompt', 'act', 'hook', 'reply'] * 20)]
                   + [{'t': 1767001500, 'kind': '<img src=x onerror="window.__pwned=4">'}]}
        with sync_playwright() as p:
            b, pg, errs = self.open(p, '#about')
            self.drop(pg, _json.dumps(hostile))
            st = pg.evaluate('window.__brain.state()')
            pg.evaluate('window.__brain.show("motor")'); pg.wait_for_timeout(400)
            text = pg.inner_text('body')
            html = pg.evaluate("['caption','card','sessions','warn','mode','tip'].map(id => document.getElementById(id).innerHTML).join(' ')")
            pwned = pg.evaluate('window.__pwned || null')
            self.drop(pg, '<html>PLANTED-NOT-JSON</html>', 'bad.json')
            warn = pg.inner_text('#warn')
            b.close()
        self.assertFalse(st['demo'])
        self.assertEqual(st['events'], 80)
        self.assertIsNone(pwned)
        for s in ('PLANTED', 'onerror', '<script'):
            self.assertNotIn(s, text)
            self.assertNotIn(s, html)
        self.assertIn('not valid JSON', warn)
        self.assertNotIn('PLANTED', warn)
        self.assertEqual(errs, [])

    def test_page_and_python_normalize_alike(self):
        """The same shared documents through brainsim/format.py and through the page's normalizeDoc: no differences."""
        import json as _json
        import sys as _sys
        _sys.path.insert(0, ROOT)
        from tests.test_format_and_scrub import python_side, same
        with open(os.path.join(ROOT, 'tests', 'normalizer_cases.json')) as fh:
            cases = _json.load(fh)
        with sync_playwright() as p:
            b, pg, _ = self.open(p)
            js = pg.evaluate('''(cases) => cases.map(c => { try { return {ok: window.__brain.normalize(c.doc)}; } catch (e) { return {error: true}; } })''', cases)
            b.close()
        diffs = [c['name'] for c, j in zip(cases, js) if not same(python_side(c), j)]
        self.assertEqual(diffs, [], 'page and Python disagree on these shared cases')

    def test_live_refresh_keeps_the_open_card_and_the_place(self):
        """A rebuilt data.js swaps in place: the open card stays open and the replay does not jump back to the start."""
        with sync_playwright() as p:
            b, pg, errs = self.open(p)
            pg.evaluate('''() => { const d = window.__brain.normalize(window.BRAIN_DEMO); d.source = 'json'; window.__brain.load(d, false, false); }''')
            pg.evaluate('window.__brain.show("memory"); window.__brain.seek(0.7)'); pg.wait_for_timeout(500)
            pg.evaluate('''() => { const d = window.__brain.normalize(window.BRAIN_DEMO); d.generated += 0.5; d.source = 'json'; window.__brain.load(d, false, true); }''')
            pg.wait_for_timeout(500)
            on = pg.evaluate("document.getElementById('card').classList.contains('on')")
            title = pg.inner_text('#card .nm')
            pos = float(pg.get_attribute('#timeline', 'aria-valuenow'))
            b.close()
        self.assertTrue(on)
        self.assertEqual(title, 'Remembering')
        self.assertGreater(pos, 60)
        self.assertEqual(errs, [])

    def test_about_is_one_tap_away_and_odd_hashes_are_harmless(self):
        with sync_playwright() as p:
            b, pg, errs = self.open(p, '#constructor', size=(390, 844))
            pg.click('#about'); pg.wait_for_timeout(600)
            text = pg.inner_text('#card')
            b.close()
        self.assertIn('CC BY-SA 3.0', text)
        self.assertIn('Anderson M. Winkler', text)
        self.assertEqual(errs, [])

    def test_the_page_works_through_serve(self):
        """Regression: the documented `python3 -m brainsim serve` path, in a real browser, over http."""
        import re as _re
        import subprocess
        import sys as _sys
        import urllib.request
        srv = subprocess.Popen([_sys.executable, '-m', 'brainsim', 'serve', '--port', '0'], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            port = int(_re.search(r':([0-9]+)/', srv.stdout.readline()).group(1))
            base = f'http://127.0.0.1:{port}/'
            for path, want in (('vendor/three.cjs', 'text/javascript'), ('app.js', 'text/javascript'), ('brain-mesh.js', 'text/javascript'),
                               ('style.css', 'text/css'), ('vendor/IBMPlexSans-var.ttf', 'font/ttf')):
                with urllib.request.urlopen(base + path, timeout=10) as r:
                    self.assertTrue(r.headers.get('Content-Type', '').startswith(want), path + ': ' + str(r.headers.get('Content-Type')))
            with sync_playwright() as p:
                b = launch(p)
                pg = b.new_page(viewport={'width': 1280, 'height': 800})
                errs = []
                pg.on('pageerror', lambda e: errs.append(str(e)))
                pg.goto(base + '?demo')
                pg.wait_for_function('window.__brain && window.__brain.ready === true', timeout=90000)
                st = pg.evaluate('window.__brain.state()')
                b.close()
            self.assertEqual(errs, [])
            self.assertEqual(st['missing'], [])
        finally:
            srv.terminate(); srv.wait(5)

    def test_a_long_window_is_described_honestly(self):
        """A 6-hour window: cards say 'these 6 hours', compare per hour, and the brain is not uniformly saturated."""
        with sync_playwright() as p:
            b, pg, errs = self.open(p)
            st = pg.evaluate('''() => { const d = window.__brain.normalize(window.BRAIN_DEMO); const g = d.generated;
                const ev = []; for (let k = 0; k < 6; k++) for (const e of d.events) ev.push({...e, t: e.t - k * 3600});
                const doc = {...d, window: 21600, events: ev.filter(e => e.t >= g - 21600), source: 'json'};
                window.__brain.load(window.__brain.normalize(doc), false, false); window.__brain.show('motor'); return window.__brain.state(); }''')
            pg.wait_for_timeout(300)
            card, mode = pg.inner_text('#card'), pg.inner_text('#mode')
            b.close()
        self.assertIn('these 6 hours', card)
        self.assertIn('6 hours', mode)
        self.assertNotIn('this hour', card)
        levels = [v['level'] for v in st['regions'].values() if v['n']]
        self.assertLess(sum(levels) / len(levels), 0.8, 'the brain is saturated: counts were not turned into per-hour rates')
        self.assertEqual(errs, [])
        with sync_playwright() as p:                 # other spans, either side of one hour
            b, pg, errs = self.open(p)
            words = pg.evaluate('''() => [600, 900, 3600, 4500, 5400, 172800].map(w => { const d = window.__brain.normalize(window.BRAIN_DEMO);
                const sh = Math.floor(Date.now() / 1000) - d.generated;     // as if built just now
                const doc = {...d, generated: d.generated + sh, window: w, events: d.events.filter(e => e.t >= d.generated - w).map(e => ({...e, t: e.t + sh})), source: 'json'};
                window.__brain.load(window.__brain.normalize(doc), false, false); window.__brain.show('motor');
                return document.getElementById('mode').textContent + ' | ' + document.getElementById('card').textContent; })''')
            b.close()
        for w, want, never in ((600, '10 minutes', 'hour'), (900, '15 minutes', 'this hour'), (3600, 'the last hour', 'minutes'),
                               (4500, '75 minutes', '1 hours'), (5400, '1.5 hours', '1 hours'), (172800, '2 days', 'hours')):
            text = words[[600, 900, 3600, 4500, 5400, 172800].index(w)]
            self.assertIn(want, text, w)
            self.assertNotIn(never, text.split(' | ')[0], w)

    def test_new_data_never_keeps_the_old_caption(self):
        """Regression: an empty hour says so; when data arrives (live or dropped) that caption goes, it never contradicts the screen."""
        with sync_playwright() as p:
            b, pg, errs = self.open(p)
            first = pg.evaluate('''() => { const n = Math.floor(Date.now() / 1000);
                window.__brain.load(window.__brain.normalize({format: 'brain-sim/1', generated: n, window: 3600, events: [], source: 'json'}), false, false);
                return document.getElementById('caption').textContent; }''')
            after = pg.evaluate('''() => { const n = Math.floor(Date.now() / 1000);
                const ev = []; for (let i = 0; i < 20; i++) ev.push({t: n - 30 + i, kind: 'act', session: 1});
                window.__brain.load(window.__brain.normalize({format: 'brain-sim/1', generated: n + 1, window: 3600, events: ev, source: 'json'}), false, true);
                return document.getElementById('caption').textContent; }''')
            b.close()
        self.assertIn('Nothing happened', first)
        self.assertNotIn('Nothing happened', after)
        self.assertEqual(errs, [])

    def test_a_capped_window_keeps_exact_counts(self):
        """16,800 actions over 7 days at exactly the usual rate: replay is thinned to 6,000, the card still says 'about a usual hour'
        and counts all of them, and every time names its weekday."""
        with sync_playwright() as p:
            b, pg, errs = self.open(p)
            out = pg.evaluate('''() => { const n = Math.floor(Date.now() / 1000), w = 7 * 86400, ev = [];
                for (let i = 0; i < 16800; i++) ev.push({t: n - w + 1 + i * (w - 2) / 16800, kind: 'act', session: 1});
                const d = window.__brain.normalize({format: 'brain-sim/1', generated: n, window: w, baseline: {act: 100}, events: ev});
                window.__brain.load(d, false, false); window.__brain.show('motor');
                return {kept: d.events.length, card: document.getElementById('card').textContent, a: document.getElementById('tl-a').textContent,
                        b: document.getElementById('tl-b').textContent}; }''')
            b.close()
        self.assertEqual(out['kept'], 6000)
        self.assertIn('17k actions', out['card'])                 # all 16,800, not the 6,000 replayed
        self.assertIn('about the usual rate', out['card'])
        self.assertNotEqual(out['a'], out['b'], 'both ends of a 7-day timeline read the same')
        self.assertEqual(errs, [])

    def test_a_python_built_capped_file_keeps_its_counts_on_the_page(self):
        """The real path: Python thins to 6,000 and writes the true counts; the page must show those, not recount."""
        import json as _json
        import sys as _sys
        import time as _time
        _sys.path.insert(0, ROOT)
        from brainsim.format import normalize
        n, w = int(_time.time()), 7 * 86400
        raw = {'format': 'brain-sim/1', 'generated': n, 'window': w, 'baseline': {'act': 100},
               'events': [{'t': n - w + 1 + i * (w - 2) / 16800, 'kind': 'act', 'session': 1} for i in range(16800)]}
        built, _ = normalize(raw)
        with sync_playwright() as p:
            b, pg, errs = self.open(p)
            card = pg.evaluate('''(d) => { window.__brain.load(window.__brain.normalize(d), false, false); window.__brain.show('motor');
                return document.getElementById('card').textContent; }''', _json.loads(_json.dumps(built)))
            b.close()
        self.assertEqual(len(built['events']), 6000)
        self.assertIn('17k actions', card)
        self.assertIn('about the usual rate', card)

    def test_works_without_webgl(self):
        with sync_playwright() as p:
            b, pg, errs = self.open(p, '#about', extra=['--disable-3d-apis', '--disable-webgl'])
            pg.wait_for_timeout(500)
            warn = pg.inner_text('#warn')
            card = pg.inner_text('#card')
            b.close()
        self.assertIn('cannot draw 3D', warn)
        self.assertIn('A map by analogy', card)
        self.assertEqual([e for e in errs if 'WebGL' not in e], [])   # three.js logs the missing context: expected here


if __name__ == '__main__':
    unittest.main()
