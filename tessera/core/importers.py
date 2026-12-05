"""
Importers — bring existing annotation sets into a project.

Matching is by file stem, so `images/a_001.jpg` picks up `labels/a_001.txt`
regardless of folder layout. Anything that does not match is reported back
rather than silently dropped.
"""

from __future__ import annotations

import json
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

import config
from core import store


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


def _stem_index(items: list[dict]) -> dict[str, dict]:
    return {Path(i["rel"]).stem: i for i in items}


def _ensure_classes(pid: str, names: list[str]) -> list[dict]:
    meta = store.get_project(pid)
    classes = meta.get("classes", [])
    known = {c["name"] for c in classes}
    for name in names:
        if name and name not in known:
            classes.append({"name": name,
                            "color": config.CLASS_PALETTE[len(classes) % len(config.CLASS_PALETTE)],
                            "group": "object"})
            known.add(name)
    store.update_project(pid, {"classes": classes})
    return classes


def _merge(pid: str, item_id: str, shapes: list[dict], replace: bool) -> None:
    rec = store.load_annotations(pid, item_id)
    rec["shapes"] = shapes if replace else rec.get("shapes", []) + shapes
    store.save_annotations(pid, item_id, rec)


def import_yolo(pid: str, folder: str, class_names: list[str] | None = None,
                replace: bool = True) -> dict:
    src = Path(folder).expanduser().resolve()
    items = store.get_items(pid)
    index = _stem_index(items)

    if not class_names:
        for candidate in ("classes.txt", "obj.names", "labels.txt"):
            path = src / candidate
            if path.exists():
                class_names = [l.strip() for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
                break
    class_names = class_names or []
    _ensure_classes(pid, class_names)

    matched, skipped, total = 0, [], 0
    for txt in src.rglob("*.txt"):
        if txt.name in ("classes.txt", "obj.names", "labels.txt"):
            continue
        item = index.get(txt.stem)
        if not item:
            skipped.append(txt.name)
            continue
        w, h = int(item.get("w") or 0), int(item.get("h") or 0)
        if not w or not h:
            skipped.append(f"{txt.name} (open the image once so Tessera knows its size)")
            continue
        shapes = []
        for line in txt.read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) < 5:
                continue
            try:
                cid = int(float(parts[0]))
                nums = [float(v) for v in parts[1:]]
            except ValueError:
                continue
            label = class_names[cid] if 0 <= cid < len(class_names) else f"class_{cid}"
            if len(nums) == 4:
                cx, cy, bw, bh = nums
                shapes.append({"id": _new_id(), "type": "bbox", "label": label,
                               "points": [[(cx - bw / 2) * w, (cy - bh / 2) * h],
                                          [(cx + bw / 2) * w, (cy + bh / 2) * h]],
                               "props": {}, "attrs": {}, "meta": {"source": "import:yolo"}})
            elif len(nums) >= 6 and len(nums) % 2 == 0:
                pts = [[nums[i] * w, nums[i + 1] * h] for i in range(0, len(nums), 2)]
                kind = "rbox" if len(pts) == 4 else "polygon"
                shapes.append({"id": _new_id(), "type": kind, "label": label,
                               "points": pts, "props": {}, "attrs": {},
                               "meta": {"source": "import:yolo"}})
        _merge(pid, item["id"], shapes, replace)
        matched += 1
        total += len(shapes)
    return {"files": matched, "shapes": total, "skipped": skipped[:25],
            "skipped_count": len(skipped)}


def import_coco(pid: str, json_path: str, replace: bool = True) -> dict:
    doc = json.loads(Path(json_path).expanduser().read_text(encoding="utf-8"))
    items = store.get_items(pid)
    index = _stem_index(items)
    cats = {c["id"]: c["name"] for c in doc.get("categories", [])}
    _ensure_classes(pid, list(cats.values()))

    by_image: dict[int, list] = {}
    for ann in doc.get("annotations", []):
        by_image.setdefault(ann.get("image_id"), []).append(ann)

    matched, total, skipped = 0, 0, []
    for img in doc.get("images", []):
        item = index.get(Path(img.get("file_name", "")).stem)
        if not item:
            skipped.append(img.get("file_name", "?"))
            continue
        shapes = []
        for ann in by_image.get(img["id"], []):
            label = cats.get(ann.get("category_id"), "object")
            seg = ann.get("segmentation")
            if isinstance(seg, list) and seg and isinstance(seg[0], list) and len(seg[0]) >= 6:
                flat = seg[0]
                pts = [[flat[i], flat[i + 1]] for i in range(0, len(flat) - 1, 2)]
                shapes.append({"id": _new_id(), "type": "polygon", "label": label,
                               "points": pts, "props": {}, "attrs": ann.get("attributes", {}),
                               "meta": {"source": "import:coco"}})
            elif ann.get("bbox"):
                x, y, bw, bh = ann["bbox"]
                shapes.append({"id": _new_id(), "type": "bbox", "label": label,
                               "points": [[x, y], [x + bw, y + bh]], "props": {},
                               "attrs": ann.get("attributes", {}),
                               "meta": {"source": "import:coco"}})
        _merge(pid, item["id"], shapes, replace)
        matched += 1
        total += len(shapes)
    return {"files": matched, "shapes": total, "skipped": skipped[:25],
            "skipped_count": len(skipped)}


def import_voc(pid: str, folder: str, replace: bool = True) -> dict:
    src = Path(folder).expanduser().resolve()
    index = _stem_index(store.get_items(pid))
    matched, total, names, skipped = 0, 0, [], []
    for xml in src.rglob("*.xml"):
        item = index.get(xml.stem)
        if not item:
            skipped.append(xml.name)
            continue
        root = ET.parse(xml).getroot()
        shapes = []
        for obj in root.findall("object"):
            label = (obj.findtext("name") or "").strip()
            bnd = obj.find("bndbox")
            if not label or bnd is None:
                continue
            names.append(label)
            box = [float(bnd.findtext(t, "0")) for t in ("xmin", "ymin", "xmax", "ymax")]
            shapes.append({"id": _new_id(), "type": "bbox", "label": label,
                           "points": [[box[0], box[1]], [box[2], box[3]]],
                           "props": {}, "attrs": {}, "meta": {"source": "import:voc"}})
        _merge(pid, item["id"], shapes, replace)
        matched += 1
        total += len(shapes)
    _ensure_classes(pid, sorted(set(names)))
    return {"files": matched, "shapes": total, "skipped": skipped[:25],
            "skipped_count": len(skipped)}


def import_native(pid: str, json_path: str, replace: bool = True) -> dict:
    doc = json.loads(Path(json_path).expanduser().read_text(encoding="utf-8"))
    if doc.get("format") != "tessera/1":
        raise ValueError("Not a Tessera export.")
    index = _stem_index(store.get_items(pid))
    proj_classes = [c.get("name") for c in doc.get("project", {}).get("classes", [])]
    _ensure_classes(pid, proj_classes)
    matched, total, skipped = 0, 0, []
    for entry in doc.get("items", []):
        item = index.get(Path(entry.get("file", "")).stem)
        if not item:
            skipped.append(entry.get("file", "?"))
            continue
        _merge(pid, item["id"], entry.get("shapes", []), replace)
        matched += 1
        total += len(entry.get("shapes", []))
    return {"files": matched, "shapes": total, "skipped": skipped[:25],
            "skipped_count": len(skipped)}


DISPATCH = {"yolo": import_yolo, "coco": import_coco,
            "voc": import_voc, "tessera": import_native}


def run_import(pid: str, fmt: str, path: str, replace: bool = True,
               class_names: list[str] | None = None) -> dict:
    if fmt not in DISPATCH:
        raise ValueError(f"Unknown import format: {fmt}")
    if fmt == "yolo":
        return import_yolo(pid, path, class_names, replace)
    return DISPATCH[fmt](pid, path, replace)
