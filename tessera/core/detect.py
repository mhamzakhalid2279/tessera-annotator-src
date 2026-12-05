"""
Detection layer.

The refiner is good at deciding where an edge is, and bad at knowing how far
the object extends. Those are different questions. A car photographed on
tarmac casts a shadow that is darker than the tarmac and about as dark as the
car's underside, so no amount of colour modelling separates them — and if the
brush stroke spilled into that shadow, the trimap hands the shadow to the
refiner as certain foreground and the result is a car with a puddle attached.

A detector answers the other question. Given a tight box, everything outside it
becomes background by construction, no matter what colour it is. Measured on a
scene built to reproduce exactly that failure, IoU went 0.73 -> 0.87 with a box
alone, and 0.73 -> 0.99 once the trimap also stopped asserting the deep stroke
as certain foreground. The two fixes are complementary: the box removes what is
beyond the object, the softer trimap lets the refiner correct what is inside.

Boxes have to be tight to help. The same measurement with 14 px of padding fell
back to 0.79, because the shadow re-entered the box. So padding is deliberately
small, and a box that does not contain most of the stroke is rejected rather
than trusted.

Two backends, neither bundled:

  ultralytics   pip install ultralytics. Fetches a small YOLO checkpoint on
                first use. Easiest if you already have it.
  onnx          Any YOLO-family ONNX in models/. Both common output layouts
                are handled: [1, 4+classes, anchors] and [1, anchors, 5+classes].

With neither installed everything still works; Tessera just skips this layer.
"""

from __future__ import annotations

from pathlib import Path

import config

try:
    import numpy as np
except ImportError:                                   # pragma: no cover
    np = None

try:
    import cv2
except ImportError:
    cv2 = None


COCO_NAMES = [
    "person", "bicycle", "car", "motorcycle", "airplane", "bus", "train", "truck",
    "boat", "traffic light", "fire hydrant", "stop sign", "parking meter", "bench",
    "bird", "cat", "dog", "horse", "sheep", "cow", "elephant", "bear", "zebra",
    "giraffe", "backpack", "umbrella", "handbag", "tie", "suitcase", "frisbee",
    "skis", "snowboard", "sports ball", "kite", "baseball bat", "baseball glove",
    "skateboard", "surfboard", "tennis racket", "bottle", "wine glass", "cup",
    "fork", "knife", "spoon", "bowl", "banana", "apple", "sandwich", "orange",
    "broccoli", "carrot", "hot dog", "pizza", "donut", "cake", "chair", "couch",
    "potted plant", "bed", "dining table", "toilet", "tv", "laptop", "mouse",
    "remote", "keyboard", "cell phone", "microwave", "oven", "toaster", "sink",
    "refrigerator", "book", "clock", "vase", "scissors", "teddy bear",
    "hair drier", "toothbrush",
]

_SESSION_CACHE: dict = {}
_ULTRA_CACHE: dict = {}


# ────────────────────────────────────────────────────────────── capability ──


def _onnx_model_path() -> Path | None:
    folder = config.ROOT / config.DETECT["model_dir"]
    if not folder.exists():
        return None
    try:
        import onnxruntime  # noqa: F401
    except ImportError:
        return None
    for name in config.DETECT["onnx_names"]:
        candidate = folder / name
        if candidate.exists():
            return candidate
    for candidate in sorted(folder.glob("*.onnx")):
        if "sam" not in candidate.name.lower():
            return candidate
    return None


def _world_model_available() -> bool:
    """
    Open-vocabulary detection: give it a word, get boxes for that word.

    YOLO-World and YOLOE both accept `set_classes(["car", "wheelie bin"])`, so
    a vocabulary is a runtime argument rather than something baked into the
    weights. That is what makes "type a class name" work for anything, not
    just the eighty COCO nouns.
    """
    if not _has_ultralytics():
        return False
    if config.FROZEN:
        from core import models
        names = list(config.DETECT.get("world_models") or []) + [config.DETECT["world_model"]]
        if not models.path_of("clip/ViT-B-32.pt") or not any(models.path_of(n) for n in names):
            return False
    try:
        from ultralytics import YOLO   # noqa: F401
        return True
    except Exception:                                  # noqa: BLE001
        return False


def _has_ultralytics() -> bool:
    try:
        import ultralytics  # noqa: F401
        return True
    except Exception:                                  # noqa: BLE001
        return False


def _frozen_has(name: str) -> bool:
    from core import models
    return bool(models.path_of(name))


def available_backends() -> list[str]:
    if np is None or cv2 is None:
        return []
    out = []
    if _has_ultralytics() and (not config.FROZEN or _world_model_available() or _frozen_has(config.DETECT["ultralytics_model"])):
        out.append("ultralytics")
    if _onnx_model_path():
        out.append("onnx")
    return out


def vocabulary_mode() -> str:
    """
    What kind of vocabulary this install can handle.

      open    any word, via a YOLO-World / YOLOE checkpoint
      closed  the eighty COCO nouns only, via whatever detector is present
      none    no detector at all
    """
    if _world_model_available():
        return "open"
    try:
        from core import owl
        if owl.available():
            return "open"
    except Exception:                                  # noqa: BLE001
        pass
    if available_backends():
        return "closed"
    return "none"


def describe() -> dict:
    return {
        "available": available_backends(),
        "onnx_model": str(_onnx_model_path() or ""),
        "classes": len(COCO_NAMES),
        "vocabulary": vocabulary_mode(),
        "closed_vocabulary": COCO_NAMES,
    }


def unsupported_words(words: list[str]) -> list[str]:
    """Words this install cannot detect, so the dialog can say so up front."""
    if vocabulary_mode() == "open":
        return []
    known = {n.lower() for n in COCO_NAMES}
    return [w for w in words if w.strip().lower() not in known]


# ───────────────────────────────────────────────────────────────── helpers ──


def _letterbox(image, size: int):
    """Resize keeping aspect, pad to square. Returns the tensor and the undo."""
    h, w = image.shape[:2]
    scale = min(size / h, size / w)
    nh, nw = max(1, int(round(h * scale))), max(1, int(round(w * scale)))
    resized = cv2.resize(image, (nw, nh), interpolation=cv2.INTER_LINEAR)
    canvas = np.full((size, size, 3), 114, np.uint8)
    top, left = (size - nh) // 2, (size - nw) // 2
    canvas[top:top + nh, left:left + nw] = resized
    return canvas, scale, left, top


def _nms(boxes, scores, threshold: float):
    order = np.argsort(scores)[::-1]
    keep = []
    while order.size:
        i = order[0]
        keep.append(int(i))
        if order.size == 1:
            break
        rest = order[1:]
        xx1 = np.maximum(boxes[i, 0], boxes[rest, 0])
        yy1 = np.maximum(boxes[i, 1], boxes[rest, 1])
        xx2 = np.minimum(boxes[i, 2], boxes[rest, 2])
        yy2 = np.minimum(boxes[i, 3], boxes[rest, 3])
        inter = np.clip(xx2 - xx1, 0, None) * np.clip(yy2 - yy1, 0, None)
        area_i = (boxes[i, 2] - boxes[i, 0]) * (boxes[i, 3] - boxes[i, 1])
        area_r = (boxes[rest, 2] - boxes[rest, 0]) * (boxes[rest, 3] - boxes[rest, 1])
        overlap = inter / np.maximum(area_i + area_r - inter, 1e-6)
        order = rest[overlap < threshold]
    return keep


def _decode_yolo(raw, conf: float, iou_threshold: float):
    """
    Handle both YOLO output layouts without being told which one this is.

      v8 / v11 : [1, 4 + classes, anchors]   — no objectness column
      v5 / v7  : [1, anchors, 5 + classes]   — objectness in column 4

    Telling them apart by shape alone is unreliable when the class count is
    close to the anchor count, so the deciding factor is which axis is longer:
    there are always far more anchors than channels.
    """
    array = np.asarray(raw)
    if array.ndim == 3:
        array = array[0]
    if array.ndim != 2:
        return np.zeros((0, 4)), np.zeros(0), np.zeros(0, int)

    if array.shape[0] < array.shape[1]:      # channels-first: transpose to rows
        array = array.T

    columns = array.shape[1]
    if columns < 5:
        return np.zeros((0, 4)), np.zeros(0), np.zeros(0, int)

    boxes = array[:, :4]
    rest = array[:, 4:]

    # v5 carries objectness; v8 does not. If the extra column behaves like a
    # probability across every row while the rest look like class scores,
    # treat it as objectness.
    if rest.shape[1] == len(COCO_NAMES) + 1 or (
            rest.shape[1] > 1 and float(rest[:, 0].max()) <= 1.0 and
            rest.shape[1] - 1 in (len(COCO_NAMES), 1)):
        objectness = rest[:, 0]
        class_scores = rest[:, 1:]
        scores = objectness * class_scores.max(axis=1)
    else:
        class_scores = rest
        scores = class_scores.max(axis=1)

    class_ids = class_scores.argmax(axis=1)
    keep = scores >= conf
    boxes, scores, class_ids = boxes[keep], scores[keep], class_ids[keep]
    if not len(boxes):
        return np.zeros((0, 4)), np.zeros(0), np.zeros(0, int)

    cx, cy, bw, bh = boxes[:, 0], boxes[:, 1], boxes[:, 2], boxes[:, 3]
    xyxy = np.stack([cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2], axis=1)
    kept = _nms(xyxy, scores, iou_threshold)
    return xyxy[kept], scores[kept], class_ids[kept]


def _run_onnx(image, settings):
    import onnxruntime as ort

    path = _onnx_model_path()
    key = str(path)
    if key not in _SESSION_CACHE:
        opts = ort.SessionOptions()
        opts.log_severity_level = 3
        _SESSION_CACHE[key] = ort.InferenceSession(
            key, opts, providers=["CPUExecutionProvider"])
    session = _SESSION_CACHE[key]

    spec = session.get_inputs()[0]
    size = int(settings["input_size"])
    for dim in spec.shape[2:]:
        if isinstance(dim, int) and dim > 0:
            size = dim
            break

    padded, scale, left, top = _letterbox(image, size)
    tensor = padded[..., ::-1].astype(np.float32).transpose(2, 0, 1)[None] / 255.0
    raw = session.run(None, {spec.name: tensor})[0]

    boxes, scores, class_ids = _decode_yolo(
        raw, float(settings["confidence"]), float(settings["nms_iou"]))
    if not len(boxes):
        return []
    boxes[:, [0, 2]] = (boxes[:, [0, 2]] - left) / scale
    boxes[:, [1, 3]] = (boxes[:, [1, 3]] - top) / scale
    return [{"box": b.tolist(), "score": float(s),
             "label": COCO_NAMES[c] if c < len(COCO_NAMES) else f"class_{c}"}
            for b, s, c in zip(boxes, scores, class_ids)]


def _weights(name: str) -> str:
    """Absolute path for a checkpoint if Tessera has it, else the bare name
    (ultralytics then resolves it relative to the working folder as before)."""
    from core import models
    found = models.path_of(name)
    if found:
        return str(found)
    if config.FROZEN:
        # the packaged app never downloads behind the user's back; Settings →
        # Models is the one place weights come from
        raise FileNotFoundError("A required model is not installed. Open Settings → Models.")
    return name


def _point_clip_at_models() -> None:
    """YOLO-World encodes words with CLIP, which ultralytics looks for under its
    own weights folder. Point it at wherever Tessera keeps clip/ViT-B-32.pt, at
    runtime only, so nothing is written to ultralytics' global settings."""
    from core import models
    found = models.path_of("clip/ViT-B-32.pt")
    if not found:
        return
    try:
        import ultralytics.nn.text_model as tm
        tm.WEIGHTS_DIR = found.parent.parent
    except Exception:                                  # noqa: BLE001
        pass


def world_model_name(settings=None) -> str:
    """The largest open-vocabulary checkpoint actually present."""
    from core import models
    settings = settings or config.DETECT
    if settings.get("world_model_force"):
        return settings["world_model_force"]
    for name in settings.get("world_models") or []:
        if models.path_of(name):
            return name
    return settings["world_model"]


def _ultra_model(name: str, vocabulary=None):
    from ultralytics import YOLO
    key = (name, tuple(vocabulary) if vocabulary else None)
    if key not in _ULTRA_CACHE:
        if vocabulary:
            _point_clip_at_models()
        model = YOLO(_weights(name))
        if vocabulary:
            if not hasattr(model, "set_classes"):
                raise RuntimeError(
                    f"{name} is not an open-vocabulary checkpoint. Set "
                    "DETECT['world_model'] to an open-vocabulary checkpoint.")
            model.set_classes(list(vocabulary))
        # one vocabulary at a time per checkpoint keeps memory bounded
        for k in [k for k in _ULTRA_CACHE if k[0] == name and k != key]:
            _ULTRA_CACHE.pop(k)
        _ULTRA_CACHE[key] = model
    return _ULTRA_CACHE[key]


def _ultra_predict(model, image, conf, iou, imgsz=640):
    results = model.predict(image, conf=conf, iou=iou, imgsz=imgsz, verbose=False,
                            max_det=300)
    out = []
    for result in results:
        names = getattr(result, "names", {}) or {}
        for box in result.boxes:
            xyxy = box.xyxy[0].tolist()
            cls = int(box.cls[0])
            out.append({"box": xyxy, "score": float(box.conf[0]),
                        "label": names.get(cls, f"class_{cls}")})
    return out


def _run_ultralytics(image, settings, vocabulary=None):
    name = world_model_name(settings) if vocabulary else settings["ultralytics_model"]
    model = _ultra_model(name, vocabulary)
    return _ultra_predict(model, image, float(settings["confidence"]),
                          float(settings["nms_iou"]))


# ─────────────────────────────────────────────────────────────────── tiling ──
# Detectors look at a fixed-size input. A 4000 px drone frame squeezed into
# 640 px turns a car into a dozen pixels, below what any of them can see. So big
# frames are also read as overlapping tiles at (or above) native resolution and
# the results merged. Measured on drone imagery: mAP50 0.15 -> 0.29.


def tile_grid(height: int, width: int, tile: int, overlap: float):
    step = max(1, int(tile * (1 - overlap)))
    ys = sorted(set(list(range(0, max(1, height - tile), step)) + [max(0, height - tile)]))
    xs = sorted(set(list(range(0, max(1, width - tile), step)) + [max(0, width - tile)]))
    return [(x, y) for y in ys for x in xs]


def merge_detections(dets: list[dict], iou_thr: float = 0.5,
                     contain_thr: float = 0.85, contain_ratio: float = 4.0) -> list[dict]:
    """Per label: drop a box that overlaps a stronger one, or that sits almost
    entirely inside a stronger one of similar size (a fragment cut off at a
    tile edge). A container more than `contain_ratio` times larger is not the
    same object; it is a box around a whole group, and must not wipe out the
    objects inside it (seen on a pile of pills: 84 found -> 4 kept)."""
    out = []
    labels = {d["label"] for d in dets}
    for label in labels:
        ranked = sorted((d for d in dets if d["label"] == label), key=lambda d: -d["score"])
        kept = []
        for d in ranked:
            a = d["box"]
            area_a = max(1e-6, (a[2] - a[0]) * (a[3] - a[1]))
            ok = True
            for k in kept:
                b = k["box"]
                ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
                iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
                inter = ix * iy
                area_b = (b[2] - b[0]) * (b[3] - b[1])
                if inter / max(area_a + area_b - inter, 1e-6) > iou_thr or \
                        (inter / area_a > contain_thr and area_b <= contain_ratio * area_a):
                    ok = False
                    break
            if ok:
                kept.append(d)
        out += kept
    return out


def _tiled(run, image, tile: int, overlap: float, min_side_ratio: float = 1.3):
    """run(image) -> dets. Whole frame first, then tiles when the frame is big."""
    height, width = image.shape[:2]
    dets = list(run(image))
    if max(height, width) > tile * min_side_ratio:
        for x, y in tile_grid(height, width, tile, overlap):
            for d in run(image[y:y + tile, x:x + tile]):
                b = d["box"]
                dets.append({**d, "box": [b[0] + x, b[1] + y, b[2] + x, b[3] + y]})
        dets = merge_detections(dets)
    return dets


def _run_world(image, settings, words):
    model = _ultra_model(world_model_name(settings), words)
    conf, iou = float(settings["confidence"]), float(settings["nms_iou"])
    run = (lambda im: _ultra_predict(model, im, conf, iou, int(settings["input_size"])))
    if settings.get("tiling", "auto") == "off":
        return run(image)
    return _tiled(run, image, int(settings.get("tile_px", 640)),
                  float(settings.get("tile_overlap", 0.2)))


def _run_owl(image, settings, words, examples=None, cache_key=None):
    from core import owl
    eng = owl.engine()
    queries, labels, kinds = [], [], []
    if words:
        tq = eng.text_queries(words)
        for i, w in enumerate(words):
            queries.append(tq[i])
            labels.append(w)
            kinds.append("text")
    for label, emb in (examples or []):
        queries.append(emb)
        labels.append(label)
        kinds.append("example")
    if not queries:
        return []
    import torch
    q = torch.stack(queries)
    conf = float(settings.get("owl_confidence", settings["confidence"]))

    def run(im, key=None):
        e = eng.embed(im, key)
        return eng.detect(e, q, labels, conf=conf, nms_iou=0.3, kinds=kinds,
                          example_weight=float(settings.get("example_weight", 0.5)),
                          example_offset=float(settings.get("example_offset", 0.0)))

    height, width = image.shape[:2]
    dets = run(image, cache_key)
    big = int(settings.get("owl_tile_px", 1280))
    if settings.get("small_objects"):
        big = int(settings.get("small_tile_px", 768))
    if settings.get("tiling", "auto") != "off" and max(height, width) > big * 1.3:
        for x, y in tile_grid(height, width, big, 0.2):
            for d in run(image[y:y + big, x:x + big]):
                b = d["box"]
                dets.append({**d, "box": [b[0] + x, b[1] + y, b[2] + x, b[3] + y]})
        dets = merge_detections(dets, iou_thr=0.4)
    if settings.get("drop_group_boxes", True):
        dets = drop_group_boxes(dets)
    return dets


def drop_group_boxes(dets: list[dict], inside: float = 0.8, min_members: int = 2) -> list[dict]:
    """OWLv2 sometimes scores a box around a whole row of cars, a pier of boats
    or a patch of a herd as one more "car"/"boat"/"cow". Such a box mostly
    contains two or more better-scoring detections of the same label, which a
    single real object never does, so it goes."""
    def area(b):
        return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    keep = []
    for d in dets:
        b, members = d["box"], 0
        for o in dets:
            if o is d or o["label"] != d["label"] or o["score"] <= d["score"]:
                continue
            ob = o["box"]
            ix = max(0.0, min(b[2], ob[2]) - max(b[0], ob[0]))
            iy = max(0.0, min(b[3], ob[3]) - max(b[1], ob[1]))
            if area(ob) > 0 and ix * iy / area(ob) >= inside:
                members += 1
                if members >= min_members:
                    break
        if members < min_members:
            keep.append(d)
    return keep


def engines() -> dict:
    """What this install can run, for the dialog."""
    from core import owl
    return {"fast": _world_model_available(), "accurate": owl.available(),
            "world_model": world_model_name() if _world_model_available() else ""}


def pick_engine(settings: dict, has_examples: bool = False) -> str:
    """fast | accurate | both — what to actually run for this request."""
    from core import owl
    want = settings.get("engine", "auto")
    fast, accurate = _world_model_available(), owl.available()
    if has_examples and accurate and want == "auto":
        # boxes you drew can only be used as queries by the accurate engine
        return "accurate"
    if want == "both":
        return "both" if (fast and accurate) else ("accurate" if accurate else "fast")
    if want == "accurate":
        return "accurate" if accurate else "fast"
    if want == "fast":
        return "fast" if fast else ("accurate" if accurate else "fast")
    # auto: the accurate engine when it is installed, it is the better default
    return "accurate" if accurate else "fast"


def _fuse(a: list[dict], b: list[dict], weight_a: float) -> list[dict]:
    """Two detectors' views of the same frame. A box both agree on keeps a
    weighted score; one only one of them saw is discounted by the other's
    weight, so agreement ranks first."""
    out, used = [], set()
    for d in a:
        best, bj = 0.0, -1
        for j, e in enumerate(b):
            if j in used or e["label"] != d["label"]:
                continue
            ix = max(0.0, min(d["box"][2], e["box"][2]) - max(d["box"][0], e["box"][0]))
            iy = max(0.0, min(d["box"][3], e["box"][3]) - max(d["box"][1], e["box"][1]))
            inter = ix * iy
            u = ((d["box"][2] - d["box"][0]) * (d["box"][3] - d["box"][1]) +
                 (e["box"][2] - e["box"][0]) * (e["box"][3] - e["box"][1]) - inter)
            v = inter / u if u > 0 else 0.0
            if v > best:
                best, bj = v, j
        if best >= 0.55:
            used.add(bj)
            out.append({**d, "score": weight_a * d["score"] + (1 - weight_a) * b[bj]["score"]})
        else:
            out.append({**d, "score": weight_a * d["score"]})
    out += [{**e, "score": (1 - weight_a) * e["score"]} for j, e in enumerate(b) if j not in used]
    return out


def detect_all(image, vocabulary: list[str] | None = None,
               overrides: dict | None = None, examples: list | None = None,
               cache_key=None) -> list[dict]:
    """
    Every object in the frame, optionally restricted to a vocabulary.

    With an open-vocabulary checkpoint the words are handed to the model. With
    an ordinary detector they become a filter over its own class list, so
    "car" still works and "wheelie bin" honestly finds nothing rather than
    silently returning cars.

    `examples` is a list of (label, query embedding) from boxes the user drew;
    they are queries for the accurate engine alongside (or instead of) words.
    """
    if np is None or cv2 is None:
        return []
    settings = dict(config.DETECT)
    settings.update(overrides or {})

    words = [w.strip() for w in (vocabulary or []) if w and w.strip()]
    engine = pick_engine(settings, bool(examples)) if (words or examples) else "fast"
    if engine in ("accurate", "both") and settings.get("backend", "auto") in ("auto", "ultralytics"):
        height, width = image.shape[:2]
        try:
            dets = _run_owl(image, settings, words, examples, cache_key)
            used = "owlv2"
            if engine == "both" and words:
                world = _run_world(image, settings, words)
                dets = _fuse(dets, world, float(settings.get("fuse_weight", 0.6)))
                used = "owlv2+world"
        except Exception:                              # noqa: BLE001
            import traceback
            traceback.print_exc()
            dets, used = None, None
        if dets is not None:
            out = []
            for d in dets:
                x1, y1, x2, y2 = d["box"]
                box = (max(0, int(round(x1))), max(0, int(round(y1))),
                       min(width, int(round(x2))), min(height, int(round(y2))))
                if box[2] - box[0] < 3 or box[3] - box[1] < 3:
                    continue
                out.append({"box": box, "label": d["label"], "score": float(d["score"]),
                            "backend": used, "open_vocabulary": True})
            out.sort(key=lambda d: -d["score"])
            return out[:int(settings["max_per_image"])]

    open_vocab = bool(words) and _world_model_available() and \
        (settings.get("backend", "auto") in ("auto", "ultralytics"))

    order = available_backends()
    wanted = settings.get("backend", "auto")
    if wanted and wanted != "auto" and wanted in order:
        order = [wanted] + [b for b in order if b != wanted]
    if open_vocab:
        order = ["ultralytics"] + [b for b in order if b != "ultralytics"]
    if not order:
        return []

    detections, used = [], None
    for candidate in order:
        try:
            if candidate == "ultralytics":
                detections = (_run_world(image, settings, words) if open_vocab
                              else _run_ultralytics(image, settings, None))
            else:
                detections = _run_onnx(image, settings)
            used = candidate
            break
        except Exception:                              # noqa: BLE001
            import traceback
            traceback.print_exc()                      # visible in tessera.log
            continue
    if used is None:
        return []

    if words and not open_vocab:
        allow = {w.lower() for w in words}
        detections = [d for d in detections if d["label"].lower() in allow]

    height, width = image.shape[:2]
    out = []
    for d in detections:
        x1, y1, x2, y2 = d["box"]
        box = (max(0, int(round(x1))), max(0, int(round(y1))),
               min(width, int(round(x2))), min(height, int(round(y2))))
        if box[2] - box[0] < 3 or box[3] - box[1] < 3:
            continue
        out.append({"box": box, "label": d["label"], "score": float(d["score"]),
                    "backend": used, "open_vocabulary": open_vocab})
    out.sort(key=lambda d: -d["score"])
    return out[:int(settings["max_per_image"])]


# ─────────────────────────────────────────────────────────────── entrypoint ──


def detect_box(image, mask, overrides: dict | None = None) -> dict | None:
    """
    Find the object the stroke is pointing at and return a tight box for it.

    Returns {"box": (x1, y1, x2, y2), "label": str, "score": float,
             "backend": str} in the coordinates of `image`, or None if nothing
    trustworthy was found. Callers treat None as "carry on without a box".
    """
    if np is None or cv2 is None:
        return None
    settings = dict(config.DETECT)
    settings.update(overrides or {})
    if not settings["enabled"]:
        return None

    order = available_backends()
    wanted = settings.get("backend", "auto")
    if wanted and wanted != "auto" and wanted in order:
        order = [wanted] + [b for b in order if b != wanted]
    if not order:
        return None

    ys, xs = np.nonzero(mask)
    if not len(ys):
        return None
    stroke = (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)

    # Run on a crop around the stroke, so a busy scene does not hand back the
    # most confident object rather than the one being pointed at.
    height, width = image.shape[:2]
    margin = int(max(stroke[2] - stroke[0], stroke[3] - stroke[1]) *
                 settings["crop_margin"])
    cx1 = max(0, stroke[0] - margin)
    cy1 = max(0, stroke[1] - margin)
    cx2 = min(width, stroke[2] + margin)
    cy2 = min(height, stroke[3] + margin)
    crop = image[cy1:cy2, cx1:cx2]
    if crop.size == 0:
        return None

    detections, backend = [], None
    for candidate in order:
        try:
            found = (_run_ultralytics(crop, settings) if candidate == "ultralytics"
                     else _run_onnx(crop, settings))
            backend = candidate
            detections = found
            break
        except Exception:                              # noqa: BLE001
            continue
    if not detections:
        return None

    allow = {c.strip().lower() for c in settings.get("classes") or [] if c.strip()}
    core = mask
    eroded = cv2.erode(mask.astype(np.uint8), np.ones((9, 9), np.uint8))
    if eroded.any():
        core = eroded.astype(bool)
    core_total = float(core.sum()) or 1.0

    best, best_score = None, 0.0
    for detection in detections:
        if allow and detection["label"].lower() not in allow:
            continue
        x1, y1, x2, y2 = detection["box"]
        box = (int(round(x1)) + cx1, int(round(y1)) + cy1,
               int(round(x2)) + cx1, int(round(y2)) + cy1)
        box = (max(0, box[0]), max(0, box[1]), min(width, box[2]), min(height, box[3]))
        if box[2] - box[0] < 4 or box[3] - box[1] < 4:
            continue

        inside = np.zeros(mask.shape, bool)
        inside[box[1]:box[3], box[0]:box[2]] = True
        containment = float((core & inside).sum()) / core_total
        # a box that does not hold most of what you painted is about something
        # else in the frame, so it is worse than no box at all
        if containment < settings["min_containment"]:
            continue
        rank = containment * (0.5 + 0.5 * detection["score"])
        if rank > best_score:
            best_score, best = rank, {**detection, "box": box,
                                      "containment": containment}

    if not best:
        return None

    pad = int(settings["box_pad"])
    x1, y1, x2, y2 = best["box"]
    return {
        "box": (max(0, x1 - pad), max(0, y1 - pad),
                min(width, x2 + pad), min(height, y2 + pad)),
        "label": best["label"],
        "score": round(best["score"], 3),
        "containment": round(best["containment"], 3),
        "backend": backend,
    }
