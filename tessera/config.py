"""
Tessera — central configuration.

Everything tunable lives here. Nothing else in the codebase hardcodes a port,
a path, a limit or a feature flag. Edit this file (or the in-app Settings
screen, which writes to data/settings.json and overrides these defaults).
"""

import os
import sys
from pathlib import Path

# ─── Identity ────────────────────────────────────────────────────────────────
APP_NAME = "Tessera"
APP_TAGLINE = "General-purpose annotation workbench"
VERSION = "1.5.0"

# ─── Server ──────────────────────────────────────────────────────────────────
HOST = "127.0.0.1"          # loopback only. Never bind 0.0.0.0 without auth.
PORT = 8777                 # if busy, run.py walks upward to PORT_SCAN_LIMIT
PORT_SCAN_LIMIT = 40
OPEN_BROWSER_ON_START = True
REQUEST_MAX_BYTES = 256 * 1024 * 1024   # 256 MB — big mask payloads / bulk saves

# ─── Paths ───────────────────────────────────────────────────────────────────
# Two roots. ROOT holds the code and is read-only in the packaged app. HOME
# holds everything that changes: data/, variants/ and downloaded models. From a
# source checkout they are the same folder, exactly as before.
FROZEN = bool(getattr(sys, "frozen", False))      # running from the packaged app
ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) if FROZEN \
    else Path(__file__).resolve().parent


def _user_home() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / APP_NAME


HOME = Path(os.environ["TESSERA_HOME"]).resolve() if os.environ.get("TESSERA_HOME") \
    else (_user_home() if FROZEN else ROOT)
CORE_DIR = ROOT / "core"
WEB_DIR = CORE_DIR / "web"
LLM_DIR = ROOT / "llm"
VARIANTS_DIR = HOME / "variants"        # LLM-authored code lands here. Only here.
DATA_DIR = HOME / "data"                # projects, annotations, settings, keys
MODELS_DIR = HOME / "models"            # weights you add or the app downloads


def model_dirs() -> list[Path]:
    """Where model weights are looked for, first match wins."""
    out = [MODELS_DIR]
    if os.environ.get("TESSERA_MODELS"):
        out.insert(0, Path(os.environ["TESSERA_MODELS"]))
    out += [ROOT / "models", ROOT]
    seen, uniq = set(), []
    for p in out:
        if str(p) not in seen:
            seen.add(str(p))
            uniq.append(p)
    return uniq


def find_model(name: str) -> Path | None:
    for base in model_dirs():
        if (base / name).exists():
            return base / name
    return None
PROJECTS_DIR = DATA_DIR / "projects"
EXPORTS_DIR = DATA_DIR / "exports"
BACKUPS_DIR = DATA_DIR / "backups"
LOG_FILE = DATA_DIR / "tessera.log"

# ─── Media ───────────────────────────────────────────────────────────────────
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff",
              ".gif", ".ppm", ".pgm", ".jfif", ".heic", ".heif"}
TEXT_EXTS = {".txt", ".md", ".json", ".jsonl", ".csv", ".tsv", ".log", ".xml"}
RECURSIVE_IMPORT = True
FOLLOW_SYMLINKS = False
THUMB_SIZE = 160            # filmstrip thumbnail long edge, px
THUMB_QUALITY = 72

# ─── Annotation engine defaults (overridable per project in Settings) ────────
DEFAULTS = {
    # tools shown in the left rail; order is respected
    "enabled_tools": ["select", "bbox", "rbox", "polygon", "polyline",
                      "circle", "ellipse", "point", "brush", "erase"],
    "default_tool": "bbox",

    # drawing behaviour
    "min_shape_px": 4,             # discard accidental click-drags smaller than this
    "polygon_close_radius": 10,    # screen px to snap onto the first vertex
    "brush_size": 24,
    "brush_simplify": 1.6,         # Douglas–Peucker epsilon (world px)
    "refine_brush": True,          # snap each stroke to the object under it
    "refine_backend": "auto",
    "refine_band": 16,
    "refine_detector": True,       # find a tight box before snapping the edge
    "detect_backend": "auto",
    "detect_confidence": 0.25,
    "detect_classes": "",          # comma separated; empty accepts anything
    "magnetic_vertices": True,
    "snap_to_edges": False,
    "constrain_to_image": True,

    # display
    "stroke_width": 2,
    "fill_opacity": 0.18,
    "show_labels": True,
    "show_vertices": True,
    "show_crosshair": True,
    "show_minimap": True,
    "label_font_px": 12,
    "grid": "none",                # none | thirds | fine
    "theme": "graphite",           # graphite | slate | contrast

    # workflow
    "autosave": True,
    "autosave_debounce_ms": 700,
    "undo_depth": 200,
    "copy_forward": False,         # carry last image's shapes onto the next one
    "confirm_delete": False,
    "require_label": True,         # a shape must have a class before it is saved

    # export
    "default_export": "yolo_detect",
    "export_include_unlabeled": False,
    "yolo_precision": 6,
}

# ─── Boundary refinement ─────────────────────────────────────────────────────
# A brush stroke marks roughly where an object is; the refiner decides exactly
# where its edge falls. See core/refine.py for how each backend works.
REFINE = {
    "enabled": True,
    "backend": "auto",          # auto | sam | grabcut | colorband
    "auto_on_brush": True,      # refine every stroke as you release it
    "band_px": 16,              # how far from the stroke edge the true edge may be
    "hard_core": 2.0,           # x band_px: how deep before a pixel is probable
    # How deep a pixel must be before the refiner is *told* it is the object and
    # can never change its mind. Measured: asserting at hard_core let a stroke
    # that spilled into a shadow lock the shadow in permanently. Asserting only
    # this much deeper took the same case from 0.73 to 0.75 alone, and to 0.99
    # once a detector box was also in play.
    "assert_core": 4.0,         # x band_px
    "use_detector": True,       # ask core/detect.py for a tight box first
    # Corner rounding before simplification. Measured no improvement in outline
    # raggedness and a small accuracy cost, so it is off; kept for anyone who
    # prefers a rounder look over a tighter one.
    "smooth_rounds_contour": 0,
    "iterations": 3,            # GrabCut passes; measured: 7 is no better than 2
    "work_max_side": 1600,      # refine at this resolution, then scale back up
    "smooth": 2.0,              # Douglas-Peucker aggressiveness on the result
    "smooth_rounds": 2,         # majority-filter passes, colorband backend only
    "open_px": 1,               # remove specks
    "close_px": 2,              # close pinholes
    "min_area": 60,             # drop regions smaller than this, in pixels
    "min_hole_area": 40,        # drop holes smaller than this
    "fill_gaps": True,          # a ring-shaped stroke means "the object is in here"
    "keep_holes": True,         # hollows made with Alt-drag survive refinement
    "max_regions": 8,
    "max_vertices": 400,
    # SAM-family ONNX. Drop the two files into models/ and it is picked up.
    "model_dir": "models",
    "sam_encoder_names": ["mobile_sam_encoder.onnx", "sam_encoder.onnx",
                          "efficient_sam_encoder.onnx", "encoder.onnx"],
    "sam_decoder_names": ["mobile_sam_decoder.onnx", "sam_decoder.onnx",
                          "efficient_sam_decoder.onnx", "decoder.onnx"],
    "sam_input_size": 1024,
    "sam_points": 12,
}

# ─── Object detection ────────────────────────────────────────────────────────
# Optional layer in front of refinement. A tight box tells the refiner how far
# the object extends, which colour alone cannot decide when an object sits on
# its own shadow. Neither backend is bundled; see core/detect.py.
DETECT = {
    "enabled": True,
    "backend": "auto",          # auto | ultralytics | onnx
    "confidence": 0.25,
    "nms_iou": 0.45,
    "input_size": 640,
    # Boxes must be tight to help. Measured: 14 px of padding undid most of the
    # benefit, because the shadow came back inside the box.
    "box_pad": 4,
    # Reject a box that does not contain this much of what you painted; it is
    # about something else in the frame and is worse than no box at all.
    "min_containment": 0.75,
    "crop_margin": 0.45,        # x stroke size, context given to the detector
    "classes": [],              # empty = accept any class the detector reports
    "model_dir": "models",
    "onnx_names": ["yolov8n.onnx", "yolov8s.onnx", "yolo11n.onnx",
                   "yolov5n.onnx", "yolov5s.onnx", "detector.onnx"],
    "ultralytics_model": "yolov8n.pt",
    # Open-vocabulary checkpoint. Accepts set_classes(["anything you type"]).
    # Downloaded by ultralytics on first use, roughly 25 MB.
    "world_model": "yolov8s-worldv2.pt",
    # Larger open-vocabulary checkpoints, used in preference when present.
    "world_models": ["yolov8x-worldv2.pt", "yolov8l-worldv2.pt", "yolov8m-worldv2.pt",
                     "yolov8s-worldv2.pt"],
    # The accurate engine: OWLv2 (folder with config.json + model.safetensors).
    "owl_dir": "owlv2-base-patch16-ensemble",
    "engine": "auto",           # auto | fast | accurate | both
    "owl_confidence": 0.1,
    "fuse_weight": 0.6,         # OWLv2's share of the score when both engines run
    # Boxes you drew become image queries. Their logits run ~6 units hotter than
    # text logits, so they are shifted down and blended with the text score.
    # Measured (one labelled image): pills F1 .88 -> .95, COCO .36 -> .42.
    "example_weight": 0.3,
    "example_offset": 6.0,
    # Large frames are also read as overlapping tiles. Measured on drone
    # imagery: mAP50 0.15 -> 0.29 for the fast engine.
    "tiling": "auto",           # auto | off
    "tile_px": 640,
    "tile_overlap": 0.2,
    "owl_tile_px": 1280,
    "max_per_image": 300,
}

# ─── Box → outline (SAM 2) ───────────────────────────────────────────────────
# Polygon mode outlines each detected box with SAM when a checkpoint is present,
# otherwise with the refiner as before. See core/segment.py.
SEGMENT = {
    "sam_models": ["sam2.1_s.pt", "sam2.1_b.pt", "sam2.1_t.pt", "sam2.1_l.pt",
                   "sam2_s.pt", "mobile_sam.pt"],
    "batch": 32,                # boxes per SAM call
}

# ─── Auto-annotation ─────────────────────────────────────────────────────────
# Type a class name, let a detector find every instance across a set of images,
# then optionally run a slower pass that tightens each shape. See
# core/autolabel.py.
AUTOLABEL = {
    "enabled": True,
    "default_mode": "bbox",     # bbox | polygon
    "confidence": 0.25,
    # A refinement is only accepted when it still overlaps the original this
    # much. Below it, the refiner has locked onto a different object, and a
    # precisely wrong shape is worse than a roughly right one.
    "refine_min_iou": 0.35,
    "refine_box_pad": 12,       # context given to the refiner around a shape
    # A box is seeded from its inset interior, not its whole area, because the
    # corners of a box are almost always background.
    "refine_box_inset": 0.06,
    # Refuse a tightened box that collapsed onto part of the object. Measured:
    # box refinement gains +0.15 to +0.31 IoU on loose boxes and loses about
    # 0.03 on already-tight ones, so the guard catches the bad tail rather than
    # the ordinary case.
    "refine_max_shrink": 0.45,  # reject if the box loses more area than this
    "refine_keeps_boxes": True, # a box is tightened, not turned into a polygon
    "max_images_per_run": 5000,
    # Learning from your own boxes (accurate engine). Each hand-drawn box of a
    # class becomes a "more like this" query, and the images you labelled set
    # that class's threshold.
    "example_images": 3,        # most recently labelled images used per class
    "examples_per_image": 6,
    "auto_threshold_floor": 0.05,
    "auto_threshold_shrink": 0.8,
    "poll_ms": 700,             # how often the browser asks for progress
}

# ─── Export formats ──────────────────────────────────────────────────────────
# key: (label, file extension or "dir", supported item kinds)
EXPORT_FORMATS = {
    "yolo_detect":  ("YOLO — detection (.txt)",      "dir",   ["image"]),
    "yolo_seg":     ("YOLO — segmentation (.txt)",   "dir",   ["image"]),
    "yolo_obb":     ("YOLO — oriented boxes (.txt)", "dir",   ["image"]),
    "coco":         ("COCO instances (.json)",       ".json", ["image"]),
    "voc":          ("Pascal VOC (.xml)",            "dir",   ["image"]),
    "csv":          ("Flat table (.csv)",            ".csv",  ["image", "text"]),
    "xlsx":         ("Excel workbook (.xlsx)",       ".xlsx", ["image", "text"]),
    "tessera_json": ("Tessera native (.json)",       ".json", ["image", "text"]),
    "masks_png":    ("Segmentation masks (.png)",    "dir",   ["image"]),
    "labelme":      ("LabelMe (.json)",              "dir",   ["image"]),
    "createml":     ("CreateML (.json)",             ".json", ["image"]),
    "jsonl_ner":    ("Text spans — JSONL",           ".jsonl", ["text"]),
    "conll":        ("Text spans — CoNLL/BIO",       ".conll", ["text"]),
}

# ─── Class colour wheel ──────────────────────────────────────────────────────
# Deliberately avoids the UI accent hue so chrome never reads as an annotation.
CLASS_PALETTE = [
    "#FF6B5B", "#FFC44D", "#4ED8A0", "#4CC2FF", "#FF8ACD", "#B6E14F",
    "#FF9F45", "#5BE7DA", "#F2545B", "#9BD64B", "#59A5FF", "#FFD36E",
    "#68E0A0", "#FF7BAC", "#C9A227", "#3FD0C9",
]

# ─── LLM subsystem ───────────────────────────────────────────────────────────
LLM_ENABLED = True                  # master switch; off = the panel never appears
LLM_DEFAULT_PROVIDER = "anthropic"  # anthropic | openai | openrouter | ollama
LLM_PROVIDERS = {
    "anthropic": {
        "label": "Anthropic",
        "endpoint": "https://api.anthropic.com/v1/messages",
        "models": ["claude-sonnet-4-6", "claude-opus-4-1", "claude-haiku-4-5"],
        "needs_key": True,
    },
    "openai": {
        "label": "OpenAI",
        "endpoint": "https://api.openai.com/v1/chat/completions",
        "models": ["gpt-4.1", "gpt-4.1-mini", "o4-mini"],
        "needs_key": True,
    },
    "openrouter": {
        "label": "OpenRouter",
        "endpoint": "https://openrouter.ai/api/v1/chat/completions",
        "models": ["anthropic/claude-sonnet-4.5", "google/gemini-2.5-pro"],
        "needs_key": True,
    },
    "ollama": {
        "label": "Ollama (local)",
        "endpoint": "http://127.0.0.1:11434/v1/chat/completions",
        "models": ["qwen2.5-coder:14b", "llama3.1:8b"],
        "needs_key": False,
    },
}
LLM_MAX_TOKENS = 8000
LLM_TIMEOUT_S = 180
LLM_HISTORY_TURNS = 12

# Security posture for the assistant. These are enforced in llm/policy.py and
# are not reachable from the chat itself — no prompt can widen them.
LLM_SECURITY = {
    # Files the assistant may READ, as glob patterns relative to ROOT.
    "read_allow": [
        "core/web/**/*.html", "core/web/**/*.css", "core/web/**/*.js",
        "core/*.py", "config.py",
        "variants/*/**",
    ],
    # Hard denies, evaluated after the allow list. Wins ties.
    "read_deny": [
        "data/**", "llm/**", "**/keys.json", "**/*.key", "**/.env",
        "**/settings.json", "**/*.log", "**/annotations/**",
    ],
    # The assistant may only WRITE inside this directory. Enforced by realpath.
    "write_root": "variants",
    # Never leave the machine unless the user ticks the box in Settings.
    "share_annotation_data": False,
    "share_file_paths": False,
    "redact_outbound": True,
    # Static assets can hot-reload. Python changes need an explicit, confirmed
    # restart, so a bad edit can never silently take over a running session.
    "allow_python_variants": True,
    "python_variants_require_restart": True,
    "max_files_per_change": 12,
    "max_bytes_per_file": 400_000,
}

# ─── Keyboard map (surfaced in the in-app shortcut sheet) ────────────────────
SHORTCUTS = {
    "v": "Select / move", "b": "Box", "r": "Rotated box", "p": "Polygon",
    "l": "Polyline", "c": "Circle", "e": "Ellipse", "k": "Point",
    "d": "Brush", "x": "Erase", "space": "Pan (hold)",
    "alt+drag": "Brush: rub out part of the stroke",
    "g": "Snap selection to edges",
    "w": "Auto-annotate by class name",
    "ctrl+z": "Undo", "ctrl+shift+z": "Redo", "ctrl+s": "Save",
    "ctrl+d": "Duplicate", "delete": "Delete selection",
    "a": "Previous item", "s": "Next item", "f": "Fit to screen",
    "1-9": "Pick class", "tab": "Cycle selection", "h": "Hide annotations",
    "?": "Shortcuts",
}
