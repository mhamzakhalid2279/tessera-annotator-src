"""
Auto-annotation.

Two jobs live here, and they are deliberately separate steps rather than one
button, because they answer different questions and fail in different ways.

  label    You type a word. A detector finds every instance of it across the
           images you chose and writes boxes, or polygons if you asked for
           segmentation. Fast, wide, approximate.

  refine   A second pass over what the first one produced, tightening each
           shape onto the real object boundary. Slower per image, so it runs in
           the background while you carry on working.

Everything either job writes is marked `meta.source = "auto:..."` and
`meta.auto = True`. That matters for three reasons: the refinement pass can
find its own output without touching shapes you drew by hand, you can tell at a
glance in the side panel which shapes a machine produced, and "clear auto
annotations" can undo a bad run without taking your work with it.

Nothing here is destructive by default. A refinement that disagrees with the
original is only accepted if the two overlap enough to be the same object —
otherwise the model has found something else in the frame, and replacing your
annotation with it would be worse than leaving it alone.
"""

from __future__ import annotations

import time

import config
from core import detect, jobs, refine as refiner, segment, store

try:
    import numpy as np
except ImportError:                                   # pragma: no cover
    np = None

try:
    import cv2
except ImportError:
    cv2 = None


class AutoLabelError(RuntimeError):
    pass


# ─────────────────────────────────────────────────────────────────── helpers ─


def capability() -> dict:
    det = detect.describe()
    return {
        "vocabulary": det["vocabulary"],
        "detectors": det["available"],
        "refiners": refiner.available_backends(),
        "closed_vocabulary": det["closed_vocabulary"],
        "engines": detect.engines(),
        "outlines": "sam" if segment.available() else "refine",
        "defaults": {"fast": config.DETECT["confidence"],
                     "accurate": config.DETECT["owl_confidence"]},
        "ready": bool(det["available"]) or detect.engines()["accurate"],
    }


def _load(pid: str, item: dict):
    path = store.item_path(pid, item["id"])
    if cv2 is not None:
        data = np.fromfile(str(path), dtype=np.uint8)
        image = cv2.imdecode(data, cv2.IMREAD_COLOR)
        if image is None:
            raise AutoLabelError(f"Could not read {item['name']}.")
        return image
    from PIL import Image
    with Image.open(path) as img:
        return np.array(img.convert("RGB"))[..., ::-1].copy()


def _new_id() -> str:
    import uuid
    return uuid.uuid4().hex[:12]


def select_items(pid: str, scope: dict) -> list[dict]:
    """Turn the dialog's scope choice into a concrete list of image items."""
    items = [i for i in store.get_items(pid) if i["kind"] == "image"]
    mode = scope.get("mode", "all")

    if mode == "current":
        wanted = scope.get("item")
        return [i for i in items if i["id"] == wanted]
    if mode == "range":
        start = max(1, int(scope.get("from", 1)))
        end = min(len(items), int(scope.get("to", len(items))))
        return items[start - 1:end] if end >= start else []
    if mode == "unlabelled":
        done = set(store.progress(pid)["labeled_ids"])
        return [i for i in items if i["id"] not in done]
    return items


def _ensure_classes(pid: str, names: list[str]) -> None:
    meta = store.get_project(pid)
    classes = meta.get("classes", [])
    known = {c["name"] for c in classes}
    added = False
    palette = config.CLASS_PALETTE
    for name in names:
        if name and name not in known:
            classes.append({"name": name,
                            "color": palette[len(classes) % len(palette)],
                            "group": "object"})
            known.add(name)
            added = True
    if added:
        store.update_project(pid, {"classes": classes})


def _box_shape(box, label, score, backend):
    x1, y1, x2, y2 = box
    return {
        "id": _new_id(), "type": "bbox", "label": label,
        "points": [[float(x1), float(y1)], [float(x2), float(y2)]],
        "props": {}, "attrs": {"confidence": round(float(score), 3)},
        "meta": {"created": time.time() * 1000, "auto": True,
                 "source": f"auto:{backend}", "score": round(float(score), 3)},
    }


def _region_shape(region, label, score, source):
    return {
        "id": _new_id(), "type": "polygon", "label": label,
        "points": region["outer"],
        "props": {"holes": region["holes"]} if region["holes"] else {},
        "attrs": {"confidence": round(float(score), 3)},
        "meta": {"created": time.time() * 1000, "auto": True,
                 "source": f"auto:{source}", "score": round(float(score), 3)},
    }


def _polygon_shapes(image, box, label, score, backend, settings):
    """Turn a detected box into a polygon by refining inside it."""
    height, width = image.shape[:2]
    x1, y1, x2, y2 = box
    rough = np.zeros((height, width), bool)
    # start from slightly inside the box: its edges usually sit on background
    inset_x = max(1, int((x2 - x1) * 0.04))
    inset_y = max(1, int((y2 - y1) * 0.04))
    rough[y1 + inset_y:y2 - inset_y, x1 + inset_x:x2 - inset_x] = True
    if not rough.any():
        rough[y1:y2, x1:x2] = True

    bounds = np.zeros((height, width), bool)
    bounds[y1:y2, x1:x2] = True

    local = dict(config.REFINE)
    local.update(settings or {})
    local["use_detector"] = False          # the box is already the detection
    regions, used, _notes = refiner.refine_array(image, rough, local, None, bounds)

    shapes = []
    for region in regions[:1]:             # one box, one object
        shapes.append({
            "id": _new_id(), "type": "polygon", "label": label,
            "points": region["outer"],
            "props": {"holes": region["holes"]} if region["holes"] else {},
            "attrs": {"confidence": round(float(score), 3)},
            "meta": {"created": time.time() * 1000, "auto": True,
                     "source": f"auto:{backend}+{used}",
                     "score": round(float(score), 3)},
        })
    if not shapes:
        shapes.append(_box_shape(box, label, score, backend))
    return shapes


# ──────────────────────────────────────────────────────────────── labelling ─


# ──────────────────────────────────────────────────────── learning from you ─
# Boxes you drew by hand are the best description of a class there is. With
# the accurate engine each one becomes a query ("more like this"), and the
# images they sit in — which you labelled — tell us where the score threshold
# belongs for *this* class in *this* dataset, instead of one global number.


def _closed_box(shape):
    from core.exporters import shape_bbox
    if shape.get("type") in ("point", "polyline", "span"):
        return None
    box = shape_bbox(shape)
    if not box or box[2] - box[0] < 4 or box[3] - box[1] < 4:
        return None
    return [float(v) for v in box]


def hand_examples(pid: str, words: list[str], limit_images: int | None = None) -> dict:
    """{word: [(item, [boxes drawn by hand on that item])]} — most recent first."""
    limit_images = limit_images or int(config.AUTOLABEL["example_images"])
    items = {i["id"]: i for i in store.get_items(pid) if i["kind"] == "image"}
    found = {w: [] for w in words}
    records = store.all_annotations(pid)
    ordered = sorted(records.items(), key=lambda kv: -(kv[1].get("updated") or 0))
    for item_id, record in ordered:
        if item_id not in items:
            continue
        per = {}
        for s in record.get("shapes", []):
            if (s.get("meta") or {}).get("auto") or s.get("label") not in found:
                continue
            box = _closed_box(s)
            if box:
                per.setdefault(s["label"], []).append(box)
        for w, boxes in per.items():
            if len(found[w]) < limit_images:
                found[w].append((items[item_id], boxes))
    return {w: v for w, v in found.items() if v}


def _example_queries(pid, examples: dict, job=None) -> list:
    from core import owl
    eng = owl.engine()
    out = []
    for w, entries in examples.items():
        qs = []
        for item, boxes in entries:
            if job:
                job.check()
                job.note(f"Learning “{w}” from your example on {item['name']}…")
            emb = eng.embed(_load(pid, item), key=("item", pid, item["id"]))
            for b in boxes[: int(config.AUTOLABEL["examples_per_image"])]:
                qs.append(eng.example_query(emb, b)[0])
        if qs:
            m = sum(qs) / len(qs)
            out.append((w, m / m.norm()))
    return out


def _image_threshold(dets, truth, floor, shrink, ceil=0.99):
    """Threshold suggested by one labelled image. dets: [(score, box)].

    A fully labelled image gives the best-F1 threshold, eased toward recall by
    `shrink`. But people often box only a couple of objects and leave the rest
    ("draw two, it finds the rest"); then every unboxed object would count as a
    false positive and push the threshold up past most of them. When many
    detections that look like the boxed ones score as high as the boxed ones,
    the image is taken as partly labelled: the threshold goes in the gap
    between the scores of objects and of background, never above what keeps
    your own boxes."""
    if not truth or not dets:
        return None
    ranked = sorted(dets, key=lambda d: -d[0])
    used, flags = set(), []
    for s, b in ranked:
        best, bj = 0.0, -1
        for j, t in enumerate(truth):
            if j in used:
                continue
            v = _iou_box(b, t)
            if v > best:
                best, bj = v, j
        if best >= 0.5:
            used.add(bj)
            flags.append((s, 1, b))
        else:
            flags.append((s, 0, b))
    hits = [s for s, h, _ in flags if h]
    if hits and _looks_partial(flags, truth, min(hits)):
        return _valley_threshold([s for s, _, _ in flags], floor, min(hits) * shrink)
    best_t, best_f = None, -1.0
    tp = 0
    for k, (s, hit, _) in enumerate(flags):
        tp += hit
        if s < floor or s > ceil:
            continue
        p, r = tp / (k + 1), tp / len(truth)
        f = 2 * p * r / (p + r) if p + r else 0.0
        if f > best_f:
            best_f, best_t = f, s
    return None if best_t is None else best_t * shrink


def _area(b) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def _looks_partial(flags, truth, lowest_hit, ratio=3, at_least=6) -> bool:
    """Many unmatched detections, the size of your boxes, scoring at least as
    high as one of your boxes: those are objects you did not box, not mistakes."""
    areas = sorted(_area(t) for t in truth)
    typical = areas[len(areas) // 2]
    if typical <= 0:
        return False
    alike = sum(1 for s, h, b in flags
                if not h and s >= lowest_hit and 0.5 <= _area(b) / typical <= 2.0)
    return alike >= max(at_least, ratio * len(truth))


def _valley_threshold(scores, floor, cap, half=0.05, step=0.01):
    """The quietest score band between `floor` and `cap`: real objects and
    background junk tend to form two clusters of scores, and the threshold
    belongs in the gap between them. Ties go to the higher threshold."""
    if cap <= floor + half:
        return max(floor, cap)
    arr = np.asarray(scores, dtype=float)
    grid = np.arange(floor + half, cap + 1e-9, step)
    density = np.array([((arr >= t - half) & (arr < t + half)).sum() for t in grid])
    quiet = np.flatnonzero(density == density.min())
    return float(grid[quiet[-1]])


def _iou_box(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / u if u > 0 else 0.0


def _auto_thresholds(pid, words, examples, queries, overrides, job=None) -> dict:
    """Per word, the threshold that best reproduces your own labelling on the
    images you labelled, eased a little toward recall (those images are the
    easy ones: they are where the examples came from)."""
    floor = float(config.AUTOLABEL["auto_threshold_floor"])
    shrink = float(config.AUTOLABEL["auto_threshold_shrink"])
    low = dict(overrides or {})
    low["owl_confidence"] = floor
    low["confidence"] = floor
    out = {}
    for w, entries in examples.items():
        picks = []
        for item, boxes in entries:
            if job:
                job.check()
            image = _load(pid, item)
            dets = detect.detect_all(image, [w], low,
                                     examples=[q for q in queries if q[0] == w],
                                     cache_key=("item", pid, item["id"]))
            t = _image_threshold([(d["score"], list(d["box"])) for d in dets if d["label"] == w],
                                 boxes, floor, shrink)
            if t is not None:
                picks.append(t)
        if picks:
            out[w] = max(floor, float(np.median(picks)))
    return out


def _overlaps_existing(box, label, existing) -> bool:
    """Don't lay a machine box on top of one you already drew."""
    for s in existing:
        if s.get("label") != label:
            continue
        b = _closed_box(s)
        if b and _iou_box(box, b) > 0.6:
            return True
    return False


def start_label(pid: str, words: list[str], scope: dict, mode: str = "bbox",
                replace: bool = False, detect_overrides: dict | None = None,
                refine_overrides: dict | None = None, use_examples: bool = True,
                auto_threshold: bool = True) -> jobs.Job:
    if np is None:
        raise AutoLabelError("Auto-annotation needs NumPy. Install it with: pip install numpy")
    words = [w.strip() for w in words if w and w.strip()]
    if not words:
        raise AutoLabelError("Type at least one class name.")
    if not detect.available_backends() and not detect.engines()["accurate"]:
        raise AutoLabelError(
            "No detector installed. Open Settings → Models to add one.")

    items = select_items(pid, scope)
    if not items:
        raise AutoLabelError("That selection contains no images.")

    _ensure_classes(pid, words)
    project_name = store.get_project(pid).get("name", "")
    title = f"Auto-annotating “{', '.join(words)}” in {project_name}"
    overrides = dict(detect_overrides or {})

    def worker(job: jobs.Job):
        found, skipped, empty = 0, 0, 0
        queries, thresholds = [], {}
        examples = hand_examples(pid, words) if use_examples else {}
        engine = detect.pick_engine({**config.DETECT, **overrides}, bool(examples))
        if examples and engine in ("accurate", "both"):
            queries = _example_queries(pid, examples, job)
        if examples and auto_threshold:
            # any engine: the images you labelled say where the line belongs
            job.note("Choosing a threshold from your labelled images…")
            thresholds = _auto_thresholds(pid, words, examples, queries, overrides, job)
        user_conf = float(overrides.get("owl_confidence" if engine != "fast" else "confidence",
                                        config.DETECT["owl_confidence" if engine != "fast"
                                                      else "confidence"]))
        run_overrides = dict(overrides)
        if thresholds:
            # detect permissively, then apply each word's own threshold
            low = min([user_conf] + list(thresholds.values()))
            run_overrides["owl_confidence"] = low
            run_overrides["confidence"] = min(low, float(run_overrides.get(
                "confidence", config.DETECT["confidence"])))
        use_sam = mode == "polygon" and segment.available()

        for index, item in enumerate(items, start=1):
            job.check()
            try:
                image = _load(pid, item)
            except Exception as exc:                   # noqa: BLE001
                skipped += 1
                job.step(f"Skipped {item['name']}: {exc}")
                continue

            height, width = image.shape[:2]
            if item.get("w") != width or item.get("h") != height:
                store.set_item_size(pid, item["id"], width, height)

            detections = detect.detect_all(image, words, run_overrides, examples=queries,
                                           cache_key=("item", pid, item["id"]))
            if thresholds:
                detections = [d for d in detections
                              if d["score"] >= thresholds.get(d["label"], user_conf)]
            record = store.load_annotations(pid, item["id"])
            existing = record.get("shapes", [])
            if replace:
                existing = [s for s in existing if not (s.get("meta") or {}).get("auto")]
            detections = [d for d in detections
                          if not _overlaps_existing(list(d["box"]), d["label"], existing)]

            shapes = []
            masks = []
            if use_sam and detections:
                try:
                    masks = segment.masks_for_boxes(image, [d["box"] for d in detections])
                except Exception:                      # noqa: BLE001
                    import traceback
                    traceback.print_exc()
                    masks = []
            for k, d in enumerate(detections):
                label = d["label"] if d["label"] in words else words[0]
                if mode == "polygon" and masks:
                    region = segment.outline(masks[k], d["box"], refine_overrides)
                    if region:
                        shapes.append(_region_shape(region, label, d["score"],
                                                    f"{d['backend']}+sam"))
                        continue
                if mode == "polygon":
                    shapes.extend(_polygon_shapes(image, d["box"], label,
                                                  d["score"], d["backend"],
                                                  refine_overrides))
                else:
                    shapes.append(_box_shape(d["box"], label, d["score"], d["backend"]))

            if shapes:
                record["shapes"] = existing + shapes
                store.save_annotations(pid, item["id"], record)
                found += len(shapes)
                job.step(f"{item['name']} — {len(shapes)} found "
                         f"({index}/{len(items)})", touched=item["id"])
            else:
                empty += 1
                if replace and existing != record.get("shapes", []):
                    record["shapes"] = existing
                    store.save_annotations(pid, item["id"], record)
                job.step(f"{item['name']} — nothing found "
                         f"({index}/{len(items)})", touched=item["id"])

        return {"shapes": found, "images": len(items),
                "empty": empty, "skipped": skipped, "words": words, "mode": mode,
                "engine": engine, "examples": {w: sum(len(b) for _, b in v)
                                               for w, v in examples.items()},
                "thresholds": {w: round(t, 3) for w, t in thresholds.items()},
                "outlines": "sam" if use_sam else ("refine" if mode == "polygon" else "")}

    return jobs.start("label", title, len(items), worker, project=pid)


# ─────────────────────────────────────────────────────────────── refinement ─


def _seed_mask(shape, height, width):
    """
    Where to *start* refining from, which is not the same as the shape itself.

    A box is mostly background — a car fills maybe 60% of its own bounding box,
    the rest is road. Handing the whole box to the refiner as foreground poisons
    its colour model and the result grows outwards instead of tightening. So a
    box is seeded from its inset interior and allowed to shrink onto the object,
    exactly as the polygon path does. A polygon already traces the object, so it
    seeds from itself.
    """
    if shape.get("type") != "bbox":
        return _mask_of(shape, height, width)

    from core.exporters import shape_bbox
    box = shape_bbox(shape)
    if not box:
        return None
    x1, y1, x2, y2 = [int(round(v)) for v in box]
    inset_x = max(1, int((x2 - x1) * config.AUTOLABEL["refine_box_inset"]))
    inset_y = max(1, int((y2 - y1) * config.AUTOLABEL["refine_box_inset"]))
    mask = np.zeros((height, width), bool)
    mask[max(0, y1 + inset_y):min(height, y2 - inset_y),
         max(0, x1 + inset_x):min(width, x2 - inset_x)] = True
    if not mask.any():
        mask[max(0, y1):min(height, y2), max(0, x1):min(width, x2)] = True
    return mask


def _mask_of(shape, height, width):
    mask = np.zeros((height, width), np.uint8)
    from core.exporters import shape_holes, shape_polygon
    poly = shape_polygon(shape)
    if len(poly) < 3:
        return None
    cv2.fillPoly(mask, [np.array(poly, np.int32)], 1)
    for ring in shape_holes(shape):
        cv2.fillPoly(mask, [np.array(ring, np.int32)], 0)
    return mask.astype(bool)


def _iou(a, b) -> float:
    union = (a | b).sum()
    return float((a & b).sum()) / float(union) if union else 0.0


def start_refine(pid: str, scope: dict, only_auto: bool = True,
                 min_iou: float | None = None,
                 refine_overrides: dict | None = None,
                 keep_boxes: bool | None = None) -> jobs.Job:
    """
    Tighten shapes that already exist onto the real object boundary.

    A refinement is accepted only when it overlaps the original enough to be
    the same object. Below that threshold the refiner has locked onto something
    else nearby, and replacing a roughly-right annotation with a precisely
    wrong one is the worse outcome — so the original is kept and counted.
    """
    if np is None or cv2 is None:
        raise AutoLabelError(
            "The refinement pass needs NumPy and OpenCV. Install them with: "
            "pip install numpy opencv-python-headless")
    if not refiner.available_backends():
        raise AutoLabelError("No refinement backend available.")

    threshold = float(config.AUTOLABEL["refine_min_iou"] if min_iou is None else min_iou)
    keep_boxes = (config.AUTOLABEL["refine_keeps_boxes"]
                  if keep_boxes is None else bool(keep_boxes))
    max_shrink = float(config.AUTOLABEL["refine_max_shrink"])
    all_items = select_items(pid, scope)
    annotations = store.all_annotations(pid)

    items = []
    for item in all_items:
        record = annotations.get(item["id"])
        if not record:
            continue
        candidates = [s for s in record.get("shapes", [])
                      if (not only_auto or (s.get("meta") or {}).get("auto"))]
        if candidates:
            items.append(item)
    if not items:
        raise AutoLabelError(
            "Nothing to refine in that selection."
            + (" Only auto-annotated shapes are included — untick that to "
               "refine everything." if only_auto else ""))

    project_name = store.get_project(pid).get("name", "")
    title = f"Refining annotations in {project_name}"

    def worker(job: jobs.Job):
        tightened = improved = kept = failed = 0
        for index, item in enumerate(items, start=1):
            job.check()
            try:
                image = _load(pid, item)
            except Exception as exc:                    # noqa: BLE001
                failed += 1
                job.step(f"Skipped {item['name']}: {exc}")
                continue

            height, width = image.shape[:2]
            record = store.load_annotations(pid, item["id"])
            shapes = record.get("shapes", [])
            changed = False

            for shape in shapes:
                job.check()
                meta = shape.get("meta") or {}
                if only_auto and not meta.get("auto"):
                    continue
                if shape.get("type") in ("point", "polyline", "span"):
                    continue

                original = _mask_of(shape, height, width)
                seed = _seed_mask(shape, height, width)
                if original is None or seed is None or not seed.any():
                    continue

                ys, xs = np.nonzero(original)
                pad = int(config.AUTOLABEL["refine_box_pad"])
                bounds = np.zeros((height, width), bool)
                bounds[max(0, ys.min() - pad):min(height, ys.max() + 1 + pad),
                       max(0, xs.min() - pad):min(width, xs.max() + 1 + pad)] = True

                local = dict(config.REFINE)
                local.update(refine_overrides or {})
                local["use_detector"] = False
                regions, used, _notes = refiner.refine_array(
                    image, seed, local, None, bounds)
                if not regions:
                    kept += 1
                    continue

                candidate = dict(shape)
                candidate["type"] = "polygon"
                candidate["points"] = regions[0]["outer"]
                candidate["props"] = ({"holes": regions[0]["holes"]}
                                      if regions[0]["holes"] else {})
                new_mask = _mask_of(candidate, height, width)
                if new_mask is None or not new_mask.any():
                    kept += 1
                    continue

                # compared against the shape as it stands, so a box scores the
                # fraction of itself the object actually fills
                overlap = _iou(original, new_mask)
                if overlap < threshold:
                    # not the same object any more; keep what was there
                    kept += 1
                    continue

                if shape.get("type") == "bbox" and keep_boxes:
                    # a box stays a box, just tightened onto what was found
                    nys, nxs = np.nonzero(new_mask)
                    old = shape["points"]
                    old_area = (abs(old[1][0] - old[0][0]) *
                                abs(old[1][1] - old[0][1])) or 1.0
                    new_area = float((nxs.max() - nxs.min()) * (nys.max() - nys.min()))
                    if new_area / old_area < (1.0 - max_shrink):
                        # collapsed onto a headlight rather than the car
                        kept += 1
                        continue
                    shape["points"] = [[float(nxs.min()), float(nys.min())],
                                       [float(nxs.max()), float(nys.max())]]
                else:
                    shape["type"] = "polygon"
                    shape["points"] = candidate["points"]
                    shape["props"] = candidate["props"]

                shape["meta"] = {**meta, "refined": used,
                                 "refined_iou": round(overlap, 3)}
                tightened += 1
                if overlap < 0.97:
                    improved += 1
                shape["attrs"] = {**(shape.get("attrs") or {}),
                                  "refined_overlap": round(overlap, 3)}
                changed = True

            if changed:
                store.save_annotations(pid, item["id"], record)
            job.step(f"{item['name']} ({index}/{len(items)})", touched=item["id"])

        return {"images": len(items), "tightened": tightened,
                "changed": improved, "kept": kept, "failed": failed,
                "min_iou": threshold, "keep_boxes": keep_boxes}

    return jobs.start("refine", title, len(items), worker, project=pid)


# ────────────────────────────────────────────────────────────────── cleanup ─


def clear_auto(pid: str, scope: dict) -> dict:
    """Remove machine-made shapes, leaving anything hand-drawn untouched."""
    removed, touched = 0, 0
    for item in select_items(pid, scope):
        record = store.load_annotations(pid, item["id"])
        shapes = record.get("shapes", [])
        kept = [s for s in shapes if not (s.get("meta") or {}).get("auto")]
        if len(kept) != len(shapes):
            removed += len(shapes) - len(kept)
            record["shapes"] = kept
            store.save_annotations(pid, item["id"], record)
            touched += 1
    return {"removed": removed, "images": touched}
