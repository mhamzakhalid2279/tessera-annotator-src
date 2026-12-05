# Tessera

A general-purpose annotation workbench for images and text. One tool, every
shape type, every common export format, and an assistant that can rewrite the
tool itself when your next task needs something the default does not do.

Runs entirely on your machine. Your files are read where they sit and never
copied, moved or modified.

---

## Run it

```bash
cd tessera
python run.py
```

That is the whole install. Tessera uses only the Python standard library, so
there is nothing to `pip install` before the first run. It starts a local
server on 127.0.0.1 and opens your browser.

Optional extras, each unlocking one feature:

```bash
pip install pillow openpyxl cryptography
```

| Package        | Without it                                              |
|----------------|---------------------------------------------------------|
| `pillow`       | No TIFF/HEIC support, no filmstrip thumbnails, no mask export |
| `openpyxl`     | No Excel export (every other format still works)         |
| `cryptography` | Saved API keys fall back to weaker at-rest protection    |
| `pillow-heif`  | No iPhone `.heic` photos                                 |

Flags: `--port 9000`, `--no-browser`, `--safe` (ignore any assistant variant
and run the default app).

### The desktop app (1.5)

`packaging/` builds a self-contained app — no Python needed on the target
machine:

    packaging\build_windows.ps1 -Installer     (Windows: folder, zip, setup.exe)
    packaging/build_macos.sh                   (macOS: Tessera.app + .dmg)

It opens in its own window. Your projects, settings and models live in
`%LOCALAPPDATA%\Tessera` (Windows) or `~/Library/Application Support/Tessera`
(macOS), so updating the app never touches them. The packaged app never
downloads anything on its own; models come only from Settings → Models.
macOS builds must be made on a Mac, or by the included GitHub workflow.

### Running it from Trae / VS Code

Open the `tessera` folder, then run `run.py`. The browser window is the app.
Nothing else needs configuring.

---

## Annotating

Point a new project at a folder. Subfolders are included. Images and text
files can live side by side in one project — Tessera switches modes per item.
The folder bar in the New project dialog is typeable, so you can paste a path
like `D:\datasets\rice` instead of clicking down to it.

Draw with no classes defined and Tessera creates one called `object` rather
than leaving you with an unlabelled shape and no explanation. Rename it in the
side panel.

**Shapes:** box, rotated box, polygon, polyline, circle, ellipse, point, and a
brush that traces itself into a polygon when you let go. Any mix of them can
sit on the same image.

**Editing:** the select tool moves shapes and drags handles. Alt-click an edge
to add a vertex, alt-click a vertex to remove it. Erase deletes whatever you
click, or drag across several to clear them at once.

**Edge snapping.** Paint roughly over an object with the brush and Tessera
pulls the outline onto its real boundary when you let go. A shape you already
have can be tightened the same way — select it and press `G`, or use *Snap to
edges* in the side panel.

How it decides where the edge is: the stroke is read as a trimap. Deep inside
is certainly the object, a band either side of the stroke edge is undecided,
and beyond that is certainly background. The image then settles the undecided
band. Edge strength alone is not enough — a single object contains dozens of
strong internal edges, from panel lines to shadows to printing — so every
method here is anchored by the stroke's region statistics and uses edges only
to choose between candidates inside the band.

Before deciding where the edge is, Tessera asks a different question: how far
does the object extend? Colour cannot answer that when an object sits on its
own shadow — a car's underside and the shadow beneath it are the same darkness,
so a stroke that spilled downward gets a puddle welded to the bumper. A
detector answers it, because everything outside a tight box is background by
construction. On a scene built to reproduce that failure, IoU went **0.75 →
0.98**. The box has to be tight: 14px of padding gave most of the loss back.

The detector layer is optional and skipped if nothing is installed. See
`models/README.txt` — `pip install ultralytics` is the whole setup.

Three snapping backends, best available wins, switchable in **Settings → Drawing**:

| Backend | Needs | Notes |
|---|---|---|
| SAM | `onnxruntime` + a model in `models/` | Strongest on soft or cluttered edges |
| GrabCut | `opencv-python-headless` | Very good, no download, ~0.5s per stroke |
| Colour band | `numpy` | Fast, weaker on heavily textured objects |

Measured on synthetic scenes with deliberately sloppy strokes: a 56px stroke
went from **0.61** as painted to **0.99** after snapping. A stroke that spilled
into a hard cast shadow went from **0.64** painted, to **0.73** with colour
alone, to **0.99** with the detector layer in front.

**Hollow objects.** A gap your stroke encloses is treated as *inside* the
object, because sweeping along an outline is far more common than annotating a
donut. To keep a hollow, rub it out explicitly with **Alt-drag** while painting.
That is the only thing that creates a hole, so the result is never a guess.
Holes survive editing, saving, and export to COCO (as RLE, the only faithful
form), segmentation masks and Tessera's own JSON. YOLO, VOC and LabelMe have no
way to express a hole, so those exports carry the outer ring only.

For the SAM backend, drop a matching encoder/decoder ONNX pair into `models/`
— for example `mobile_sam_encoder.onnx` and `mobile_sam_decoder.onnx` — and
install `onnxruntime`. Tessera detects them at startup and shows the method in
Settings. If anything about the model fails at runtime it falls back to
GrabCut rather than losing your stroke.

**Text:** select a passage to label it. Spans are stored as character offsets,
so they survive re-rendering and export cleanly to CoNLL or JSONL.

Press `?` in the app for the full keyboard map. The short version: left hand on
`v b r p l c e k d x` for tools, `1`–`9` for classes, `a`/`s` to move between
items, `f` to fit, `+`/`−`/`0` to zoom, `h` to hide annotations, `i` to collapse
the side panel, `space` to pan. Scroll zooms at the pointer.

Everything saves as you go. The status bar bottom-right says `Saved` when the
last change has reached disk; `Ctrl+S` forces it.

---

## Auto-annotation

The **Auto** button, or `W`. Type what you are looking for, choose how much of
the project to cover, and a detector writes the annotations.

**Find objects.** One or more class names, boxes or polygons, and a scope —
this image, a numbered range, everything, or only images with nothing on them
yet. Polygons take each detected box and trace it onto the object, so they cost
more time and come back tighter than any box.

**Tighten annotations.** A second pass over what the first one produced,
pulling each shape onto the real boundary. This runs in the background: close
the dialog, carry on labelling, and the status bar keeps the count until it
tells you it has finished.

Every shape either pass writes is marked `auto` in the side panel, so you can
see at a glance what a machine produced and what you drew. They are ordinary
shapes otherwise — move them, reshape them, relabel them, delete them.
**Clear auto annotations** removes machine-made shapes from a scope and leaves
anything hand-drawn alone.

**What it needs.** A detector, same as edge snapping:

    pip install ultralytics

With that, any word works — Tessera uses an open-vocabulary checkpoint, so
"wheelie bin" is as valid as "car". With only an ordinary YOLO installed you
get the 80 COCO classes, and the dialog says so rather than silently finding
nothing.

### Two engines (1.5)

| Engine | Model | Good at | Speed (CPU) |
|---|---|---|---|
| **Accurate** | OWLv2 | unusual objects, aerial and drone views, find-by-example | ~7 s / image |
| **Fast** | YOLO-World (X or L) | everyday objects | ~1 s / image |

*Auto* uses the accurate engine when it is installed. Get either from
**Settings → Models** — one click, downloaded once from the publisher.

Measured (mAP50, higher is better):

| Data | 1.4 (YOLO-World S) | 1.5 accurate |
|---|---|---|
| Aerial (DOTA) | 0.003 | **0.208** |
| Drone (VisDrone) | 0.151 | **0.333** (0.423 with *Small objects*) |
| Everyday (COCO) | 0.560 | **0.668** |
| Pills, F1 at default threshold | 0.00 | **0.83** |

The last row is why 1.4 needed a very low threshold: its scores for anything
uncommon sit below 0.01, so the right answers were there but hidden.

**Learn from my boxes.** Draw a box or two of a class by hand, then run. Your
boxes are used two ways: as image examples ("find more like this", accurate
engine), and to pick each class's threshold by checking what reproduces your
own labelling on the images you drew on. With one labelled image: pills F1
0.88 → 0.95, COCO 0.36 → 0.42. You don't have to box everything on that
image: if it holds many more look-alike objects than you boxed, the unboxed ones
are not counted as mistakes, and the threshold goes in the gap between object
and background scores instead (a pile of ~150 pills with two boxed: 25 kept
before, 91 now; fully labelled images are unaffected). Examples work best when they cover the variety
you expect — a car seen straight down and one seen at an angle, say. Detections
that land on a box you already drew are skipped.

**Small objects.** Reads the image as 768 px tiles. Drone imagery mAP 0.33 →
0.42, about 3× slower. It hurts large objects, so it is off unless you tick it.

**Polygons** use SAM 2.1 when it is installed (Settings → Models): each box is
outlined in one pass, sharper than GrabCut.

**On tightening, honestly.** It helps most when boxes are loose. Measured
against ground truth: a box 10% too large gained about +0.12 IoU, one 45% too
large +0.29, while an already-perfect box lost about 0.17 — refinement trims
into the object at the extremities. Polygons improved in every case tested
(0.958 → 0.977). Two safeguards apply: a result that no longer overlaps the
original enough is rejected as a different object, and a box that collapses to
under half its area is rejected as having locked onto a part rather than the
whole. Both counts are reported when the run ends.

---

## Getting data out

| Format | Notes |
|---|---|
| YOLO detection / segmentation / oriented boxes | plus `classes.txt` and a ready `data.yaml` |
| COCO instances | boxes and polygons, with attributes preserved |
| Pascal VOC | one XML per image |
| Segmentation masks | semantic (class ids) and instance (per-shape ids) PNGs |
| LabelMe, CreateML | for existing pipelines |
| CSV / Excel | one row per shape, with a summary sheet |
| Tessera JSON | lossless; re-importable |
| JSONL / CoNLL | text spans |

Circles and ellipses are sampled to polygons on the way out, so a shape drawn
with the fastest tool still exports as a proper segmentation mask.

Imports run the other way for YOLO, COCO, VOC and Tessera JSON. Files are
matched by name, ignoring folder layout. YOLO coordinates are fractions of the
image size, so Tessera needs each image's dimensions — anything it has not
opened yet is skipped and listed rather than guessed at.

---

## The assistant

Optional. It does nothing until you add an API key in **Settings → Assistant**,
and the whole panel disappears if you set `LLM_ENABLED = False` in `config.py`.

**Ask** answers questions about using the tool.

**Build** reads the app's own source and writes changes to it — a different
layout, an extra export format, a tool that behaves the way your task needs.

### How the boundary is drawn

The default annotator in `core/` and the assistant in `llm/` are separate, and
the wall between them is enforced on the server, not by asking the model
nicely. Nothing typed in the chat can move it.

**Reading.** An allow list, then a deny list that wins ties. The assistant can
read `core/`, `config.py` and its own variants. It cannot read `data/`
(your projects, annotations, settings, exports), the `llm/` package itself, any
`.key` or `.env` file, or logs. **Settings → Security** shows you the resolved
list and lets you open the exact files it is given.

**Writing.** Confined to `variants/`, checked by real path after symlinks are
resolved, against the specific variant folder. There is no code path by which a
model writes into `core/`. Extensions are limited to code and text.

**Leaving your machine.** Only your chat messages and the source files above.
Annotations and absolute paths are off by default and are switches you control.
Everything outbound is scrubbed for API keys, tokens, emails and home
directory paths first. API keys are stored encrypted with a key derived from
this machine, written `0600`, and are never returned by any HTTP route.

**Applying.** A change arrives as a card with a per-file diff. Nothing is
written until you press Apply. Web files take effect on reload; Python is
staged and loads only after a restart you initiate, so a bad backend edit can
never take over the session you are working in. Every change is a numbered
revision with a snapshot, so Undo always works.

**Making it permanent.** Copying a variant into `core/` is a separate action
you take in Settings, never something a model can do. It takes a full
timestamped backup first, restorable in one click.

If a variant ever leaves the app broken, `python run.py --safe` starts the
default annotator and ignores every overlay.

---

## Layout

```
tessera/
├── run.py              entry point
├── config.py           every tunable: ports, formats, palette, security policy
├── core/               the default annotator — the assistant may read, never write
│   ├── store.py        projects, items, annotations
│   ├── refine.py       edge snapping: trimap, three backends, hole handling
│   ├── detect.py       object detection, open and closed vocabulary
│   ├── autolabel.py    auto-annotation and the background tightening pass
│   ├── jobs.py         background job runner with progress and cancellation
│   ├── exporters.py    all export formats
│   ├── importers.py    YOLO / COCO / VOC / native
│   ├── server.py       local HTTP server, static overlay resolution
│   ├── routes.py       the API
│   └── web/            the interface
├── llm/                the assistant — isolated from core
│   ├── policy.py       the read/write boundary
│   ├── redact.py       outbound scrubbing
│   ├── keystore.py     encrypted key storage
│   ├── sandbox.py      variant validation, revisions, promotion, backups
│   ├── prompts.py      the assistant's whole instruction surface
│   └── agent.py        chat and build loops
├── variants/           assistant-written code lives only here
└── data/               projects, annotations, exports, backups, settings
```

`config.py` is where to look first. Ports, image extensions, tool defaults,
class colours, export formats, keyboard map and the security policy are all
there, and nothing else in the codebase hardcodes them.

---

## Adding an export format by hand

Write `_export_yourformat(pid, out, scope, only_item, include_unlabeled)` in
`core/exporters.py`, register it in `_DISPATCH`, and add a line to
`EXPORT_FORMATS` in `config.py`. Use `shape_bbox()` and `shape_polygon()` —
they reduce every shape type to two canonical forms, so you never handle
ellipse maths yourself. It appears in the Export dialog on restart.
