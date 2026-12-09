# brain-sim

**Watch an AI agent setup think, on a real 3D brain.**

brain-sim draws a real human brain (an anatomical mesh of one person's cortex and deep structures) and lights it up with what your agent setup did in the last hour. A prompt lights the auditory cortex. Recalling a memory note lights the hippocampus. A guard that blocks an action lights the "stop" area of the frontal lobe. A hook firing lights the brainstem, which is where reflexes live. Moving lights travel along real named nerve pathways whenever one step of a session sets off the next.

It reads a [Claude Code](https://docs.anthropic.com/en/docs/claude-code) install out of the box, and anything else through a small JSON format. It ships with a **synthetic demo**, so you can open it before connecting anything.

![The brain replaying an hour of synthetic agent activity](docs/screenshots/overview.png)

| A region's card | A dark region: something this setup does not do yet | Phone |
|---|---|---|
| ![Memory card](docs/screenshots/card-memory.png) | ![Dark region card](docs/screenshots/card-dark-region.png) | ![Phone view](docs/screenshots/phone.png) ![Phone card](docs/screenshots/phone-card.png) |

*All screenshots show the synthetic demo. No real person, machine or session appears anywhere in this repository.*

## Start in one command

```sh
open web/index.html          # macOS; or double-click it. Plays the synthetic demo. No install, no server.
```

Or serve it locally:

```sh
python3 -m brainsim serve    # http://127.0.0.1:8765 (local only)
```

### See your own Claude Code setup

```sh
python3 -m brainsim claude          # reads ~/.claude, writes web/data.js, then open web/index.html
python3 -m brainsim serve --live    # rebuilds every minute; the open page picks it up by itself
```

Options: `--dir PATH` (another Claude Code folder), `--project NAME` (one folder under `projects/`), `--window SECONDS` (default one hour, at most 7 days), `--baseline-days N` (the days before the window that define "a usual hour", default 7; 0 = none), `--no-schedules`.

`web/data.js` describes **your** setup. It is git-ignored on purpose. Keep it off the internet.

### Feed it anything else

Write events in the [brain-sim/1 JSON format](docs/EVENT-FORMAT.md) and run `python3 -m brainsim json your-file.json`. You can also **drag the file onto the open page**: it is read in that browser tab and never uploaded. The [adapter guide](docs/ADAPTERS.md) shows how to write an adapter for another agent framework in about 40 lines.

**Longer windows:** `--window` can replay up to 7 days. Brightness and the cards then compare the average per hour with a usual hour, and the labels name the span ("the last 6 hours"); windows of most of a day or more show the date with every time. A busy window replays at most 6,000 events, but the counts on the cards stay exact.

Requirements: Python 3.9+ (standard library only) and a browser with WebGL. Rebuilding the mesh needs numpy. The tests need Playwright and Pillow for the render checks.

`serve` answers this machine only. It refuses other `Host` headers, and gives `data.js` only to the page itself: the check is made on the file's identity, so no spelling of the path gets past it. It never lists folders and marks every response `nosniff`. If you host the page somewhere, serve it with gzip: the mesh is 9 MB raw and about 4 MB compressed, and the page shows only "Loading the brain…" until it has all of it.

## What lights up, and why

Each region is a real structure from the mesh, lit by the part of an agent setup that does a similar job. Every card on the page states the neuroscience it leans on and grades it: **well established**, **supported** or **debated**.

| Region | Anatomy | Lit by |
|---|---|---|
| Hearing the prompt | Auditory cortex | a person's message arriving |
| Holding the plan | Prefrontal cortex | plan and to-do updates |
| Putting it into words | Broca's area (left inferior frontal) | the agent's replies |
| Saying no | Right inferior frontal cortex | a guard blocking an action, a denied permission |
| Doing the work | Motor cortex | shell commands, edits, writes, outside (MCP) tools |
| Reading | Visual cortex | reading files and web pages |
| Finding the way | Parietal cortex | grep, glob, web search |
| Stepping back | Default-mode network | the agent summarizing its own context |
| Noticing something is wrong | Insula and anterior cingulate | tool errors, API errors, interruptions |
| Remembering | Hippocampus | memory notes recalled and saved (**long-term memory**) |
| Linking ideas | Temporal pole | a recalled note that links to other notes |
| Marking what matters | Amygdala | a note marked important (a correction, a hard rule) |
| Passing word along | Thalamus | handing work to helper agents, and their reports |
| Choosing what runs | Basal ganglia | every tool call is chosen here before it runs |
| Learning from mistakes | Cerebellum | an error followed by a successful retry |
| Reflexes | Brainstem | **hooks**, which run without the agent deciding |
| Keeping time | Hypothalamus (the body clock) | **scheduled** and headless jobs waking up |
| Learning from surprise | Nucleus accumbens | an outcome that differs from a recorded prediction |

**Brightness** is this hour against a usual hour, so a normal hour glows at about half strength. **Dark regions** are jobs this setup does not do: no memory folder means a dark hippocampus, no hooks means a dark brainstem. The card says how to light it. Most setups leave "Learning from surprise" dark, and that is honest.

**Honest limits.** An agent setup does not work like a brain. This is a map by analogy that borrows only mechanisms with good evidence, and it says so on every card. "Left brain / right brain" personalities, "we only use 10%" and "dopamine is pleasure" are myths, and this project does not use them. Sessions alternate between hemispheres only to spread the picture out. That choice means nothing.

## Privacy

brain-sim is built so that your prompts, files and notes cannot reach the page:

- **Nothing in the format can hold free text.** Events carry a kind from a fixed list, a time, a session number, a helper number, a tool name from a fixed list and a hook name from a fixed list. Session IDs become 1, 2, 3. MCP tool names become "outside" (an outside tool), and other unknown tool names become "other". Anything else is dropped. See [`brainsim/format.py`](brainsim/format.py).
- **The page applies the same rules** to a file you drop on it.
- **The writer checks its own output twice before writing.** First, every key and string must be a schema word, so no name, path, prompt or note can be in it, your login name included. Second, there must be no email, phone number, home-folder path, key or IP address anywhere. If either check finds something, it refuses and says why. In live mode it keeps saying so on every rebuild.
- Every sentence on screen comes from a template. Nothing is fetched from the internet when you view it.
- The repo itself is checked by `tests/test_privacy_gate.py`. It scans every file git would publish and every version in git history, including image text chunks and the full mesh file. It also reads text inside simple PDFs (uncompressed or Flate text; PDFs from real PDF writers encode their glyphs and are NOT readable to it), zlib, gzip and zip files, UTF-16 files, JPEG metadata (and flags a GPS position), PNG text chunks and git metadata (authors, messages, time zones, file names). It decodes base64 (url-safe and nested), hex, percent-encoding, HTML entities, `\u`/`\x` escapes, full-width letters and zero-width characters, and, for your own terms, reversed text and rot13. Put your names, machine names and id shapes in `~/.config/brain-sim/deny.txt`, which lives outside the repo and is never committed. Then run the gate before you publish a fork. Multi-word names are matched in either order and across spaces, dots, slashes, commas, dashes and similar separators. It cannot see words split into pieces in code (`'na' + 'me'`) or by markup, initials (`J. Doe`), look-alike letters from other alphabets, double or chained encodings (gzip then base64, percent-encoded twice, quoted-printable, UTF-7), text inside pixels, glyph-encoded PDF text, or archives other than gzip and zip. Check PDFs and screenshots by eye. Publish with `git push`, never by copying the folder: local review files and your own `web/data.js` live beside the code and are kept out only by git.

## Tests

```sh
python3 -m unittest discover -s tests -t . -v
```

The suite covers the following. When a dependency is missing, a test is skipped and says so out loud. It never passes silently.

- **Adapter parsing:** a fake Claude Code folder in the real transcript format, with every event kind and planted personal data. The test proves exact counts and zero leaks.
- **Format and scrub:** free text has nowhere to go, unknown values are dropped and counted, and the writer refuses a leak.
- **Shipped files:** the region map is in sync, the demo is reproducible, and every region finds its anatomy.
- **Privacy gate:** scans every file this repo would publish, including a negative test that proves it catches planted data.
- **Render smoke:** a throwaway headless Chrome (temporary profile, mock keychain) checks that the brain draws, every region maps, cards fill in, the page strips a hostile dropped file, and the page still works without WebGL.

## Layout

```
web/            the page: index.html, app.js, style.css, regions.js, brain-mesh.js, demo-data.js, vendor/
brainsim/       Python: format.py (the contract), scrub.py, demo.py, adapters/, regions.json, CLI (__main__.py)
tools/          meshpack.py (rebuild the mesh from the Brainder OBJ files), shoot.py (screenshots)
docs/           EVENT-FORMAT.md, ADAPTERS.md, screenshots/
tests/          unittest suite
```

More detail is in [ARCHITECTURE.md](ARCHITECTURE.md).

## Licence and credits

- **Code:** MIT ([LICENSE](LICENSE)).
- **Brain mesh** (`web/brain-mesh.js`): adapted from **"Brain for Blender" by Anderson M. Winkler** ([brainder.org](https://brainder.org/download/brain-for-blender/)), licensed **[CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/)**. The mesh is **share-alike**: if you redistribute it or a changed version, credit the author, link the licence, say what you changed, and share it under CC BY-SA 3.0. The MIT licence does not cover the mesh. Screenshots that show the mesh carry the same terms. Details are in [NOTICE](NOTICE).
- **three.js** r170: MIT. **IBM Plex Sans**: SIL Open Font License 1.1. Their full licence texts are in `LICENSES/`. The CC BY-SA 3.0 licence is included by its URI (`LICENSES/CC-BY-SA-3.0.txt`), which its section 4(a) allows.
- The anatomy comes from one FreeSurfer subject (Desikan-Killiany cortical parcels plus subcortical segmentation). It is one real brain, not an average.
