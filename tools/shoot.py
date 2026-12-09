#!/usr/bin/env python3
"""Screenshot the page in a throwaway headless Chrome (fresh temporary profile, mock keychain, nothing on screen).

usage: python3 tools/shoot.py OUT.png [--size 2560x1440] [--mobile] [--hash memory] [--seek 0.55] [--wait 6000] [--yaw -0.9] [--query demo]
Shoots the synthetic demo by default (--query demo), so a screenshot never shows your own setup by accident.
Prints the page's frames per second, the GPU string and any console errors. Needs: pip install playwright."""
import argparse
import json
import os
import sys

from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


ARGS = ['--use-mock-keychain', '--enable-gpu', '--use-angle=metal', '--ignore-gpu-blocklist', '--enable-unsafe-swiftshader']


def launch(p):
    """Installed Google Chrome first (real GPU), then Playwright's own Chromium. Always a fresh temporary profile."""
    try:
        return p.chromium.launch(channel=os.environ.get('BRAINSIM_CHROME', 'chrome'), headless=True, args=ARGS)
    except Exception:
        return p.chromium.launch(headless=True, args=ARGS)


def shoot(out, size='2560x1440', mobile=False, hsh='', seek=0.55, wait=6000, yaw=None, query='demo', scale=1):
    W, H = (int(x) for x in size.split('x'))
    url = 'file://' + os.path.join(ROOT, 'web', 'index.html') + (('?' + query) if query else '') + (('#' + hsh) if hsh else '')
    with sync_playwright() as p:
        b = launch(p)
        ctx = b.new_context(viewport={'width': W, 'height': H}, device_scale_factor=scale, is_mobile=mobile, has_touch=mobile,
                            timezone_id='UTC', locale='en-US')   # UTC clock: screenshots carry no hint of where they were made
        pg = ctx.new_page()
        errs = []
        pg.on('console', lambda m: errs.append(m.text) if m.type == 'error' and 'data.js' not in m.text and 'ERR_FILE_NOT_FOUND' not in m.text else None)
        pg.on('pageerror', lambda e: errs.append(str(e)))
        pg.goto(url)
        pg.wait_for_function('window.__brain && window.__brain.ready === true', timeout=90000)
        if yaw is not None:
            pg.evaluate(f'window.__brain.yaw({yaw})')
        pg.evaluate(f'window.__brain.seek({seek})')
        pg.wait_for_timeout(wait)
        pg.screenshot(path=out)
        st = pg.evaluate('window.__brain.state()')
        fps = pg.evaluate('window.__brain.fps')
        gl = pg.evaluate('(()=>{const c=document.createElement("canvas").getContext("webgl2");const d=c&&c.getExtension("WEBGL_debug_renderer_info");return d?c.getParameter(d.UNMASKED_RENDERER_WEBGL):"?"})()')
        b.close()
    return {'out': out, 'fps': round(fps, 1), 'gpu': gl, 'errors': errs, 'state': st}


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('out'); ap.add_argument('--size', default='2560x1440'); ap.add_argument('--mobile', action='store_true')
    ap.add_argument('--hash', default=''); ap.add_argument('--seek', type=float, default=0.55); ap.add_argument('--wait', type=int, default=6000)
    ap.add_argument('--yaw', type=float); ap.add_argument('--query', default='demo', help="page query string; the default 'demo' never shows your own data.js"); ap.add_argument('--scale', type=float, default=1)
    a = ap.parse_args()
    r = shoot(a.out, a.size, a.mobile, a.hash, a.seek, a.wait, a.yaw, a.query, a.scale)
    st = r.pop('state')
    print(json.dumps(r), '| gaps:', [k for k, v in st['regions'].items() if v['gap']], '| missing:', st['missing'], '| events', st['events'])
    sys.exit(1 if r['errors'] else 0)
