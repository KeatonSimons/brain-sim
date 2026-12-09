# Architecture

```
  your setup                adapter (Python)               contract                    page (browser, no server needed)
 ─────────────────     ─────────────────────────     ──────────────────────     ─────────────────────────────────────────────
  ~/.claude      ──▶   adapters/claude_code.py  ─┐
  any JSON file  ──▶   adapters/jsonfeed.py     ─┼─▶  brain-sim/1 document  ──▶  web/data.js ─┐
  your framework ──▶   your adapter (examples/) ─┘    format.normalize()                     ├─▶ app.js: regions → mesh,
  (nothing)      ──▶   demo.py (synthetic)      ───▶  web/demo-data.js ─────────────────────┘    events → signals, replay
                                                                                                 + regions.js + brain-mesh.js
```

## Three parts, one contract

1. **Adapters** (`brainsim/adapters/`) read a source and emit events. They know about their source and nothing about brains.
2. **The format** (`brainsim/format.py`, documented in `docs/EVENT-FORMAT.md`) is the contract. `normalize()` keeps schema fields only: kinds, times, small integers, and names from fixed lists. It is also the privacy boundary. Text has no field to live in, so no adapter bug can put a prompt on screen.
3. **The page** (`web/`) does all the brain work: which region an event lights, how bright a region is, which pathway a signal takes, and the replay. Anyone can feed it without touching Python, and the mapping lives in one place.

`brainsim/regions.json` is the region map, the one file to edit to change what lights what. `python3 -m brainsim demo` copies it to `web/regions.js` so the page works over `file://`. A test fails if the two copies drift.

## The page

**Mesh.** `web/brain-mesh.js` holds one shared vertex buffer (int16 positions at 0.01 mm, int8 normals) and 87 named index groups, one per anatomical structure: `lh.superiorfrontal`, `Left-Hippocampus`, and so on. Each region in `regions.json` claims structures by regex at load time. That is why remapping never requires re-packing the mesh. `tools/meshpack.py` rebuilds the file from the Brainder OBJ files. All cortex parcels are clustered on one shared grid, so neighbouring parcels keep their shared edge vertices and no seams open between regions. The result is about 422k triangles, drawn at 60 fps at 2560×1440 on a laptop GPU.

**Look.** The cortex is drawn as glass: a depth pre-pass, then additive fresnel shading. Deep structures (hippocampus, thalamus, basal ganglia, amygdala) glow through it. Each region's steady glow is `level = n / (n + usual)`: this hour's events against a usual hour, so a usual hour reads as half bright. Events add short pulses on top. Bloom is a two-level separable blur done with three.js core only, then ACES tone mapping, a soft radial background and dithering against banding. No post-processing library is used.

**Signals.** Each `session:agent` pair is a stream. When an event follows the previous event of the same stream within 10 minutes, a light travels from the earlier event's region to this one. It follows the shortest route over the named pathways in `regions.json → paths` (arcuate fasciculus, uncinate fasciculus, corticostriatal pathway and others), and it never passes through a dark region. Tool calls route through the basal ganglia ("choosing what runs") on the way to the region doing the work.

**Replay.** The window, one hour by default, plays in 4 minutes on a loop. The About button (top left, every screen size) opens the credits and licences. The timeline shows events per minute, with errors and blocks in red. Click or drag it to seek. Space pauses.

**Dark regions.** A region with a `needs` capability (memory, links, hooks, guards, schedules, predictions) that the setup reports as 0, and that no event lit, is drawn in a dim violet. Its card says what to add to light it.

**Failure modes, all loud:**

| failure | what the page does |
|---|---|
| no WebGL | a plain warning; cards, captions and the timeline still work |
| graphics reset | "Reload the page" |
| any script error | a warning line on screen |
| missing region map, mesh or vendor file | names the missing file |
| a region whose patterns match no mesh structure | lists it |
| a bad dropped file | "That file could not be shown", with the reason |
| data older than 30 min | the status corner turns amber and says how old it is |

**Live mode.** `python3 -m brainsim serve --live` rebuilds `web/data.js` every minute in a background thread. It never stops serving. Every failed rebuild, including a privacy refusal, is printed as `REBUILD FAILED`, and the loop keeps trying (a test checks this). The open page re-reads `data.js` every 60 s and swaps the data in place, with no reload. The server refuses other `Host` headers (DNS rebinding) and cross-site reads of `data.js`, and never lists folders.

## Privacy, in layers

1. **Format:** no text fields. Session keys become 1, 2, 3. Unknown tool and hook names are replaced. Unknown fields are dropped.
2. **Adapter:** reads text only to classify it (is this note important? is this error a permission denial?) and never puts it in an event.
3. **Writer:** `write_data()` requires every key and string to be a schema word, then scans the output for emails, phone numbers, home paths, keys and IP addresses. If either check fails, it refuses (`LeakError`: exit 3 from the CLI, `REBUILD FAILED` in live mode). Tests check the refusal, and check that short login names such as `ted` (inside "generated") are not false alarms.
4. **Page:** `normalizeDoc()` applies the same schema to anything dropped on it, and builds every on-screen sentence from templates. A hostile file (HTML in a kind, text fields) is tested.
5. **Repo:** `tests/test_privacy_gate.py` scans every file git would publish and every blob in git history. It reads PNG text chunks and readable runs in other binary files, and decodes base64 and hex runs back to text. It uses generic patterns plus your own deny list, which it reads from a file outside the repo. Negative tests prove it catches planted data of each kind.

## Science grading

Every region card states the claim it leans on and grades it **well established**, **supported** or **debated**. The rules: map a job to a structure only where the neuroscience for that structure's function is at least supported. Label contested claims, such as the right inferior frontal cortex as a "stop centre" or the salience network as a mode switch, as debated. Name popular myths as myths: the amygdala as a "fear centre", dopamine as the "pleasure chemical". Never use left-brain/right-brain personality ideas. Hemispheres alternate by session number for visual spread only.

## Tests

`python3 -m unittest discover -s tests -t .` runs about 50 tests in under two minutes. The render tests use a throwaway headless Chrome with a fresh temporary profile and `--use-mock-keychain`, so nothing appears on screen. See the README for the list.
