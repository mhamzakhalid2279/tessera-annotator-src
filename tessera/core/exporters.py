"""
Export engine.

Every shape type is reduced to two canonical forms — an axis-aligned box and a
polygon — so a new export format only has to describe layout, never geometry.
Circles and ellipses are sampled to polygons; brush strokes already arrive as
polygons from the canvas.

Adding a format: write `_export_<name>` and register it in config.EXPORT_FORMATS.
"""

from __future__ import annotations

import csv
import json
import math
import shutil
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import config
from core import store

ELLIPSE_STEPS = 32


# ───────────────────────────────────────────────────────────────── geometry ──


def shape_polygon(shape: dict) -> list[tuple[float, float]]:
    """Canonical polygon for any shape. Empty list if the shape has no area."""
    kind = shape.get("type")
    pts = [(float(p[0]), float(p[1])) for p in shape.get("points", [])]
    props = shape.get("props", {}) or {}

    if kind == "bbox" and len(pts) >= 2:
        (x1, y1), (x2, y2) = pts[0], pts[1]
        x1, x2 = min(x1, x2), max(x1, x2)
        y1, y2 = min(y1, y2), max(y1, y2)
        return [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]

    if kind in ("polygon", "rbox") and len(pts) >= 3:
        return pts

    if kind == "circle" and pts:
        cx, cy = pts[0]
        r = float(props.get("r", 0))
        return [(cx + r * math.cos(2 * math.pi * i / ELLIPSE_STEPS),
                 cy + r * math.sin(2 * math.pi * i / ELLIPSE_STEPS))
                for i in range(ELLIPSE_STEPS)]

    if kind == "ellipse" and pts:
        cx, cy = pts[0]
        rx, ry = float(props.get("rx", 0)), float(props.get("ry", 0))
        rot = math.radians(float(props.get("rot", 0)))
        cos_r, sin_r = math.cos(rot), math.sin(rot)
        out = []
        for i in range(ELLIPSE_STEPS):
            t = 2 * math.pi * i / ELLIPSE_STEPS
            dx, dy = rx * math.cos(t), ry * math.sin(t)
            out.append((cx + dx * cos_r - dy * sin_r, cy + dx * sin_r + dy * cos_r))
        return out

    return []


def shape_holes(shape: dict) -> list[list[tuple[float, float]]]:
    """Inner rings, for shapes drawn around a hollow centre."""
    rings = (shape.get("props", {}) or {}).get("holes") or []
    out = []
    for ring in rings:
        if len(ring) >= 3:
            out.append([(float(p[0]), float(p[1])) for p in ring])
    return out


def shape_bbox(shape: dict) -> tuple[float, float, float, float] | None:
    """(x1, y1, x2, y2) or None. Points and polylines get a degenerate box."""
    poly = shape_polygon(shape)
    if not poly:
        pts = shape.get("points", [])
        if not pts:
            return None
        xs = [float(p[0]) for p in pts]
        ys = [float(p[1]) for p in pts]
        return min(xs), min(ys), max(xs), max(ys)
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    return min(xs), min(ys), max(xs), max(ys)


def _clamp01(v: float) -> float:
    return 0.0 if v < 0 else (1.0 if v > 1 else v)


def _class_index(classes: list[dict], label: str) -> int:
    for i, c in enumerate(classes):
        if c.get("name") == label:
            return i
    return -1


# ─────────────────────────────────────────────────────────────── collection ──


def _collect(pid: str, scope: str, only_item: str | None, include_unlabeled: bool):
    """Returns (meta, [(item, record)]) for the requested scope."""
    meta = store.get_project(pid)
    items = store.get_items(pid)
    anns = store.all_annotations(pid)
    rows = []
    for item in items:
        if scope == "current" and item["id"] != only_item:
            continue
        rec = anns.get(item["id"])
        if rec is None:
            if scope == "labeled" or not include_unlabeled:
                continue
            rec = {"shapes": [], "tags": [], "notes": ""}
        elif scope == "labeled" and not rec.get("shapes") and not rec.get("tags"):
            continue
        rows.append((item, rec))
    return meta, rows


def _class_names(meta: dict) -> list[str]:
    return [c.get("name", "") for c in meta.get("classes", [])]


def _need_size(item: dict) -> tuple[int, int]:
    w, h = int(item.get("w") or 0), int(item.get("h") or 0)
    return (w or 1, h or 1)


# ──────────────────────────────────────────────────────────── image formats ──


def _yolo_lines(shape, classes, w, h, mode, prec):
    idx = _class_index(classes, shape.get("label", ""))
    if idx < 0:
        return None
    f = f"{{:.{prec}f}}"

    if mode == "detect":
        box = shape_bbox(shape)
        if not box:
            return None
        x1, y1, x2, y2 = box
        cx, cy = (x1 + x2) / 2 / w, (y1 + y2) / 2 / h
        bw, bh = abs(x2 - x1) / w, abs(y2 - y1) / h
        if bw <= 0 or bh <= 0:
            return None
        vals = [cx, cy, bw, bh]

    elif mode == "seg":
        poly = shape_polygon(shape)
        if len(poly) < 3:
            return None
        vals = []
        for x, y in poly:
            vals += [_clamp01(x / w), _clamp01(y / h)]

    else:  # obb — four corners, clockwise
        poly = shape_polygon(shape)
        if len(poly) < 3:
            return None
        if len(poly) != 4:
            x1, y1, x2, y2 = shape_bbox(shape)
            poly = [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
        vals = []
        for x, y in poly:
            vals += [_clamp01(x / w), _clamp01(y / h)]

    return f"{idx} " + " ".join(f.format(_clamp01(v)) for v in vals)


def _export_yolo(pid, out: Path, scope, only_item, include_unlabeled, mode):
    meta, rows = _collect(pid, scope, only_item, include_unlabeled)
    settings = store.load_settings()
    prec = settings.get("yolo_precision", 6)
    classes = meta.get("classes", [])
    labels_dir = out / "labels"
    labels_dir.mkdir(parents=True, exist_ok=True)

    written = 0
    for item, rec in rows:
        if item["kind"] != "image":
            continue
        w, h = _need_size(item)
        lines = []
        for shape in rec.get("shapes", []):
            line = _yolo_lines(shape, classes, w, h, mode, prec)
            if line:
                lines.append(line)
        stem = Path(item["rel"]).with_suffix(".txt")
        target = labels_dir / stem
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
        written += 1

    names = _class_names(meta)
    (out / "classes.txt").write_text("\n".join(names) + "\n", encoding="utf-8")
    (out / "data.yaml").write_text(
        "# Generated by Tessera\n"
        f"path: {out.as_posix()}\ntrain: images\nval: images\n\n"
        f"nc: {len(names)}\n"
        "names:\n" + "".join(f"  {i}: {n}\n" for i, n in enumerate(names)),
        encoding="utf-8")
    return {"files": written, "classes": len(names)}


def _export_coco(pid, out: Path, scope, only_item, include_unlabeled):
    meta, rows = _collect(pid, scope, only_item, include_unlabeled)
    classes = meta.get("classes", [])
    doc = {
        "info": {"description": meta.get("name", ""), "version": "1.0",
                 "date_created": time.strftime("%Y-%m-%dT%H:%M:%S"),
                 "contributor": f"{config.APP_NAME} {config.VERSION}"},
        "licenses": [],
        "images": [], "annotations": [],
        "categories": [{"id": i + 1, "name": c.get("name", ""),
                        "supercategory": c.get("group", "object")}
                       for i, c in enumerate(classes)],
    }
    ann_id = 1
    for img_id, (item, rec) in enumerate(rows, start=1):
        if item["kind"] != "image":
            continue
        w, h = _need_size(item)
        doc["images"].append({"id": img_id, "file_name": item["rel"],
                              "width": w, "height": h})
        for shape in rec.get("shapes", []):
            idx = _class_index(classes, shape.get("label", ""))
            if idx < 0:
                continue
            box = shape_bbox(shape)
            if not box:
                continue
            x1, y1, x2, y2 = box
            poly = shape_polygon(shape)
            holes = shape_holes(shape)
            bw, bh = x2 - x1, y2 - y1

            if holes and len(poly) >= 3:
                seg = _coco_rle(poly, holes, w, h)
            elif len(poly) >= 3:
                seg = [[c for pt in poly for c in pt]]
            else:
                seg = []

            doc["annotations"].append({
                "id": ann_id, "image_id": img_id, "category_id": idx + 1,
                "bbox": [round(x1, 2), round(y1, 2), round(bw, 2), round(bh, 2)],
                "area": round(_poly_area(poly, holes) if seg else bw * bh, 2),
                "segmentation": seg, "iscrowd": 0,
                "attributes": shape.get("attrs", {}),
            })
            ann_id += 1
    out.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    return {"images": len(doc["images"]), "annotations": len(doc["annotations"])}


def _ring_area(ring) -> float:
    if len(ring) < 3:
        return 0.0
    total = 0.0
    for i in range(len(ring)):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % len(ring)]
        total += x1 * y2 - x2 * y1
    return abs(total) / 2


def _poly_area(poly, holes=None) -> float:
    """Outer ring minus its holes, so a ring-shaped region reports honestly."""
    area = _ring_area(poly)
    for ring in holes or []:
        area -= _ring_area(ring)
    return max(0.0, area)


def _coco_rle(poly, holes, width, height):
    """
    Uncompressed COCO RLE, column-major, so holes survive the round trip.

    COCO's polygon form unions its parts, so adding a hole as a second polygon
    would fill it in rather than cut it out. RLE is the only faithful option,
    and it is what every COCO reader already understands.
    """
    try:
        import numpy
        from PIL import Image, ImageDraw
    except ImportError:
        return [[c for pt in poly for c in pt]]     # holes lost; nothing better here

    canvas = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(canvas)
    draw.polygon([(float(x), float(y)) for x, y in poly], fill=1)
    for ring in holes:
        draw.polygon([(float(x), float(y)) for x, y in ring], fill=0)

    pixels = numpy.asarray(canvas, dtype=numpy.uint8)
    column_major = pixels.T.ravel()             # COCO counts run down columns

    counts, previous, run = [], 0, 0
    for value in column_major.tolist():
        v = 1 if value else 0
        if v == previous:
            run += 1
        else:
            counts.append(run)
            previous, run = v, 1
    counts.append(run)
    return {"counts": [int(c) for c in counts], "size": [height, width]}


def _export_voc(pid, out: Path, scope, only_item, include_unlabeled):
    meta, rows = _collect(pid, scope, only_item, include_unlabeled)
    out.mkdir(parents=True, exist_ok=True)
    count = 0
    for item, rec in rows:
        if item["kind"] != "image":
            continue
        w, h = _need_size(item)
        root = ET.Element("annotation")
        ET.SubElement(root, "folder").text = str(Path(item["rel"]).parent)
        ET.SubElement(root, "filename").text = Path(item["rel"]).name
        size = ET.SubElement(root, "size")
        ET.SubElement(size, "width").text = str(w)
        ET.SubElement(size, "height").text = str(h)
        ET.SubElement(size, "depth").text = "3"
        ET.SubElement(root, "segmented").text = "0"
        for shape in rec.get("shapes", []):
            box = shape_bbox(shape)
            if not box or not shape.get("label"):
                continue
            obj = ET.SubElement(root, "object")
            ET.SubElement(obj, "name").text = shape["label"]
            ET.SubElement(obj, "pose").text = "Unspecified"
            ET.SubElement(obj, "truncated").text = "0"
            ET.SubElement(obj, "difficult").text = "0"
            bnd = ET.SubElement(obj, "bndbox")
            for tag, val in zip(("xmin", "ymin", "xmax", "ymax"), box):
                ET.SubElement(bnd, tag).text = str(int(round(val)))
        target = out / Path(item["rel"]).with_suffix(".xml")
        target.parent.mkdir(parents=True, exist_ok=True)
        ET.ElementTree(root).write(target, encoding="utf-8", xml_declaration=True)
        count += 1
    return {"files": count}


def _export_labelme(pid, out: Path, scope, only_item, include_unlabeled):
    meta, rows = _collect(pid, scope, only_item, include_unlabeled)
    out.mkdir(parents=True, exist_ok=True)
    kind_map = {"bbox": "rectangle", "circle": "circle", "point": "point",
                "polyline": "linestrip"}
    count = 0
    for item, rec in rows:
        if item["kind"] != "image":
            continue
        w, h = _need_size(item)
        shapes = []
        for shape in rec.get("shapes", []):
            if not shape.get("label"):
                continue
            stype = kind_map.get(shape["type"], "polygon")
            pts = shape_polygon(shape) or [tuple(p) for p in shape.get("points", [])]
            if stype == "rectangle":
                x1, y1, x2, y2 = shape_bbox(shape)
                pts = [(x1, y1), (x2, y2)]
            shapes.append({"label": shape["label"], "points": [list(p) for p in pts],
                           "group_id": None, "shape_type": stype, "flags": {}})
        doc = {"version": "5.4.1", "flags": {}, "shapes": shapes,
               "imagePath": Path(item["rel"]).name, "imageData": None,
               "imageHeight": h, "imageWidth": w}
        target = out / Path(item["rel"]).with_suffix(".json")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(doc, indent=2), encoding="utf-8")
        count += 1
    return {"files": count}


def _export_createml(pid, out: Path, scope, only_item, include_unlabeled):
    _, rows = _collect(pid, scope, only_item, include_unlabeled)
    doc = []
    for item, rec in rows:
        if item["kind"] != "image":
            continue
        regions = []
        for shape in rec.get("shapes", []):
            box = shape_bbox(shape)
            if not box or not shape.get("label"):
                continue
            x1, y1, x2, y2 = box
            regions.append({"label": shape["label"],
                            "coordinates": {"x": round((x1 + x2) / 2, 2),
                                            "y": round((y1 + y2) / 2, 2),
                                            "width": round(x2 - x1, 2),
                                            "height": round(y2 - y1, 2)}})
        doc.append({"image": Path(item["rel"]).name, "annotations": regions})
    out.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    return {"images": len(doc)}


def _export_masks(pid, out: Path, scope, only_item, include_unlabeled):
    """Instance and semantic masks. Needs Pillow."""
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        raise RuntimeError("Mask export needs Pillow. Install it with: pip install pillow")

    meta, rows = _collect(pid, scope, only_item, include_unlabeled)
    classes = meta.get("classes", [])
    (out / "semantic").mkdir(parents=True, exist_ok=True)
    (out / "instance").mkdir(parents=True, exist_ok=True)
    count = 0
    for item, rec in rows:
        if item["kind"] != "image":
            continue
        w, h = _need_size(item)
        sem = Image.new("L", (w, h), 0)
        inst = Image.new("I", (w, h), 0)
        dsem, dinst = ImageDraw.Draw(sem), ImageDraw.Draw(inst)
        for n, shape in enumerate(rec.get("shapes", []), start=1):
            idx = _class_index(classes, shape.get("label", ""))
            poly = shape_polygon(shape)
            if idx < 0 or len(poly) < 3:
                continue
            dsem.polygon([tuple(p) for p in poly], fill=idx + 1)
            dinst.polygon([tuple(p) for p in poly], fill=n)
            for ring in shape_holes(shape):      # punch the hollow back out
                dsem.polygon([tuple(p) for p in ring], fill=0)
                dinst.polygon([tuple(p) for p in ring], fill=0)
        stem = Path(item["rel"]).with_suffix(".png")
        for img, sub in ((sem, "semantic"), (inst, "instance")):
            target = out / sub / stem
            target.parent.mkdir(parents=True, exist_ok=True)
            (img.convert("I;16") if sub == "instance" else img).save(target)
        count += 1
    (out / "classes.txt").write_text(
        "0 background\n" + "".join(f"{i+1} {n}\n" for i, n in enumerate(_class_names(meta))),
        encoding="utf-8")
    return {"files": count}


# ───────────────────────────────────────────────────────── tabular + native ──


def _flat_rows(pid, scope, only_item, include_unlabeled):
    meta, rows = _collect(pid, scope, only_item, include_unlabeled)
    header = ["item", "kind", "width", "height", "shape_id", "type", "label",
              "x1", "y1", "x2", "y2", "area", "points", "holes", "hole_points",
              "text_start", "text_end", "text", "attributes", "tags", "notes"]
    body = []
    for item, rec in rows:
        w, h = _need_size(item)
        tags = ";".join(rec.get("tags", []))
        notes = rec.get("notes", "")
        if not rec.get("shapes"):
            body.append([item["rel"], item["kind"], w, h, "", "", "", "", "", "",
                         "", "", "", "", "", "", "", "", "", tags, notes])
            continue
        for shape in rec["shapes"]:
            props = shape.get("props", {}) or {}
            box = shape_bbox(shape) or ("", "", "", "")
            poly = shape_polygon(shape)
            holes = shape_holes(shape)
            body.append([
                item["rel"], item["kind"], w, h, shape.get("id", ""),
                shape.get("type", ""), shape.get("label", ""),
                *[round(v, 2) if isinstance(v, float) else v for v in box],
                round(_poly_area(poly, holes), 2) if poly else "",
                ";".join(f"{round(x,1)},{round(y,1)}" for x, y in poly),
                len(holes) or "",
                " | ".join(";".join(f"{round(x,1)},{round(y,1)}" for x, y in ring)
                           for ring in holes),
                props.get("start", ""), props.get("end", ""),
                (props.get("text", "") or "")[:500],
                json.dumps(shape.get("attrs", {}), ensure_ascii=False)
                if shape.get("attrs") else "",
                tags, notes,
            ])
    return header, body


def _export_csv(pid, out: Path, scope, only_item, include_unlabeled):
    header, body = _flat_rows(pid, scope, only_item, include_unlabeled)
    with open(out, "w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.writer(fh)
        writer.writerow(header)
        writer.writerows(body)
    return {"rows": len(body)}


def _export_xlsx(pid, out: Path, scope, only_item, include_unlabeled):
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError:
        raise RuntimeError("Excel export needs openpyxl. Install it with: pip install openpyxl")

    header, body = _flat_rows(pid, scope, only_item, include_unlabeled)
    meta = store.get_project(pid)
    stats = store.progress(pid)

    wb = Workbook()
    ws = wb.active
    ws.title = "Annotations"
    ws.append(header)
    for row in body:
        ws.append(row)

    head_fill = PatternFill("solid", fgColor="1F242D")
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF", size=10)
        cell.fill = head_fill
        cell.alignment = Alignment(vertical="center")
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    widths = {"A": 34, "G": 18, "M": 40, "O": 40, "R": 46, "S": 26}
    for col in range(1, len(header) + 1):
        letter = get_column_letter(col)
        ws.column_dimensions[letter].width = widths.get(letter, 11)

    summary = wb.create_sheet("Summary")
    summary.append(["Project", meta.get("name", "")])
    summary.append(["Source", meta.get("source", "")])
    summary.append(["Exported", time.strftime("%Y-%m-%d %H:%M")])
    summary.append([])
    summary.append(["Items total", stats["total"]])
    summary.append(["Items labeled", stats["labeled"]])
    summary.append(["Shapes", stats["shapes"]])
    summary.append([])
    summary.append(["Class", "Count"])
    for name, count in sorted(stats["per_class"].items(), key=lambda kv: -kv[1]):
        summary.append([name, count])
    for cell in ("A1", "A2", "A3", "A5", "A6", "A7", "A9", "B9"):
        summary[cell].font = Font(bold=True)
    summary.column_dimensions["A"].width = 30
    summary.column_dimensions["B"].width = 60

    wb.save(out)
    return {"rows": len(body)}


def _export_native(pid, out: Path, scope, only_item, include_unlabeled):
    meta, rows = _collect(pid, scope, only_item, include_unlabeled)
    doc = {
        "format": "tessera/1",
        "exported": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "project": {"name": meta.get("name"), "classes": meta.get("classes", []),
                    "attributes": meta.get("attributes", [])},
        "items": [{"file": item["rel"], "kind": item["kind"],
                   "width": item.get("w", 0), "height": item.get("h", 0),
                   "shapes": rec.get("shapes", []), "tags": rec.get("tags", []),
                   "notes": rec.get("notes", ""), "status": rec.get("status", "todo")}
                  for item, rec in rows],
    }
    out.write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"items": len(doc["items"])}


# ───────────────────────────────────────────────────────────── text formats ──


def _export_jsonl_ner(pid, out: Path, scope, only_item, include_unlabeled):
    _, rows = _collect(pid, scope, only_item, include_unlabeled)
    lines = []
    for item, rec in rows:
        if item["kind"] != "text":
            continue
        try:
            text = store.item_path(pid, item["id"]).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        spans = []
        for shape in rec.get("shapes", []):
            props = shape.get("props", {}) or {}
            if shape.get("type") == "span" and shape.get("label"):
                spans.append([int(props.get("start", 0)), int(props.get("end", 0)),
                              shape["label"]])
        spans.sort()
        lines.append(json.dumps({"id": item["rel"], "text": text,
                                 "label": spans, "cats": rec.get("tags", [])},
                                ensure_ascii=False))
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"documents": len(lines)}


def _export_conll(pid, out: Path, scope, only_item, include_unlabeled):
    import re
    _, rows = _collect(pid, scope, only_item, include_unlabeled)
    blocks, docs = [], 0
    for item, rec in rows:
        if item["kind"] != "text":
            continue
        try:
            text = store.item_path(pid, item["id"]).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        spans = sorted(
            ((int((s.get("props") or {}).get("start", 0)),
              int((s.get("props") or {}).get("end", 0)), s.get("label", ""))
             for s in rec.get("shapes", []) if s.get("type") == "span" and s.get("label")))
        lines = []
        for match in re.finditer(r"\S+", text):
            start, end = match.span()
            tag = "O"
            for s_start, s_end, label in spans:
                if start >= s_start and end <= s_end:
                    tag = ("B-" if start == s_start else "I-") + label
                    break
            lines.append(f"{match.group()}\t{tag}")
            if match.group().endswith((".", "!", "?", "\n")):
                lines.append("")
        blocks.append(f"-DOCSTART- -X- O O\n\n" + "\n".join(lines))
        docs += 1
    out.write_text("\n\n".join(blocks) + "\n", encoding="utf-8")
    return {"documents": docs}


# ─────────────────────────────────────────────────────────────── entrypoint ──

_DISPATCH = {
    "yolo_detect": lambda *a: _export_yolo(*a, mode="detect"),
    "yolo_seg": lambda *a: _export_yolo(*a, mode="seg"),
    "yolo_obb": lambda *a: _export_yolo(*a, mode="obb"),
    "coco": _export_coco,
    "voc": _export_voc,
    "labelme": _export_labelme,
    "createml": _export_createml,
    "masks_png": _export_masks,
    "csv": _export_csv,
    "xlsx": _export_xlsx,
    "tessera_json": _export_native,
    "jsonl_ner": _export_jsonl_ner,
    "conll": _export_conll,
}


def run_export(pid: str, fmt: str, scope: str = "all", only_item: str | None = None,
               include_unlabeled: bool | None = None) -> dict:
    if fmt not in _DISPATCH:
        raise ValueError(f"Unknown export format: {fmt}")
    if include_unlabeled is None:
        include_unlabeled = store.load_settings().get("export_include_unlabeled", False)

    meta = store.get_project(pid)
    label, ext, _kinds = config.EXPORT_FORMATS[fmt]
    stamp = time.strftime("%Y%m%d-%H%M%S")
    safe_name = "".join(ch if ch.isalnum() or ch in "-_" else "_"
                        for ch in meta.get("name", "project"))[:40]
    base = config.EXPORTS_DIR / f"{safe_name}_{fmt}_{stamp}"
    config.EXPORTS_DIR.mkdir(parents=True, exist_ok=True)

    if ext == "dir":
        target = base
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True)
    else:
        target = base.with_suffix(ext)

    stats = _DISPATCH[fmt](pid, target, scope, only_item, include_unlabeled)

    if ext == "dir":                        # zip folders so one click downloads them
        archive = base.with_suffix(".zip")
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
            for path in target.rglob("*"):
                if path.is_file():
                    zf.write(path, path.relative_to(target))
        download = archive
    else:
        download = target

    return {"ok": True, "format": fmt, "label": label, "stats": stats,
            "path": str(download), "file": download.name,
            "size": download.stat().st_size}
