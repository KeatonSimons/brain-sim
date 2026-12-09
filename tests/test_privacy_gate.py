"""Privacy gate: scan everything this repo would publish for personal data. Fails loudly, listing every hit.

Two kinds of patterns:
  * generic patterns, always on: any email, phone number, home-folder path, IP address;
  * a PERSONAL deny list (names, machine names, project words) that is never stored in the repo. It is read from the
    file named by BRAINSIM_DENY_FILE, default ~/.config/brain-sim/deny.txt: one term per line, '#' comments, a leading
    '=' for a short word matched as a whole word, and a leading '~' for a regular expression (your own id shapes).
    Without that file the gate says so out loud and runs the generic patterns only.
Every text is also scanned in decoded forms: base64 (12+ chars, any offset, url-safe, nested once), hex (spaced or
0x), percent-encoding, HTML entities, \\u and \\x escapes, full-width letters, zero-width characters removed, and, for
deny-list terms, reversed text and rot13. UTF-16 files, .gz and .zip members, PNG text and colour-profile chunks, file
names, and git metadata (authors, committers, taggers, messages, ref names, time zones) are scanned too.
Known limits: a word split into pieces in code ('na' + 'me'), text inside pixels, and archive formats other than gz/zip.
progress/ and other git-ignored files are not published, so they are not scanned.

Run alone: python3 -m unittest tests.test_privacy_gate -v
"""
import base64
import binascii
import os
import re
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DENY_FILE = os.path.expanduser(os.environ.get('BRAINSIM_DENY_FILE', '~/.config/brain-sim/deny.txt'))


def load_deny():
    terms, short, regexes = [], [], []
    if not os.path.isfile(DENY_FILE):
        sys.stderr.write(f'\nprivacy gate: NO personal deny list at {DENY_FILE}; checking generic patterns only.\n')
        return terms, short, regexes
    with open(DENY_FILE) as fh:
        for ln in fh:
            ln = ln.rstrip('\n')
            if not ln.strip() or ln.startswith('#'):
                continue
            if ln.startswith('~'):
                regexes.append(ln[1:])
            else:
                (short if ln.startswith('=') else terms).append(ln.lstrip('='))
    return terms, short, regexes


TERMS, SHORT, REGEXES = load_deny()


def _term_rx(t, whole=False):
    """A deny term as a pattern. Ordinary terms match anywhere, in any case (inside a domain, a handle, a CamelCase
    name); gaps in a multi-word term may be spaces, hyphens, newlines or nbsp. '=' terms match as whole words, case-sensitive."""
    parts = [re.escape(p) for p in re.split(r'[\s\-_]+', t) if p]
    gap = r"[\s\-_./,+:;'\u2019\u00a0\u2013\u2014\u00b7]*"   # first last, first-last, first.last, first/last, first, last, first+last, firstlast
    body = gap.join(parts)
    if len(parts) > 1:                                  # also the other order: "Last, First"
        body = '(?:' + body + '|' + gap.join(reversed(parts)) + ')'
    if whole:
        return re.compile(r'(?<![A-Za-z0-9])' + body + r'(?![A-Za-z0-9])')
    return re.compile(body, re.I)


def name_patterns():
    return ([('name', _term_rx(t)) for t in TERMS] + [('name', _term_rx(t, whole=True)) for t in SHORT]
            + [('private id', re.compile(r)) for r in REGEXES])


GPS_MARK = 'gps-' + os.urandom(8).hex()     # a fresh random token per run: no file can contain it, so only jpeg_text() makes it
GPS = ('gps position in a photo', re.compile(re.escape(GPS_MARK)))


def deny_patterns():
    return name_patterns() + [
        ('email', re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z0-9.-]*[A-Za-z]{2,}')),
        ('phone', re.compile(r'(?<![\w.])(?:\+[0-9]{1,3}[ .-]?)?\(?[0-9]{2,4}\)?[ .-][0-9]{3,4}[ .-][0-9]{4}(?![\w.])')),
        ('home path', re.compile(r'(?:/Users/|/home/|C:\\\\Users\\\\|C:\\Users\\)(?!<|\$|\{|you|me\b|USER|name)[A-Za-z0-9._-]{2,}')),
        ('ipv4', re.compile(r'(?<![\w.])(?!127\.0\.0\.1|0\.0\.0\.0)(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?![\w.])')),
        GPS,
    ]


def published_files():
    """Inside a git checkout: exactly what git would publish (tracked + untracked-not-ignored). Otherwise: a walk."""
    if os.path.isdir(os.path.join(ROOT, '.git')):
        r = subprocess.run(['git', '-C', ROOT, 'ls-files', '-z', '--cached', '--others', '--exclude-standard'], capture_output=True)
        if r.returncode != 0:
            raise RuntimeError('git ls-files failed: ' + r.stderr.decode())
        return [os.path.join(ROOT, f) for f in r.stdout.decode().split('\0') if f and os.path.isfile(os.path.join(ROOT, f))]
    out = []
    for dp, dns, fns in os.walk(ROOT):
        rel = os.path.relpath(dp, ROOT)
        dns[:] = [d for d in dns if d not in ('.git', 'progress', '__pycache__', 'node_modules')]
        if rel.split(os.sep)[0] in ('.git', 'progress'):
            continue
        for f in fns:
            if f in ('data.js',) and rel == 'web':
                continue   # your own adapter output: git-ignored, never published
            out.append(os.path.join(dp, f))
    return out


B64 = re.compile(r'[A-Za-z0-9+/_-]{4,}={0,2}')     # short enough for the base64 of a three-letter name
HEX = re.compile(r'(?:0x)?(?:[0-9a-fA-F]{2}[ :]?){8,}')


def _printable(raw):
    return raw and sum(32 <= c < 127 or c in (9, 10, 13) for c in raw) / len(raw) > 0.9


def _b64_variants(run):
    out = []
    for off in range(4):
        chunk = run[off:]
        chunk = chunk[:len(chunk) - len(chunk) % 4] if len(chunk) % 4 else chunk
        if len(chunk) < 4:
            continue
        for alt in (chunk, chunk.replace('-', '+').replace('_', '/')):
            try:
                raw = base64.b64decode(alt, validate=False)
            except (binascii.Error, ValueError):
                continue
            if _printable(raw):
                out.append(raw.decode('ascii', 'replace'))
    return out


def decoded_runs(txt, depth=2):
    """Text hidden by encoding, decoded back: base64 (any offset, url-safe, nested), hex, percent, HTML entities, NFKC."""
    import html
    import unicodedata
    from urllib.parse import unquote
    esc = re.sub(r'\\u([0-9a-fA-F]{4})|\\x([0-9a-fA-F]{2})', lambda m: chr(int(m.group(1) or m.group(2), 16)), txt)
    out = [unquote(txt), html.unescape(txt), unicodedata.normalize('NFKC', txt), esc,
           re.sub('[\u200b\u200c\u200d\u2060\u00ad\ufeff]', '', txt)]
    found = []
    for m in B64.finditer(txt):
        found += _b64_variants(m.group(0))
    for m in HEX.finditer(txt):
        h = re.sub(r'[^0-9a-fA-F]', '', m.group(0)[2:] if m.group(0).startswith('0x') else m.group(0))
        try:
            raw = binascii.unhexlify(h[:len(h) - len(h) % 2])
        except (binascii.Error, ValueError):
            continue
        if _printable(raw):
            found.append(raw.decode('ascii', 'replace'))
    if depth > 1 and found:
        found.append(decoded_runs('\n'.join(found), depth - 1))
    return '\n'.join(x for x in out if x != txt) + '\n' + '\n'.join(found)


GEOMETRY = ('pos', 'nrm', 'idx')    # the only fields of brain-mesh.js that are numbers packed as base64


def text_of(path, raw=None):
    if raw is None:
        with open(path, 'rb') as fh:
            raw = fh.read()
    if path.endswith('brain-mesh.js'):
        # every comment, key and string in the file, with only the packed geometry numbers left out
        import json
        txt = raw.decode('utf-8', 'replace')
        head, _, body = txt.partition('window.BRAIN_MESH=')
        try:
            mesh = json.loads(body.strip().rstrip(';'))
        except ValueError:
            return txt                                     # not the expected shape: scan everything
        def strip(o):
            if isinstance(o, dict):
                return {k: ('' if k in GEOMETRY else strip(v)) for k, v in o.items()}
            if isinstance(o, list):
                return [strip(v) for v in o]
            return o
        return head + '\n' + json.dumps(strip(mesh), indent=0)
    if raw[:8] == b'\x89PNG\r\n\x1a\n':
        return png_text(raw)           # images: every text chunk (where tools write names, paths, comments)
    if raw[:2] == b'\x1f\x8b':
        import gzip
        try:
            return text_of(path[:-3] if path.endswith('.gz') else path + '.bin', gzip.decompress(raw))
        except (OSError, EOFError):
            pass
    if raw[:4] == b'PK\x03\x04':
        import io
        import zipfile
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                return '\n'.join(n + '\n' + text_of(n, z.read(n)) for n in z.namelist())
        except (zipfile.BadZipFile, OSError):
            pass
    if raw[:2] in (b'\xff\xfe', b'\xfe\xff') or (len(raw) > 8 and raw[1::2].count(0) > len(raw) // 4):
        try:
            return raw.decode('utf-16' if raw[:2] in (b'\xff\xfe', b'\xfe\xff') else 'utf-16-le')
        except UnicodeDecodeError:
            pass
    if raw[:2] in (b'\x78\x01', b'\x78\x5e', b'\x78\x9c', b'\x78\xda'):
        import zlib
        try:
            return text_of(path + '.bin', zlib.decompress(raw))         # raw zlib data
        except zlib.error:
            pass
    if raw[:5] == b'%PDF-':
        import zlib
        parts = [raw.decode('latin-1')]
        for m in re.finditer(rb'stream\r?\n(.*?)\r?\nendstream', raw, re.S):
            try:
                parts.append(zlib.decompress(m.group(1)).decode('latin-1'))
            except zlib.error:
                pass
        return '\n'.join(parts)
    if raw[:2] == b'\xff\xd8':
        return jpeg_text(raw)
    if b'\0' in raw[:4096]:
        # other binaries (the font): readable ASCII runs, and UTF-16 runs (font name tables), so random bytes do not read as data
        runs = [m.group(0).decode('ascii') for m in re.finditer(rb'[ -~]{8,}', raw)]
        runs += [m.group(0).decode('utf-16-be') for m in re.finditer(rb'(?:\x00[ -~]){4,}', raw)]
        runs += [m.group(0).decode('utf-16-le') for m in re.finditer(rb'(?:[ -~]\x00){4,}', raw)]
        return '\n'.join(runs)
    return raw.decode('utf-8', 'replace')


def jpeg_text(raw):
    """Every APPn (EXIF, XMP, ICC) and COM segment of a JPEG as text, plus a flag when EXIF holds a GPS block."""
    import struct
    out, i = [], 2
    while i + 4 <= len(raw) and raw[i] == 0xFF:
        marker = raw[i + 1]
        if marker in (0xD9, 0xDA):
            break                        # end of image, or start of the compressed pixels
        n = struct.unpack('>H', raw[i + 2:i + 4])[0]
        seg = raw[i + 4:i + 2 + n]
        if 0xE0 <= marker <= 0xEF or marker == 0xFE:
            out.append(seg.decode('latin-1'))
            if seg[:6] == b'Exif\0\0' and (b'\x88\x25' in seg or b'\x25\x88' in seg):
                out.append(GPS_MARK)
        i += 2 + n
    return '\n'.join(out)


def png_text(raw):
    """Every non-image chunk of a PNG as text: tEXt, zTXt, iTXt (compressed or not), eXIf, and any unknown chunk."""
    import struct
    import zlib
    out, i = [], 8
    while i + 8 <= len(raw):
        n, typ = struct.unpack('>I4s', raw[i:i + 8])
        body = raw[i + 8:i + 8 + n]
        try:
            if typ == b'tEXt':
                out.append(body.replace(b'\0', b' ').decode('latin-1'))
            elif typ == b'zTXt':
                k, _, rest = body.partition(b'\0')
                out.append(k.decode('latin-1') + ' ' + zlib.decompress(rest[1:]).decode('latin-1', 'replace'))
            elif typ == b'iTXt':
                k, _, rest = body.partition(b'\0')
                flag, rest = rest[0], rest[2:]
                lang, _, rest = rest.partition(b'\0')
                tkey, _, text = rest.partition(b'\0')
                text = zlib.decompress(text) if flag else text
                out.append(' '.join(x.decode('utf-8', 'replace') for x in (k, lang, tkey, text)))
            elif typ == b'iCCP':
                k, _, rest = body.partition(b'\0')
                out.append(k.decode('latin-1') + ' ' + zlib.decompress(rest[1:]).decode('latin-1', 'replace'))
            elif typ not in (b'IHDR', b'IDAT', b'IEND', b'PLTE', b'tRNS', b'gAMA', b'cHRM', b'sRGB', b'pHYs', b'bKGD', b'sBIT'):
                out.append(body.decode('latin-1'))
        except (zlib.error, IndexError):
            out.append(body.decode('latin-1'))
        i += 12 + n
    return '\n'.join(out)


def scan_text(label, path, txt, pats=None):
    """All hits in one file's text, its decoded forms, and (for names) its reversed and rot13 forms."""
    import codecs
    pats = pats or deny_patterns()
    if not path.endswith(('three.cjs', '.ttf')):
        txt = txt + '\n' + decoded_runs(txt)
    hits = []
    for kind, rx in pats:
        for m in rx.finditer(txt):
            hits.append(f'{label}:{txt.count(chr(10), 0, m.start()) + 1}: {kind}: {m.group(0)[:60]!r}')
    for form, t2 in (('reversed', txt[::-1]), ('rot13', codecs.encode(txt, 'rot13'))):
        for kind, rx in name_patterns():
            for m in rx.finditer(t2):
                hits.append(f'{label}: {kind} ({form}): {m.group(0)[:60][::-1] if form == "reversed" else codecs.encode(m.group(0)[:60], "rot13")!r}')
    return hits


def scan(paths, pats=None):
    hits = []
    for p in paths:
        rel = os.path.relpath(p, ROOT)
        hits += scan_text(rel, p, text_of(p), pats)
        hits += scan_text(rel + ' (file name)', 'name.txt', rel, pats)
    return hits


def git_metadata_hits(root):
    def git(*args):
        r = subprocess.run(['git', '-C', root] + list(args), capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError('git ' + ' '.join(args) + ' failed: ' + r.stderr)
        return r.stdout
    meta = git('log', '--all', '--format=%an <%ae> %cn <%ce> %ad %cd%n%B', '--date=iso-strict')
    tags = git('for-each-ref', 'refs/tags', '--format=%(refname) %(taggername) %(taggeremail) %(taggerdate:iso-strict) %(contents)')
    refs = git('for-each-ref', '--format=%(refname)')
    neutral = ('contributors' + '@' + 'brain-sim.invalid', 'noreply' + '@' + 'anthropic.com')   # the project's own neutral identities
    text = meta + '\n' + tags + '\n' + refs
    for n in neutral:
        text = text.replace(n, '[neutral]')
    hits = scan_text('git metadata', 'meta.txt', text)
    for m in re.finditer(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:]{8}([+-][0-9]{2}:[0-9]{2})', meta + tags):
        if m.group(1) not in ('+00:00', '-00:00'):
            hits.append(f'git metadata: time zone {m.group(1)} (commit with TZ=UTC)')
    return hits


class PrivacyGate(unittest.TestCase):
    def test_repo_has_no_personal_data(self):
        files = published_files()
        self.assertGreater(len(files), 12, 'the scan found almost no files: the walker is broken')
        hits = scan(files)
        if hits:
            print('\nPRIVACY GATE FAILED. Personal data found in files this repo would publish:')
            for h in hits:
                print('  ' + h)
        self.assertEqual(hits, [], f'{len(hits)} personal-data hit(s), listed above')

    def test_gate_catches_planted_data(self):
        """Negative test: a gate that never fails is not a gate. Each plant sits alone in its own file and must be caught."""
        import codecs
        import tempfile
        from urllib.parse import quote
        at, sl = '@', '/'   # assembled at run time so this file does not trip its own gate
        email = 'alex' + at + 'example.org'
        b64 = lambda x: base64.b64encode(x.encode()).decode()
        plants = {
            'email': 'contact: ' + email,
            'phone': 'call 555-201' + '-3344',
            'intl phone': 'call +44 20 7946' + ' 0958',
            'home path': 'see ' + sl + 'Users' + sl + 'alex/notes.md',
            'ipv4': 'host 10.1' + '.2.3',
            'short base64': 'x = "' + b64(email) + '"',
            'url-safe base64': base64.urlsafe_b64encode((sl + 'home' + sl + 'alex' + sl + '??>>').encode()).decode(),
            'nested base64': b64(b64(email)),
            'spaced hex': ' '.join('%02x' % c for c in email.encode()),
            '0x hex': '0x' + email.encode().hex(),
            'percent-encoded': quote(email, safe=''),
            'html entity': email.replace(at, '&#64;'),
            'full-width': email.replace(at, '\uff20'),
        }
        missed = []
        with tempfile.TemporaryDirectory() as d:
            for name, text in plants.items():
                p = os.path.join(d, name.replace(' ', '-') + '.md')
                with open(p, 'w') as fh:
                    fh.write(text + '\n')
                if not scan([p]):
                    missed.append(name)
            mesh = os.path.join(d, 'brain-mesh.js')      # a string field added at the END of the generated mesh
            with open(mesh, 'w') as fh:
                fh.write('/* header */\nwindow.BRAIN_MESH={"meta":{},"pos":"AAAA","groups":[{"id":"lh.x","idx":"AAAA"}],"builtBy":"' + email + '"};\n')
            if not scan([mesh]):
                missed.append('string at the end of brain-mesh.js')
            clean = os.path.join(d, 'clean.md')
            with open(clean, 'w') as fh:
                fh.write('A plain sentence about brains, regions and hooks. ' + b64('nothing to see here at all') + ' 127.0.0.1\n')
            false_alarms = scan([clean])
        self.assertEqual(missed, [], 'the gate missed these planted forms')
        self.assertEqual(false_alarms, [], 'the gate flagged a clean file')

    def test_personal_deny_list_is_live(self):
        """The private list works in every form: a term in other case, split, reversed, rot13 and base64 is caught.
        The term only ever lives in a temp file."""
        if not TERMS + SHORT:
            self.skipTest(f'SKIPPED LOUDLY: no personal deny list at {DENY_FILE}')
        import codecs
        import tempfile
        t = max(TERMS + SHORT, key=len)
        forms = {'reversed': t[::-1], 'rot13': codecs.encode(t, 'rot13'), 'base64': base64.b64encode(t.encode()).decode(),
                 'split': t.replace(' ', '\n') if ' ' in t else t}
        if TERMS:
            u = max(TERMS, key=len)
            words = max(TERMS, key=lambda x: x.count(' '))
            if ' ' in words:
                forms.update({'dotted handle': words.lower().replace(' ', '.'), 'slashed path': words.lower().replace(' ', '/')})
            forms.update({'lower': u.lower(), 'upper': u.upper(), 'inside a domain': 'https://my' + u.replace(' ', '').lower() + '.example/x',
                          'CamelCase': 'My' + u.replace(' ', '').title() + 'Notes', 'with digits': u.replace(' ', '').lower() + '2'})
        if SHORT:
            forms['short word'] = 'see ' + SHORT[0] + ' here'
        missed = []
        with tempfile.TemporaryDirectory() as d:
            for name, text in forms.items():
                p = os.path.join(d, 'x.md')
                with open(p, 'w') as fh:
                    fh.write('note: ' + text + ' end\n')
                if not scan([p]):
                    missed.append(name)
        self.assertEqual(missed, [], 'deny-list forms the gate missed')

    def test_gate_catches_planted_metadata_and_files(self):
        """Plants in a throwaway clone's git metadata, and in UTF-16, gz, zip, escapes and file names, must all be caught."""
        import gzip
        import shutil
        import tempfile
        import zipfile
        at, sl = '@', '/'
        email = 'alex' + at + 'example.org'
        with tempfile.TemporaryDirectory() as d:
            subprocess.run(['git', 'init', '-q', d], check=True)
            env = {**os.environ, 'GIT_AUTHOR_DATE': '2026-01-01T10:00:00-0600', 'GIT_COMMITTER_DATE': '2026-01-01T10:00:00-0600'}
            with open(os.path.join(d, 'a.txt'), 'w') as fh:
                fh.write('hello\n')
            subprocess.run(['git', '-C', d, 'add', '.'], check=True)
            subprocess.run(['git', '-C', d, '-c', 'user.name=Alex', '-c', 'user.email=' + email, '-c', 'commit.gpgsign=false',
                            'commit', '-qm', 'fix ' + sl + 'Users' + sl + 'alexdoe' + sl + 'x'], check=True, env=env)
            hits = git_metadata_hits(d)
            for want in ('email', 'home path', 'time zone'):
                self.assertTrue(any(want in h for h in hits), want + ' not caught in git metadata: ' + str(hits))
            files = {'utf16.txt': ('note ' + email).encode('utf-16'), 'notes.txt.gz': gzip.compress(('x ' + email).encode()),
                     'escaped.js': ('var a = "alex\\u0040example.org";').encode(), 'x-escaped.js': ('var a = "alex\\x40example.org";').encode(),
                     'zero-width.md': ('alex\u200b' + at + 'example.org').encode()}
            zp = os.path.join(d, 'bundle.zip')
            with zipfile.ZipFile(zp, 'w') as z:
                z.writestr('inner.txt', 'see ' + email)
            missed = [] if scan([zp]) else ['zip']
            for name, raw in files.items():
                p = os.path.join(d, name)
                with open(p, 'wb') as fh:
                    fh.write(raw)
                if not scan([p]):
                    missed.append(name)
            import struct as _st
            import zlib as _z
            short = 'Qu' + 'ib'
            extra = {'guide.pdf': b'%PDF-1.4\n1 0 obj\n<< /Filter /FlateDecode >>\nstream\n' + _z.compress(('BT (Contact ' + email + ') Tj ET').encode()) + b'\nendstream\nendobj\n%%EOF',
                     'cache.z': _z.compress(('owner ' + sl + 'Users' + sl + 'zorbq' + sl + 'notes').encode()),
                     'photo.jpg': b'\xff\xd8' + b'\xff\xe1' + _st.pack('>H', 2 + 6 + 40) + b'Exif\0\0' + b'II*\0' + b'\x25\x88' + b'\0' * 34 + b'\xff\xd9',
                     'short-b64.md': (base64.b64encode(email.encode()[:4]).decode() + ' ' + base64.b64encode(('x ' + email).encode()).decode()).encode()}
            for name, raw in extra.items():
                pth = os.path.join(d, name)
                with open(pth, 'wb') as fh:
                    fh.write(raw)
                if not scan([pth]):
                    missed.append(name)
            named = os.path.join(d, email + '-notes.md')
            with open(named, 'w') as fh:
                fh.write('nothing inside\n')
            if not scan([named]):
                missed.append('file name')
        self.assertEqual(missed, [], 'forms the gate missed')

    def test_gate_reads_text_hidden_in_images(self):
        import struct
        import tempfile
        import zlib
        def chunk(t, b):
            return struct.pack('>I', len(b)) + t + b + struct.pack('>I', zlib.crc32(t + b))
        png = (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 1, 1, 8, 0, 0, 0, 0))
               + chunk(b'tEXt', b'Author\0name' + b'@' + b'example.org 10.9' + b'.8.7')
               + chunk(b'iTXt', b'Comment\0\x01\x00en\0\0' + zlib.compress(b'/Users' + b'/janedoe'))
               + chunk(b'IEND', b''))
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'shot.png')
            with open(p, 'wb') as fh:
                fh.write(png)
            hits = scan([p])
            for want in ('email', 'ipv4', 'home path'):          # the tEXt email and IP, and the compressed iTXt home path
                self.assertTrue(any(want in h for h in hits), want + ' missed: ' + str(hits))

    def test_git_history_is_clean(self):
        """Every file version ever committed, not just the current tree: a fixed leak still lives in history."""
        if not os.path.isdir(os.path.join(ROOT, '.git')):
            self.skipTest('not a git checkout')
        objs = subprocess.run(['git', '-C', ROOT, 'rev-list', '--objects', '--all'], capture_output=True, text=True, check=True).stdout
        pairs = [ln.split(' ', 1) for ln in objs.splitlines() if ' ' in ln]
        pats, hits, seen = deny_patterns(), [], 0
        for sha, path in pairs:
            kind = subprocess.run(['git', '-C', ROOT, 'cat-file', '-t', sha], capture_output=True, text=True).stdout.strip()
            if kind != 'blob':
                continue
            raw = subprocess.run(['git', '-C', ROOT, 'cat-file', 'blob', sha], capture_output=True, check=True).stdout
            seen += 1
            hits += scan_text(f'{path} ({sha[:8]})', path, text_of(path, raw), pats)
            hits += scan_text(f'{path} (file name)', 'name.txt', path, pats)
        self.assertGreater(seen, 12)
        self.assertEqual(hits, [], 'personal data in git history:\n' + '\n'.join(hits))

    def test_git_metadata_is_clean(self):
        """Authors, committers, taggers, commit and tag messages, ref names and time zones: every pattern, not just names."""
        if not os.path.isdir(os.path.join(ROOT, '.git')):
            self.skipTest('not a git checkout')
        self.assertEqual(git_metadata_hits(ROOT), [])



if __name__ == '__main__':
    unittest.main()
