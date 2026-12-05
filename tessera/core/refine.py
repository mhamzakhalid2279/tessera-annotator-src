"""
Boundary refinement.

A brush stroke says *roughly here*. This module turns that into *exactly there*,
by treating the stroke as a trimap — the eroded core is certainly the object,
a band around the edge is uncertain, everything beyond is certainly background —
and then letting the image itself decide where the boundary falls inside that
band.

Three backends, tried in order of quality and picked by whatever is installed:

  sam        A SAM-family ONNX model (MobileSAM, EfficientSAM, SAM 2 tiny)
             prompted with a box and points derived from the stroke. Best on
             objects with soft or cluttered edges. Optional: needs onnxruntime
             and a model file in models/.

  grabcut    OpenCV's GrabCut seeded from the trimap. Iterated graph cut over a
             colour mixture model, so it follows a real edge rather than the
             strongest local gradient. Very good, no download, needs opencv.

  colorband  Pure NumPy. Builds foreground and background colour histograms
             from the certain regions, classifies the uncertain band by
             likelihood ratio, then smooths with a majority filter. Weaker on
             textured objects but has no dependency beyond NumPy.

Why not gradient alone: a single object contains dozens of strong internal
edges — panel lines, shadows, printing. Edge strength says *an* edge is here,
not *the* edge of this object. Every backend above is anchored by the region
statistics of the stroke, and uses edges only to decide between candidates
inside the uncertain band.

Holes survive throughout. A ring-shaped stroke produces an outer ring plus the
inner ring as a hole, and the hole is preserved by the refiner rather than
being filled in.
"""

from __future__ import annotations

import math
from pathlib import Path

import config
from core import detect

try:
    import numpy as np
except ImportError:                                  # pragma: no cover
    np = None

try:
    import cv2
except ImportError:
    cv2 = None


class RefineError(RuntimeError):
    pass


# ────────────────────────────────────────────────────────────── capability ──


def available_backends() -> list[str]:
    out = []
    if _sam_model_path():
        out.append("sam")
    if cv2 is not None:
        out.append("grabcut")
    if np is not None:
        out.append("colorband")
    return out


def describe() -> dict:
    return {
        "available": available_backends(),
        "numpy": np is not None,
        "opencv": cv2 is not None,
        "sam_model": str(_sam_model_path() or ""),
        "default": pick_backend("auto"),
    }


def pick_backend(requested: str) -> str:
    order = available_backends()
    if not order:
        return ""
    if requested and requested != "auto":
        return requested if requested in order else order[0]
    return order[0]


# ──────────────────────────────────────────────────────────── mask helpers ──


def decode_rle(runs: list[int], width: int, height: int):
    """Row-major run lengths, starting with a run of zeros."""
    if np is None:
        raise RefineError("Refinement needs NumPy. Install it with: pip install numpy")
    total = width * height
    flat = np.zeros(total, dtype=np.uint8)
    at, value = 0, 0
    for run in runs:
        run = int(run)
        if run < 0:
            raise RefineError("Corrupt mask payload.")
        end = min(at + run, total)
        if value and end > at:
            flat[at:end] = 1
        at = end
        value ^= 1
        if at >= total:
            break
    return flat.reshape(height, width).astype(bool)


def fill_gaps(mask):
    """
    Close gaps the stroke enclosed but never painted.

    A ring-shaped stroke is ambiguous: you might have swept along the object's
    outline, or the object might genuinely be hollow. Guessing is a coin flip,
    so Tessera does not guess. Anything enclosed is treated as interior, and a
    hollow is only ever created by explicitly rubbing it out with Alt-drag.
    """
    if not mask.any():
        return mask
    padded = np.pad(mask, 1, constant_values=False)
    outside = np.zeros_like(padded)
    stack = [(0, 0)]
    h, w = padded.shape
    outside[0, 0] = True
    while stack:
        y, x = stack.pop()
        for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
            if 0 <= ny < h and 0 <= nx < w and not padded[ny, nx] and not outside[ny, nx]:
                outside[ny, nx] = True
                stack.append((ny, nx))
    return ~outside[1:-1, 1:-1]


def _fill_gaps_cv(mask):
    """Same as fill_gaps, using OpenCV's flood fill where it is available."""
    if cv2 is None:
        return fill_gaps(mask)
    solid = mask.astype(np.uint8)
    h, w = solid.shape
    flood = solid.copy()
    scratch = np.zeros((h + 2, w + 2), np.uint8)
    cv2.floodFill(flood, scratch, (0, 0), 1)
    return (solid | (1 - flood)).astype(bool)


def _resize_mask(mask, height: int, width: int):
    if mask.shape == (height, width):
        return mask
    if cv2 is not None:
        return cv2.resize(mask.astype(np.uint8), (width, height),
                          interpolation=cv2.INTER_NEAREST).astype(bool)
    ys = (np.arange(height) * mask.shape[0] / height).astype(int).clip(0, mask.shape[0] - 1)
    xs = (np.arange(width) * mask.shape[1] / width).astype(int).clip(0, mask.shape[1] - 1)
    return mask[ys][:, xs]


def _disk(radius: int):
    if radius < 1:
        return None
    if cv2 is not None:
        return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (radius * 2 + 1,) * 2)
    y, x = np.ogrid[-radius:radius + 1, -radius:radius + 1]
    return ((x * x + y * y) <= radius * radius).astype(np.uint8)


def _dilate(mask, radius: int):
    k = _disk(radius)
    if k is None:
        return mask
    if cv2 is not None:
        return cv2.dilate(mask.astype(np.uint8), k).astype(bool)
    return _np_morph(mask, k, erode=False)


def _erode(mask, radius: int):
    k = _disk(radius)
    if k is None:
        return mask
    if cv2 is not None:
        return cv2.erode(mask.astype(np.uint8), k).astype(bool)
    return _np_morph(mask, k, erode=True)


def _np_morph(mask, kernel, erode: bool):
    """Shift-and-accumulate morphology, for installs without OpenCV."""
    radius = kernel.shape[0] // 2
    padded = np.pad(mask, radius, mode="edge")
    out = np.ones_like(mask) if erode else np.zeros_like(mask)
    h, w = mask.shape
    for dy in range(kernel.shape[0]):
        for dx in range(kernel.shape[1]):
            if not kernel[dy, dx]:
                continue
            window = padded[dy:dy + h, dx:dx + w]
            out = (out & window) if erode else (out | window)
    return out


def _majority(mask, radius: int = 1, rounds: int = 2):
    """Cheap smoothing: a pixel takes the majority vote of its neighbourhood."""
    size = radius * 2 + 1
    need = (size * size) // 2
    for _ in range(rounds):
        padded = np.pad(mask.astype(np.int16), radius, mode="edge")
        total = np.zeros(mask.shape, dtype=np.int16)
        h, w = mask.shape
        for dy in range(size):
            for dx in range(size):
                total += padded[dy:dy + h, dx:dx + w]
        mask = total > need
    return mask


# ─────────────────────────────────────────────────────────────── contours ──


def _contours_cv(mask, settings) -> list[dict]:
    """Outer rings plus their holes, via the contour hierarchy."""
    found, hierarchy = cv2.findContours(mask.astype(np.uint8),
                                        cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)[-2:]
    if hierarchy is None:
        return []
    hierarchy = hierarchy[0]
    min_area = settings["min_area"]
    min_hole = settings["min_hole_area"]
    smooth = settings["smooth"]

    regions = []
    for i, contour in enumerate(found):
        if hierarchy[i][3] != -1:            # a hole; picked up by its parent
            continue
        if cv2.contourArea(contour) < min_area:
            continue
        rounds = int(settings.get("smooth_rounds_contour", 0))
        outer = _approx(contour, smooth, settings["max_vertices"], rounds)
        if len(outer) < 3:
            continue
        holes = []
        child = hierarchy[i][2]
        while child != -1:
            if cv2.contourArea(found[child]) >= min_hole:
                ring = _approx(found[child], smooth, settings["max_vertices"], rounds)
                if len(ring) >= 3:
                    holes.append(ring)
            child = hierarchy[child][0]
        regions.append({"outer": outer, "holes": holes,
                        "area": float(cv2.contourArea(contour))})
    regions.sort(key=lambda r: -r["area"])
    return regions[:settings["max_regions"]]


def _chaikin(points, rounds: int):
    """
    Corner cutting. A mask boundary is a staircase of single pixels; simplifying
    it directly keeps those corners and the outline reads as ragged. Rounding
    first costs about 0.002 IoU and looks markedly better.
    """
    pts = [[float(x), float(y)] for x, y in points]
    for _ in range(max(0, int(rounds))):
        if len(pts) < 4:
            break
        out = []
        for i, p in enumerate(pts):
            q = pts[(i + 1) % len(pts)]
            out.append([p[0] * .75 + q[0] * .25, p[1] * .75 + q[1] * .25])
            out.append([p[0] * .25 + q[0] * .75, p[1] * .25 + q[1] * .75])
        pts = out
    return pts


def _approx(contour, smooth: float, max_vertices: int, rounds: int = 0) -> list[list[float]]:
    if rounds:
        smoothed = _chaikin(contour.reshape(-1, 2), rounds)
        contour = np.array(smoothed, np.float32).reshape(-1, 1, 2)
    peri = cv2.arcLength(contour, True)
    eps = max(0.4, smooth * peri / 1000.0)
    for _ in range(8):
        points = cv2.approxPolyDP(contour, eps, True).reshape(-1, 2)
        if len(points) <= max_vertices:
            break
        eps *= 1.6
    return [[float(x), float(y)] for x, y in points]


def _contours_numpy(mask, settings) -> list[dict]:
    """Boundary tracing without OpenCV. Slower, same output shape."""
    labels, count = _label(mask)
    holes_labels, _ = _label(~mask)
    border_bg = set(np.unique(np.concatenate([
        holes_labels[0, :], holes_labels[-1, :],
        holes_labels[:, 0], holes_labels[:, -1]])).tolist()) - {0}

    regions = []
    for lab in range(1, count + 1):
        component = labels == lab
        area = int(component.sum())
        if area < settings["min_area"]:
            continue
        outer = _trace(component, settings)
        if len(outer) < 3:
            continue
        holes = []
        touching = np.unique(holes_labels[_dilate(component, 1) & ~component])
        for hl in touching:
            if hl == 0 or hl in border_bg:
                continue
            hole = holes_labels == hl
            if int(hole.sum()) < settings["min_hole_area"]:
                continue
            ring = _trace(hole, settings)
            if len(ring) >= 3:
                holes.append(ring)
        regions.append({"outer": outer, "holes": holes, "area": float(area)})
    regions.sort(key=lambda r: -r["area"])
    return regions[:settings["max_regions"]]


def _label(mask):
    """Four-connected component labelling, iterative so deep blobs are safe."""
    h, w = mask.shape
    labels = np.zeros((h, w), dtype=np.int32)
    current = 0
    for start in np.argwhere(mask):
        sy, sx = int(start[0]), int(start[1])
        if labels[sy, sx]:
            continue
        current += 1
        stack = [(sy, sx)]
        labels[sy, sx] = current
        while stack:
            y, x = stack.pop()
            for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not labels[ny, nx]:
                    labels[ny, nx] = current
                    stack.append((ny, nx))
    return labels, current


def _trace(component, settings) -> list[list[float]]:
    """Moore-neighbour boundary following, then Douglas–Peucker."""
    ys, xs = np.nonzero(component)
    if not len(ys):
        return []
    h, w = component.shape
    sy, sx = int(ys[0]), int(xs[0])
    dirs = [(0, 1), (1, 1), (1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0), (-1, 1)]
    on = lambda y, x: 0 <= y < h and 0 <= x < w and component[y, x]
    points = [(sx, sy)]
    cy, cx, d = sy, sx, 6
    for _ in range(4 * h * w):
        moved = False
        for k in range(8):
            nd = (d + 6 + k) % 8
            dy, dx = dirs[nd]
            if on(cy + dy, cx + dx):
                cy, cx, d = cy + dy, cx + dx, nd
                points.append((cx, cy))
                moved = True
                break
        if not moved or (cy == sy and cx == sx and len(points) > 2):
            break
    rounds = int(settings.get("smooth_rounds_contour", 0))
    smoothed = _chaikin(points, rounds) if rounds else [[float(x), float(y)] for x, y in points]
    return _douglas(smoothed, max(0.5, settings["smooth"]), settings["max_vertices"])


def _douglas(points, eps, max_vertices):
    def run(pts, e):
        if len(pts) < 3:
            return pts
        keep = [False] * len(pts)
        keep[0] = keep[-1] = True
        stack = [(0, len(pts) - 1)]
        while stack:
            s, t = stack.pop()
            best, idx = 0.0, -1
            ax, ay = pts[s]
            bx, by = pts[t]
            dx, dy = bx - ax, by - ay
            span = dx * dx + dy * dy
            for i in range(s + 1, t):
                px, py = pts[i]
                if span:
                    u = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / span))
                    d = math.hypot(px - (ax + u * dx), py - (ay + u * dy))
                else:
                    d = math.hypot(px - ax, py - ay)
                if d > best:
                    best, idx = d, i
            if best > e and idx > 0:
                keep[idx] = True
                stack.append((s, idx))
                stack.append((idx, t))
        return [p for p, k in zip(pts, keep) if k]

    out = run(points, eps)
    while len(out) > max_vertices and eps < 200:
        eps *= 1.6
        out = run(points, eps)
    return out


# ──────────────────────────────────────────────────────────────── backends ──


def _trimap(mask, settings, exclude=None, bounds=None):
    """
    Certain foreground, the search band, and everything beyond.

    The band has to be wide enough to contain wherever the true edge actually
    is. A stroke that overshoots by twenty pixels cannot be pulled back by a
    nine-pixel band — the refiner would be told, as a hard constraint, that
    background pixels are foreground. Measured on a synthetic scene, widening
    the band from 9 to 16 px took IoU from 0.84 to 0.95.

    The hard core is eroded further still (band x hard_core), so the graph cut
    is only ever certain about pixels deep inside the stroke.
    """
    band = max(1, int(settings["band_px"]))
    far = _dilate(mask, band)
    core = _erode(mask, int(band * settings["hard_core"]))
    if not core.any():                        # thin stroke: keep a token seed
        core = _erode(mask, 1)
    if not core.any():
        core = mask.copy()

    # Only this innermost part is asserted. Anything shallower stays negotiable,
    # so a stroke that spilled onto a shadow can still be corrected instead of
    # locking the shadow in as fact.
    seed = _erode(mask, int(band * settings["assert_core"]))
    if not seed.any():
        seed = _erode(core, 1)
    if not seed.any():
        seed = core.copy()

    if exclude is not None and exclude.any():
        core = core & ~exclude
        seed = seed & ~exclude
    if bounds is not None:
        far = far & bounds
        core = core & bounds
        seed = seed & bounds
    return core, far, seed


def _refine_grabcut(image, mask, settings, exclude=None, bounds=None):
    core, far, seed = _trimap(mask, settings, exclude, bounds)
    gc = np.full(mask.shape, cv2.GC_BGD, dtype=np.uint8)
    gc[far] = cv2.GC_PR_BGD
    gc[mask & far] = cv2.GC_PR_FGD      # the stroke is a suggestion, not a fact
    gc[core] = cv2.GC_PR_FGD
    gc[seed] = cv2.GC_FGD               # only the innermost part is asserted
    if bounds is not None:
        # outside a detected box is background by construction, whatever colour
        # it happens to be. This is what removes an attached shadow.
        gc[~bounds] = cv2.GC_BGD
    if exclude is not None and exclude.any():
        # what you rubbed out is background, and stays background — but only
        # deep inside, so the hollow's own edge is still free to snap
        gc[_erode(exclude, max(1, int(settings["band_px"] * 0.5)))] = cv2.GC_BGD

    if not (gc == cv2.GC_FGD).any() or not (gc == cv2.GC_BGD).any():
        raise RefineError("The stroke covers the whole image, so there is nothing to separate it from.")

    bgd = np.zeros((1, 65), np.float64)
    fgd = np.zeros((1, 65), np.float64)
    try:
        cv2.grabCut(image, gc, None, bgd, fgd,
                    int(settings["iterations"]), cv2.GC_INIT_WITH_MASK)
    except cv2.error as exc:
        raise RefineError(f"Colour segmentation could not run on this region: {exc}")
    return (gc == cv2.GC_FGD) | (gc == cv2.GC_PR_FGD)


def _refine_colorband(image, mask, settings, exclude=None, bounds=None):
    """Histogram likelihood inside the band, then majority smoothing."""
    core, far, _seed = _trimap(mask, settings, exclude, bounds)
    outside = far & ~mask
    if not core.any() or not outside.any():
        return mask

    bins = 16
    quant = (image.astype(np.int32) * bins // 256).clip(0, bins - 1)
    index = quant[..., 0] * bins * bins + quant[..., 1] * bins + quant[..., 2]

    fg_hist = np.bincount(index[core].ravel(), minlength=bins ** 3).astype(np.float64)
    bg_hist = np.bincount(index[outside].ravel(), minlength=bins ** 3).astype(np.float64)
    fg_hist += 0.5
    bg_hist += 0.5
    ratio = np.log(fg_hist / fg_hist.sum()) - np.log(bg_hist / bg_hist.sum())

    scores = ratio[index]
    decided = scores > 0
    out = core | (decided & far)
    out &= far                                  # never spill past the search band
    out |= core
    out = _majority(out, 1, int(settings["smooth_rounds"]))
    if bounds is not None:
        out &= bounds
    if exclude is not None and exclude.any():
        out &= ~_erode(exclude, max(1, int(settings["band_px"] * 0.5)))
    return out


def _sam_model_path() -> Path | None:
    folder = config.ROOT / config.REFINE["model_dir"]
    if not folder.exists():
        return None
    try:
        import onnxruntime  # noqa: F401
    except ImportError:
        return None
    for name in config.REFINE["sam_decoder_names"]:
        candidate = folder / name
        if candidate.exists():
            return candidate
    return None


_SAM_CACHE: dict = {}


def _refine_sam(image, mask, settings, exclude=None, bounds=None):
    """
    SAM-family ONNX, prompted with the stroke's box plus points sampled from
    the certain core (positive) and the certain background (negative).

    Kept behind a file check because the models are a download, not a
    dependency. Any failure here falls back to the next backend rather than
    losing the user's stroke.
    """
    import onnxruntime as ort

    decoder_path = _sam_model_path()
    encoder_path = None
    for name in config.REFINE["sam_encoder_names"]:
        candidate = decoder_path.parent / name
        if candidate.exists():
            encoder_path = candidate
            break
    if encoder_path is None:
        raise RefineError("Found an outline-model decoder but no matching encoder in models/.")

    key = (str(encoder_path), str(decoder_path))
    if key not in _SAM_CACHE:
        opts = ort.SessionOptions()
        opts.log_severity_level = 3
        _SAM_CACHE[key] = (
            ort.InferenceSession(str(encoder_path), opts, providers=["CPUExecutionProvider"]),
            ort.InferenceSession(str(decoder_path), opts, providers=["CPUExecutionProvider"]),
        )
    encoder, decoder = _SAM_CACHE[key]

    side = int(settings["sam_input_size"])
    h, w = image.shape[:2]
    scale = side / max(h, w)
    resized = cv2.resize(image, (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
                         interpolation=cv2.INTER_LINEAR)
    padded = np.zeros((side, side, 3), np.uint8)
    padded[:resized.shape[0], :resized.shape[1]] = resized

    mean = np.array([123.675, 116.28, 103.53], np.float32)
    std = np.array([58.395, 57.12, 57.375], np.float32)
    tensor = ((padded[..., ::-1].astype(np.float32) - mean) / std).transpose(2, 0, 1)[None]
    embedding = encoder.run(None, {encoder.get_inputs()[0].name: tensor})[0]

    core, far, _seed = _trimap(mask, settings, exclude, bounds)
    ys, xs = np.nonzero(mask)
    if bounds is not None and bounds.any():
        bys, bxs = np.nonzero(bounds)          # the detected box, not the stroke
        corners = [[bxs.min(), bys.min()], [bxs.max(), bys.max()]]
    else:
        corners = [[xs.min(), ys.min()], [xs.max(), ys.max()]]
    box = np.array(corners, np.float32) * scale
    coords = [box[0], box[1]]
    labels = [2.0, 3.0]                                    # SAM box corner codes

    def sample(region, label, count):
        rys, rxs = np.nonzero(region)
        if not len(rys):
            return
        step = max(1, len(rys) // count)
        for i in range(0, len(rys), step):
            coords.append([rxs[i] * scale, rys[i] * scale])
            labels.append(label)

    sample(core, 1.0, int(settings["sam_points"]))
    sample(far & ~mask, 0.0, int(settings["sam_points"]) // 2)
    if exclude is not None and exclude.any():
        sample(_erode(exclude, 2), 0.0, int(settings["sam_points"]) // 2)

    inputs = {
        "image_embeddings": embedding,
        "point_coords": np.array([coords], np.float32),
        "point_labels": np.array([labels], np.float32),
        "mask_input": np.zeros((1, 1, 256, 256), np.float32),
        "has_mask_input": np.zeros(1, np.float32),
        "orig_im_size": np.array([side, side], np.float32),
    }
    names = {i.name for i in decoder.get_inputs()}
    inputs = {k: v for k, v in inputs.items() if k in names}
    outputs = decoder.run(None, inputs)

    logits = outputs[0]
    if logits.ndim == 4 and logits.shape[1] > 1 and len(outputs) > 1:
        best = int(np.argmax(outputs[1][0]))
        logits = logits[:, best:best + 1]
    predicted = logits[0, 0] > 0
    predicted = predicted[:resized.shape[0], :resized.shape[1]]
    predicted = cv2.resize(predicted.astype(np.uint8), (w, h),
                           interpolation=cv2.INTER_NEAREST).astype(bool)

    # SAM answers the prompt, not necessarily the stroke. Keep it honest by
    # confining the result to the search band around what the user painted.
    out = (predicted & far) | core
    if bounds is not None:
        out &= bounds
    if exclude is not None and exclude.any():
        out &= ~_erode(exclude, max(1, int(settings["band_px"] * 0.5)))
    return out


# ────────────────────────────────────────────────────────────── entrypoint ──


def _load_image(path: Path, max_side: int):
    if cv2 is not None:
        data = np.fromfile(str(path), dtype=np.uint8)
        image = cv2.imdecode(data, cv2.IMREAD_COLOR)
        if image is None:
            raise RefineError(f"Could not read {path.name} as an image.")
    else:
        try:
            from PIL import Image
        except ImportError:
            raise RefineError("Refinement needs OpenCV or Pillow to read the image.")
        with Image.open(path) as img:
            image = np.array(img.convert("RGB"))[..., ::-1].copy()

    h, w = image.shape[:2]
    scale = min(1.0, max_side / max(h, w))
    if scale < 1.0:
        nh, nw = max(1, int(h * scale)), max(1, int(w * scale))
        if cv2 is not None:
            image = cv2.resize(image, (nw, nh), interpolation=cv2.INTER_AREA)
        else:
            ys = (np.arange(nh) / scale).astype(int).clip(0, h - 1)
            xs = (np.arange(nw) / scale).astype(int).clip(0, w - 1)
            image = image[ys][:, xs]
    return image, scale


def refine_array(image, rough, settings, exclude=None, bounds=None) -> tuple[list, str, list]:
    """
    Refine a boolean mask that is already in `image` coordinates.

    Split out from refine() so a batch job can load an image once and refine
    several regions in it, rather than decoding the same JPEG for every box.
    Returns (regions, backend_used, notes).
    """
    notes: list[str] = []
    chosen = pick_backend(settings.get("backend", "auto"))
    if not chosen:
        return [], "", ["No refinement backend available."]

    result = None
    order = [chosen] + [b for b in available_backends() if b != chosen]
    for candidate in order:
        try:
            if candidate == "sam":
                result = _refine_sam(image, rough, settings, exclude, bounds)
            elif candidate == "grabcut":
                result = _refine_grabcut(image, rough, settings, exclude, bounds)
            else:
                result = _refine_colorband(image, rough, settings, exclude, bounds)
            chosen = candidate
            break
        except Exception as exc:                       # noqa: BLE001
            notes.append(f"{candidate} did not run ({exc}); fell back.")
    if result is None:
        return [], "none", notes + ["Every backend failed."]

    if settings.get("close_px"):
        radius = int(settings["close_px"])
        result = _erode(_dilate(result, radius), radius)
    if settings.get("open_px"):
        radius = int(settings["open_px"])
        result = _dilate(_erode(result, radius), radius)
    if exclude is not None:
        result = result & ~_erode(exclude, 1)
    if not result.any():
        return [], chosen, notes + ["Refinement erased the region."]

    local = dict(settings)
    if not local.get("keep_holes"):
        result = _fill_gaps_cv(result)
    regions = (_contours_cv(result, local) if cv2 is not None
               else _contours_numpy(result, local))
    for region in regions:
        region.pop("area", None)
    return regions, chosen, notes


def refine(image_path, mask_runs: list[int], mask_w: int, mask_h: int,
           backend: str = "auto", overrides: dict | None = None,
           exclude_runs: list[int] | None = None,
           detect_overrides: dict | None = None) -> dict:
    """
    Snap a rough mask to the object underneath it.

    Returns {"regions": [{"outer": [[x, y], ...], "holes": [[...], ...]}],
             "backend": str, "notes": [str]} in full-resolution image pixels.
    """
    if np is None:
        raise RefineError("Refinement needs NumPy. Install it with: pip install numpy")

    settings = dict(config.REFINE)
    settings.update(overrides or {})

    chosen = pick_backend(backend)
    if not chosen:
        raise RefineError("No refinement backend available. Install NumPy, and "
                          "OpenCV for the better one: pip install opencv-python-headless")

    image, scale = _load_image(Path(image_path), int(settings["work_max_side"]))
    height, width = image.shape[:2]

    notes: list[str] = []
    rough = decode_rle(mask_runs, mask_w, mask_h)
    if not rough.any():
        return {"regions": [], "backend": chosen, "notes": ["The stroke was empty."]}

    if settings["fill_gaps"]:
        before = int(rough.sum())
        rough = _fill_gaps_cv(rough)
        if int(rough.sum()) > before * 1.05:
            notes.append("Filled the area your stroke enclosed. "
                         "Alt-drag rubs out anything that should stay hollow.")
    rough = _resize_mask(rough, height, width)

    exclude = None
    if exclude_runs:
        exclude = decode_rle(exclude_runs, mask_w, mask_h)
        exclude = _resize_mask(exclude, height, width) if exclude.any() else None
    if exclude is not None:
        rough = rough & ~exclude
        if not rough.any():
            return {"regions": [], "backend": chosen,
                    "notes": ["Everything painted was rubbed out again."]}
    # Ask the detector how far the object extends before deciding where its
    # edge is. Colour cannot separate a car from the shadow it sits on; a tight
    # box can, because everything outside it is background by construction.
    bounds, detection = None, None
    if settings.get("use_detector"):
        try:
            detection = detect.detect_box(image, rough, detect_overrides)
        except Exception as exc:                       # noqa: BLE001
            detection = None
            notes.append(f"The detector did not run ({exc}); carried on without a box.")
        if detection:
            x1, y1, x2, y2 = detection["box"]
            bounds = np.zeros(rough.shape, bool)
            bounds[y1:y2, x1:x2] = True
            if not (rough & bounds).any():
                bounds, detection = None, None

    order = [chosen] + [b for b in available_backends() if b != chosen]
    result = None
    for candidate in order:
        try:
            if candidate == "sam":
                result = _refine_sam(image, rough, settings, exclude, bounds)
            elif candidate == "grabcut":
                result = _refine_grabcut(image, rough, settings, exclude, bounds)
            else:
                result = _refine_colorband(image, rough, settings, exclude, bounds)
            chosen = candidate
            break
        except Exception as exc:                       # noqa: BLE001
            notes.append(f"{candidate} did not run ({exc}); fell back.")

    if result is None:
        result = rough
        chosen = "none"
        notes.append("Kept the stroke as drawn.")

    if settings["close_px"]:
        radius = int(settings["close_px"])
        result = _erode(_dilate(result, radius), radius)
    if settings["open_px"]:
        radius = int(settings["open_px"])
        result = _dilate(_erode(result, radius), radius)
    if not result.any():
        result = rough
        notes.append("Refinement erased the region, so the stroke was kept instead.")

    if exclude is not None:
        result = result & ~_erode(exclude, 1)
    if not settings["keep_holes"]:
        result = _fill_gaps_cv(result)

    regions = (_contours_cv(result, settings) if cv2 is not None
               else _contours_numpy(result, settings))

    inverse = 1.0 / scale if scale else 1.0
    for region in regions:
        region["outer"] = [[x * inverse, y * inverse] for x, y in region["outer"]]
        region["holes"] = [[[x * inverse, y * inverse] for x, y in ring]
                           for ring in region["holes"]]
        region.pop("area", None)

    if not regions:
        notes.append("Nothing survived the minimum area filter.")
    return {"regions": regions, "backend": chosen, "notes": notes,
            "detected": detection}
