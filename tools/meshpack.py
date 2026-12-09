#!/usr/bin/env python3
"""meshpack.py: turn the Brainder "Brain for Blender" OBJ meshes into one compact file the page loads (web/brain-mesh.js).

You only need this if you want to rebuild the mesh yourself; a packed copy ships in web/brain-mesh.js.

Mesh source (download it yourself; this script never fetches anything):
    https://brainder.org/download/brain-for-blender/
    Anderson M. Winkler, "Brain for Blender", licensed CC BY-SA 3.0 Unported.
    Unpack pial_DK_obj.tar.bz2 and subcortical_obj.tar.bz2 into one folder, then:

    python3 tools/meshpack.py /path/to/that/folder            # writes web/brain-mesh.js

What it does (numpy only, a few seconds):
  * cortex: the 68 Desikan-Killiany parcels are clustered on ONE shared grid (CORTEX_CELL mm), so neighbouring
    parcels keep sharing their edge vertices (no seams). Normals are area-weighted over the whole cortex.
  * subcortical: each structure is clustered finer (SUB_CELL mm). Ventricles, white matter and the corpus callosum
    are dropped (they sit inside and are never seen).
  * every structure becomes its own named group ("lh.superiorfrontal", "Left-Hippocampus", ...). The page maps
    groups to regions at view time with web/regions.js, so you can remap regions without re-packing the mesh.
  Output: positions int16 (0.01 mm), normals int8, indices uint32, all base64.

The output is an adaptation of the Brainder meshes and therefore stays under CC BY-SA 3.0 (see NOTICE).
"""
import base64
import glob
import hashlib
import json
import os
import re
import sys
import time

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORTEX_CELL = float(os.environ.get('BRAIN_CORTEX_CELL', '1.35'))
SUB_CELL = 0.7
SKIP_SUB = re.compile(r'Ventricle|Inf-Lat-Vent|White-Matter|vessel|choroid|CSF|Optic-Chiasm|non-WM|WM-hypo|^CC_', re.I)
OUTER = re.compile(r'^(lh|rh)\.|Cerebellum-Cortex$|Brain-Stem$')
CREDIT = ('Brain mesh: "Brain for Blender" by Anderson M. Winkler (brainder.org), CC BY-SA 3.0 Unported, '
          'decimated and repacked by tools/meshpack.py. One FreeSurfer subject, Desikan-Killiany cortical parcels '
          'plus FreeSurfer subcortical structures.')


def read_obj(path):
    vs, fs = [], []
    with open(path) as fh:
        for ln in fh:
            if ln.startswith('v '):
                vs.append(ln[2:].split()[:3])
            elif ln.startswith('f '):
                fs.append([p.split('/')[0] for p in ln[2:].split()[:3]])
    return np.asarray(vs, dtype=np.float64), np.asarray(fs, dtype=np.int64) - 1


def cluster_keys(v, cell, origin):
    q = np.floor((v - origin) / cell).astype(np.int64)
    return (q[:, 0] * 1_000_003 + q[:, 1]) * 1_000_033 + q[:, 2]


def normals(v, f):
    n = np.zeros_like(v)
    fn = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
    for k in range(3):
        np.add.at(n, f[:, k], fn)
    ln = np.linalg.norm(n, axis=1, keepdims=True)
    ln[ln == 0] = 1
    return n / ln


def orient_outward(v, f):
    c = v.mean(0)
    fn = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
    if np.mean(np.sum(fn * (v[f].mean(1) - c), 1) > 0) < 0.5:
        f = f[:, [0, 2, 1]]
    return f


def clean_faces(ff):
    ff = ff[(ff[:, 0] != ff[:, 1]) & (ff[:, 1] != ff[:, 2]) & (ff[:, 0] != ff[:, 2])]
    keep = np.unique(np.sort(ff, 1), axis=0, return_index=True)[1]
    return ff[np.sort(keep)]


def find_sources(mesh_dir):
    cort = sorted(glob.glob(os.path.join(mesh_dir, '**', '?h.pial.DK.*.obj'), recursive=True))
    sub = [p for p in sorted(glob.glob(os.path.join(mesh_dir, '**', '*.obj'), recursive=True))
           if '.pial.' not in os.path.basename(p) and '.white.' not in os.path.basename(p)
           and '.inflated.' not in os.path.basename(p)]
    return cort, sub


def pack(mesh_dir, out_js):
    t0 = time.time()
    cort, sub = find_sources(mesh_dir)
    if len(cort) < 60 or len(sub) < 10:
        sys.exit(f'meshpack: expected the Brainder pial_DK_obj (70 files) and subcortical_obj sets under {mesh_dir}; '
                 f'found {len(cort)} cortex + {len(sub)} other .obj files. Download them from '
                 'https://brainder.org/download/brain-for-blender/ and unpack them there.')
    P, N, groups, base = [], [], [], 0

    # cortex on one shared grid
    parts = []
    for p in cort:
        m = re.match(r'([lr]h)\.pial\.DK\.(\w+)\.obj$', os.path.basename(p))
        if not m or m.group(2) in ('unknown', 'corpuscallosum'):
            continue
        v, f = read_obj(p)
        parts.append((f'{m.group(1)}.{m.group(2)}', m.group(1), v, f))
    allv = np.concatenate([x[2] for x in parts])
    origin = allv.min(0) - 1
    keys = [cluster_keys(v, CORTEX_CELL, origin) for _, _, v, _ in parts]
    uk, inv = np.unique(np.concatenate(keys), return_inverse=True)
    cv = np.zeros((len(uk), 3)); cnt = np.zeros(len(uk))
    np.add.at(cv, inv, allv); np.add.at(cnt, inv, 1); cv /= cnt[:, None]
    per = []
    for (name, hemi, v, f), k in zip(parts, keys):
        per.append(clean_faces(np.searchsorted(uk, k[f])))
    F = np.concatenate(per)
    cn = normals(cv, F)
    if np.mean(np.sum(cn * (cv - cv.mean(0)), 1) > 0) < 0.5:
        cn = -cn
    P.append(cv); N.append(cn)
    for (name, hemi, _, _), ff in zip(parts, per):
        groups.append((name, hemi, ff + base))
    base += len(cv)

    # subcortical structures, each on its own finer grid
    for p in sub:
        nm = os.path.basename(p)[:-4]
        if SKIP_SUB.search(nm):
            continue
        v, f = read_obj(p)
        f = orient_outward(v, f)
        k = cluster_keys(v, SUB_CELL, v.min(0) - 1)
        uk2, inv2 = np.unique(k, return_inverse=True)
        sv = np.zeros((len(uk2), 3)); c2 = np.zeros(len(uk2))
        np.add.at(sv, inv2, v); np.add.at(c2, inv2, 1); sv /= c2[:, None]
        ff = clean_faces(np.searchsorted(uk2, k[f]))
        hemi = 'lh' if nm.startswith('Left') else 'rh' if nm.startswith('Right') else 'mid'
        P.append(sv); N.append(normals(sv, ff)); groups.append((nm, hemi, ff + base)); base += len(sv)

    Pall = np.concatenate(P); Nall = np.concatenate(N)
    ctr = (Pall.max(0) + Pall.min(0)) / 2
    Pq = np.round((Pall - ctr) * 100).astype(np.int16)
    Nq = np.clip(np.round(Nall * 127), -127, 127).astype(np.int8)
    b64 = lambda a: base64.b64encode(np.ascontiguousarray(a).tobytes()).decode()
    G = [{'id': name, 'hemi': hemi, 'outer': bool(OUTER.search(name)), 'tris': len(idx),
          'idx': b64(idx.astype(np.uint32).ravel())} for name, hemi, idx in groups]
    meta = {'credit': CREDIT, 'license': 'CC BY-SA 3.0 Unported', 'license_url': 'https://creativecommons.org/licenses/by-sa/3.0/',
            'frame': 'FreeSurfer surface RAS, mm, centred', 'scale': 0.01, 'verts': int(len(Pall)),
            'tris': int(sum(g['tris'] for g in G)), 'cell_mm': CORTEX_CELL, 'groups': len(G)}
    body = json.dumps({'meta': meta, 'pos': b64(Pq), 'nrm': b64(Nq), 'groups': G}, separators=(',', ':'))
    sig = hashlib.sha1(body.encode()).hexdigest()[:16]
    tmp = out_js + '.tmp'
    with open(tmp, 'w') as fh:
        fh.write(f'/* brain-mesh {sig}: generated by tools/meshpack.py, do not edit.\n'
                 f' * {CREDIT}\n * Licence: CC BY-SA 3.0 Unported, https://creativecommons.org/licenses/by-sa/3.0/ (share-alike: see NOTICE). */\n'
                 'window.BRAIN_MESH=' + body + ';\n')
    os.replace(tmp, out_js)
    return {**{k: v for k, v in meta.items() if k != 'credit'}, 'built_s': round(time.time() - t0, 1), 'out': os.path.relpath(out_js, ROOT)}


if __name__ == '__main__':
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    out = sys.argv[2] if len(sys.argv) > 2 else os.path.join(ROOT, 'web', 'brain-mesh.js')
    print(json.dumps(pack(os.path.abspath(sys.argv[1]), out), indent=1))
