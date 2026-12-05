"""
Box → outline with SAM 2.

The polygon mode of auto-annotation used to refine each detected box with
GrabCut, which models colour and so struggles exactly where annotation is hard:
objects the colour of their background, thin parts, shadows. SAM 2 was trained
to answer precisely "what object does this box contain", and encodes the image
once, so outlining a hundred boxes in a frame costs barely more than one.

Optional: needs ultralytics and `sam2.1_s.pt` (or another SAM checkpoint) in a
models folder. Without it polygon mode falls back to the refiner, as before.
"""

from __future__ import annotations

import threading

import config

try:
    import numpy as np
    import cv2
except ImportError:                                   # pragma: no cover
    np = cv2 = None

_LOCK = threading.Lock()
_MODEL = {}


def model_name() -> str | None:
    from core import models
    for name in config.SEGMENT["sam_models"]:
        if models.path_of(name):
            return name
    return None


def available() -> bool:
    if np is None or cv2 is None or not model_name():
        return False
    try:
        import ultralytics  # noqa: F401
        return True
    except Exception:                                  # noqa: BLE001
        return False


def _model():
    from core import models
    from ultralytics import SAM
    name = model_name()
    with _LOCK:
        if name not in _MODEL:
            _MODEL.clear()
            _MODEL[name] = SAM(str(models.path_of(name)))
        return _MODEL[name]


def masks_for_boxes(image, boxes: list) -> list:
    """One boolean mask per box (None where SAM produced nothing usable)."""
    if not boxes:
        return []
    out = []
    model = _model()
    batch = int(config.SEGMENT["batch"])
    for i in range(0, len(boxes), batch):
        chunk = [[float(v) for v in b] for b in boxes[i:i + batch]]
        with _LOCK:
            result = model(image, bboxes=chunk, verbose=False)[0]
        data = result.masks.data.cpu().numpy() if result.masks is not None else []
        for k in range(len(chunk)):
            out.append(data[k].astype(bool) if k < len(data) else None)
    return out


def outline(mask, box, settings=None):
    """Largest region of the mask inside the box, as {outer, holes}."""
    from core import refine
    if mask is None or not mask.any():
        return None
    local = dict(config.REFINE)
    local.update(settings or {})
    h, w = mask.shape[:2]
    x1, y1, x2, y2 = [int(round(v)) for v in box]
    pad = 4
    clip = np.zeros_like(mask)
    clip[max(0, y1 - pad):min(h, y2 + pad), max(0, x1 - pad):min(w, x2 + pad)] = True
    mask = mask & clip
    if local.get("close_px"):
        k = np.ones((2 * local["close_px"] + 1,) * 2, np.uint8)
        mask = cv2.morphologyEx(mask.astype(np.uint8), cv2.MORPH_CLOSE, k).astype(bool)
    regions = refine._contours_cv(mask, local)
    return regions[0] if regions else None
