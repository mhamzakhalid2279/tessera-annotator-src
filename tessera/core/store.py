"""
Storage layer.

One JSON file per project for metadata and classes; one JSON file per item for
annotations. Per-item files keep saves cheap on 50k-image folders and mean a
crash can never take the whole dataset with it.

Source images are never copied or modified. Tessera only ever reads them.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
import uuid
from pathlib import Path
from threading import RLock

import config

_LOCK = RLock()

# ─────────────────────────────────────────────────────────────── json helpers ─


def _atomic_write(path: Path, payload) -> None:
    """Write via temp file + replace so a killed process can't truncate data."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


def _read_json(path: Path, fallback):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError):
        return fallback


def ensure_dirs() -> None:
    for d in (config.DATA_DIR, config.PROJECTS_DIR, config.EXPORTS_DIR,
              config.BACKUPS_DIR, config.VARIANTS_DIR, config.MODELS_DIR):
        d.mkdir(parents=True, exist_ok=True)


# ──────────────────────────────────────────────────────────────────  settings ─

SETTINGS_FILE = config.DATA_DIR / "settings.json"


def load_settings() -> dict:
    """App defaults merged with whatever the Settings screen has saved."""
    saved = _read_json(SETTINGS_FILE, {})
    merged = dict(config.DEFAULTS)
    merged.update({k: v for k, v in saved.items() if k in config.DEFAULTS})
    merged["llm"] = {
        "enabled": config.LLM_ENABLED,
        "provider": saved.get("llm", {}).get("provider", config.LLM_DEFAULT_PROVIDER),
        "model": saved.get("llm", {}).get("model", ""),
        "share_annotation_data": bool(saved.get("llm", {}).get(
            "share_annotation_data", config.LLM_SECURITY["share_annotation_data"])),
        "share_file_paths": bool(saved.get("llm", {}).get(
            "share_file_paths", config.LLM_SECURITY["share_file_paths"])),
    }
    merged["active_variant"] = saved.get("active_variant", "")
    return merged


def save_settings(patch: dict) -> dict:
    with _LOCK:
        saved = _read_json(SETTINGS_FILE, {})
        for key, value in patch.items():
            if key == "llm" and isinstance(value, dict):
                saved.setdefault("llm", {}).update(value)
            elif key in config.DEFAULTS or key == "active_variant":
                saved[key] = value
        _atomic_write(SETTINGS_FILE, saved)
    return load_settings()


# ──────────────────────────────────────────────────────────────────  projects ─


def _item_id(rel_path: str) -> str:
    return hashlib.sha1(rel_path.encode("utf-8")).hexdigest()[:16]


def _kind_for(path: Path) -> str | None:
    ext = path.suffix.lower()
    if ext in config.IMAGE_EXTS:
        return "image"
    if ext in config.TEXT_EXTS:
        return "text"
    return None


def scan_source(source: Path, recursive: bool = True) -> list[dict]:
    """Index a folder (or a single file) into ordered item records."""
    items: list[dict] = []
    if source.is_file():
        candidates = [source]
        base = source.parent
    else:
        base = source
        walker = source.rglob("*") if recursive else source.glob("*")
        candidates = sorted(
            (p for p in walker if p.is_file()),
            key=lambda p: (str(p.parent).lower(), p.name.lower()),
        )
    for path in candidates:
        kind = _kind_for(path)
        if kind is None:
            continue
        rel = str(path.relative_to(base)).replace("\\", "/")
        try:
            size = path.stat().st_size
        except OSError:
            continue
        items.append({
            "id": _item_id(rel),
            "rel": rel,
            "name": path.name,
            "kind": kind,
            "bytes": size,
            "w": 0, "h": 0,          # filled lazily on first open
        })
    return items


def create_project(name: str, source: str) -> dict:
    if not (source or "").strip():
        raise ValueError("Choose a folder or file to annotate.")
    src = Path(source).expanduser().resolve()
    if not src.exists():
        raise FileNotFoundError(f"Nothing found at {src}")
    items = scan_source(src, config.RECURSIVE_IMPORT)
    if not items:
        raise ValueError("No images or text files found in that folder.")

    pid = uuid.uuid4().hex[:12]
    pdir = config.PROJECTS_DIR / pid
    (pdir / "annotations").mkdir(parents=True, exist_ok=True)

    kinds = {i["kind"] for i in items}
    meta = {
        "id": pid,
        "name": name or src.name,
        "source": str(src),
        "created": time.time(),
        "updated": time.time(),
        "kinds": sorted(kinds),
        "count": len(items),
        "classes": [],
        "attributes": [],       # schema for per-shape attribute fields
        "cursor": 0,
    }
    _atomic_write(pdir / "project.json", meta)
    _atomic_write(pdir / "items.json", items)
    return meta


def list_projects() -> list[dict]:
    ensure_dirs()
    out = []
    for pdir in sorted(config.PROJECTS_DIR.iterdir()) if config.PROJECTS_DIR.exists() else []:
        meta = _read_json(pdir / "project.json", None)
        if not meta:
            continue
        meta["labeled"] = len(list((pdir / "annotations").glob("*.json")))
        meta["missing_source"] = not Path(meta["source"]).exists()
        out.append(meta)
    out.sort(key=lambda m: m.get("updated", 0), reverse=True)
    return out


def project_dir(pid: str) -> Path:
    """Resolve a project id to its folder, refusing anything path-shaped."""
    if not pid or "/" in pid or "\\" in pid or ".." in pid:
        raise ValueError("Bad project id")
    pdir = config.PROJECTS_DIR / pid
    if not (pdir / "project.json").exists():
        raise FileNotFoundError("Project not found")
    return pdir


def get_project(pid: str) -> dict:
    return _read_json(project_dir(pid) / "project.json", {})


def get_items(pid: str) -> list[dict]:
    return _read_json(project_dir(pid) / "items.json", [])


def update_project(pid: str, patch: dict) -> dict:
    with _LOCK:
        pdir = project_dir(pid)
        meta = _read_json(pdir / "project.json", {})
        for key in ("name", "classes", "attributes", "cursor"):
            if key in patch:
                meta[key] = patch[key]
        meta["updated"] = time.time()
        _atomic_write(pdir / "project.json", meta)
    return meta


def rescan_project(pid: str) -> dict:
    """Pick up files added to the source folder since the project was made."""
    with _LOCK:
        pdir = project_dir(pid)
        meta = _read_json(pdir / "project.json", {})
        items = scan_source(Path(meta["source"]), config.RECURSIVE_IMPORT)
        known = {i["id"]: i for i in _read_json(pdir / "items.json", [])}
        for item in items:                      # keep cached dimensions
            if item["id"] in known:
                item["w"] = known[item["id"]].get("w", 0)
                item["h"] = known[item["id"]].get("h", 0)
        meta["count"] = len(items)
        meta["updated"] = time.time()
        _atomic_write(pdir / "items.json", items)
        _atomic_write(pdir / "project.json", meta)
    return {"count": len(items)}


def delete_project(pid: str) -> None:
    """Removes Tessera's records. The user's source images are untouched."""
    shutil.rmtree(project_dir(pid), ignore_errors=True)


def item_path(pid: str, item_id: str) -> Path:
    """Absolute path of an item, guarded against traversal out of the source."""
    meta = get_project(pid)
    root = Path(meta["source"]).resolve()
    for item in get_items(pid):
        if item["id"] == item_id:
            full = (root / item["rel"]).resolve() if root.is_dir() else root
            if root.is_dir() and not str(full).startswith(str(root)):
                raise ValueError("Path escapes the project source folder")
            return full
    raise FileNotFoundError("Item not found")


def set_item_size(pid: str, item_id: str, w: int, h: int) -> None:
    with _LOCK:
        pdir = project_dir(pid)
        items = _read_json(pdir / "items.json", [])
        for item in items:
            if item["id"] == item_id and (item.get("w") != w or item.get("h") != h):
                item["w"], item["h"] = w, h
                _atomic_write(pdir / "items.json", items)
                return


# ───────────────────────────────────────────────────────────────  annotations ─


def ann_path(pid: str, item_id: str) -> Path:
    if not item_id.isalnum():
        raise ValueError("Bad item id")
    return project_dir(pid) / "annotations" / f"{item_id}.json"


def load_annotations(pid: str, item_id: str) -> dict:
    return _read_json(ann_path(pid, item_id),
                      {"item": item_id, "shapes": [], "tags": [], "notes": "",
                       "status": "todo", "updated": 0})


def save_annotations(pid: str, item_id: str, payload: dict) -> dict:
    with _LOCK:
        record = {
            "item": item_id,
            "shapes": payload.get("shapes", []),
            "tags": payload.get("tags", []),
            "notes": payload.get("notes", ""),
            "status": payload.get("status", "done" if payload.get("shapes") else "todo"),
            "updated": time.time(),
        }
        path = ann_path(pid, item_id)
        if record["shapes"] or record["tags"] or record["notes"]:
            _atomic_write(path, record)
        elif path.exists():
            path.unlink()               # empty record = no file, keeps counts honest
        pdir = project_dir(pid)
        meta = _read_json(pdir / "project.json", {})
        meta["updated"] = time.time()
        _atomic_write(pdir / "project.json", meta)
    return record


def all_annotations(pid: str) -> dict[str, dict]:
    out = {}
    for path in (project_dir(pid) / "annotations").glob("*.json"):
        rec = _read_json(path, None)
        if rec:
            out[path.stem] = rec
    return out


def progress(pid: str) -> dict:
    items = get_items(pid)
    anns = all_annotations(pid)
    shapes = sum(len(a.get("shapes", [])) for a in anns.values())
    per_class: dict[str, int] = {}
    for rec in anns.values():
        for shape in rec.get("shapes", []):
            label = shape.get("label") or "unlabeled"
            per_class[label] = per_class.get(label, 0) + 1
    return {"total": len(items), "labeled": len(anns), "shapes": shapes,
            "per_class": per_class, "labeled_ids": sorted(anns)}
