"""
The variant sandbox.

A variant is a folder under variants/ that mirrors core/. At request time the
server looks in the active variant first and falls back to core/, so a variant
containing one CSS file changes exactly that one thing.

Nothing here trusts the model. Every proposed file is checked for path escape,
size, extension and syntax before it touches the disk, and every change is
written as a numbered revision so any of them can be undone.

Promotion — copying a variant into core/ so it becomes the default for everyone
who opens the app — is the only operation that writes outside variants/. It is
triggered by the user, never by a model, and always takes a backup first.
"""

from __future__ import annotations

import ast
import difflib
import json
import re
import shutil
import time
import uuid
from pathlib import Path

import config
from llm import policy

MANIFEST = "variant.json"


# ────────────────────────────────────────────────────────────── validation ──


def _check_syntax(path: Path, content: str) -> str | None:
    """Returns a human-readable problem, or None if the file looks sane."""
    suffix = path.suffix.lower()
    if suffix == ".py":
        try:
            ast.parse(content)
        except SyntaxError as exc:
            return f"Python syntax error on line {exc.lineno}: {exc.msg}"
    elif suffix == ".json":
        try:
            json.loads(content)
        except json.JSONDecodeError as exc:
            return f"Invalid JSON on line {exc.lineno}: {exc.msg}"
    elif suffix == ".js":
        if content.count("{") != content.count("}"):
            return "Unbalanced curly braces — the file is probably truncated."
        if content.count("(") != content.count(")"):
            return "Unbalanced parentheses — the file is probably truncated."
    elif suffix == ".css":
        if content.count("{") != content.count("}"):
            return "Unbalanced braces in CSS."
    elif suffix == ".html":
        if "<script" in content and content.count("<script") != content.count("</script"):
            return "Unclosed <script> tag."
    if len(content.encode()) > config.LLM_SECURITY["max_bytes_per_file"]:
        return "File is larger than the per-file limit."
    return None


def _core_counterpart(rel: str) -> Path:
    return config.CORE_DIR / rel


def validate_change(change: dict) -> dict:
    """Dry run. Produces per-file diffs and a list of blocking problems."""
    files = change.get("files", [])
    if not isinstance(files, list) or not files:
        return {"ok": False, "problems": ["The change contained no files."], "files": []}
    limit = config.LLM_SECURITY["max_files_per_change"]
    problems, report = [], []
    if len(files) > limit:
        problems.append(f"Too many files in one change ({len(files)} > {limit}).")

    for entry in files[:limit]:
        rel = str(entry.get("path", "")).strip().lstrip("/")
        action = entry.get("action", "replace")
        content = entry.get("content", "") or ""
        item = {"path": rel, "action": action, "bytes": len(content.encode()),
                "problem": None, "diff": "", "python": rel.endswith(".py")}
        try:
            policy.assert_writable(rel)
        except policy.PolicyError as exc:
            item["problem"] = str(exc)
            problems.append(str(exc))
            report.append(item)
            continue
        if action == "replace":
            problem = _check_syntax(Path(rel), content)
            if problem:
                item["problem"] = problem
                problems.append(f"{rel}: {problem}")
            base = _core_counterpart(rel)
            old = base.read_text(encoding="utf-8").splitlines() if base.exists() else []
            item["diff"] = "\n".join(difflib.unified_diff(
                old, content.splitlines(), fromfile=f"core/{rel}",
                tofile=f"variant/{rel}", lineterm="", n=2))[:40_000]
            item["new_file"] = not base.exists()
        elif action != "delete":
            item["problem"] = f"Unknown action '{action}'."
            problems.append(item["problem"])
        report.append(item)

    if any(i["python"] for i in report) and not config.LLM_SECURITY["allow_python_variants"]:
        problems.append("Python variants are switched off in config.LLM_SECURITY.")

    return {"ok": not problems, "problems": problems, "files": report,
            "touches_python": any(i["python"] for i in report)}


# ───────────────────────────────────────────────────────────────── variants ──


def _slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (name or "variant").lower()).strip("-")[:32]
    return slug or "variant"


def variant_dir(vid: str) -> Path:
    if not vid or "/" in vid or "\\" in vid or ".." in vid:
        raise policy.PolicyError("Bad variant id")
    return policy.write_root() / vid


def create_variant(name: str) -> dict:
    vid = f"{_slug(name)}-{uuid.uuid4().hex[:6]}"
    vdir = variant_dir(vid)
    vdir.mkdir(parents=True, exist_ok=True)
    manifest = {"id": vid, "name": name or "Untitled variant",
                "created": time.time(), "updated": time.time(),
                "revisions": [], "files": []}
    (vdir / MANIFEST).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def read_manifest(vid: str) -> dict:
    path = variant_dir(vid) / MANIFEST
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {"id": vid, "name": vid, "revisions": [], "files": []}


def list_variants() -> list[dict]:
    root = policy.write_root()
    out = []
    for vdir in sorted(root.iterdir()):
        if vdir.is_dir() and (vdir / MANIFEST).exists():
            manifest = read_manifest(vdir.name)
            manifest["file_count"] = len(manifest.get("files", []))
            out.append(manifest)
    out.sort(key=lambda m: m.get("updated", 0), reverse=True)
    return out


def apply_change(vid: str, change: dict, source: str = "assistant") -> dict:
    """Writes a validated change as a new revision. Refuses on any problem."""
    check = validate_change(change)
    if not check["ok"]:
        return {"ok": False, "problems": check["problems"], "files": check["files"]}

    vdir = variant_dir(vid)
    vdir.mkdir(parents=True, exist_ok=True)
    manifest = read_manifest(vid)
    rev_id = len(manifest.get("revisions", [])) + 1
    snapshot_dir = vdir / ".revisions" / f"r{rev_id:03d}"
    snapshot_dir.mkdir(parents=True, exist_ok=True)

    touched = []
    for entry in change["files"][:config.LLM_SECURITY["max_files_per_change"]]:
        rel = str(entry["path"]).lstrip("/")
        target = policy.assert_writable(rel, vdir)
        if target.exists():                       # snapshot for undo
            snap = snapshot_dir / rel
            snap.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, snap)
        if entry.get("action") == "delete":
            target.unlink(missing_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(entry.get("content", ""), encoding="utf-8")
        touched.append(rel)

    manifest.setdefault("revisions", []).append({
        "rev": rev_id, "at": time.time(), "source": source,
        "summary": change.get("summary", "")[:300],
        "notes": change.get("notes", "")[:1000], "files": touched,
    })
    manifest["files"] = sorted({*manifest.get("files", []), *touched})
    manifest["updated"] = time.time()
    (vdir / MANIFEST).write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    return {"ok": True, "revision": rev_id, "files": touched,
            "touches_python": check["touches_python"],
            "requires_restart": check["touches_python"] and
            config.LLM_SECURITY["python_variants_require_restart"],
            "manifest": manifest}


def undo_revision(vid: str) -> dict:
    """Rolls back the newest revision using its snapshot."""
    vdir = variant_dir(vid)
    manifest = read_manifest(vid)
    revisions = manifest.get("revisions", [])
    if not revisions:
        return {"ok": False, "error": "Nothing to undo in this variant."}
    last = revisions.pop()
    snapshot_dir = vdir / ".revisions" / f"r{last['rev']:03d}"
    for rel in last["files"]:
        target = policy.assert_writable(rel, vdir)
        snap = snapshot_dir / rel
        if snap.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(snap, target)
        else:
            target.unlink(missing_ok=True)
    manifest["revisions"] = revisions
    manifest["files"] = sorted({f for rev in revisions for f in rev["files"]})
    manifest["updated"] = time.time()
    (vdir / MANIFEST).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return {"ok": True, "undone": last["summary"], "revision": last["rev"]}


def delete_variant(vid: str) -> dict:
    shutil.rmtree(variant_dir(vid), ignore_errors=True)
    return {"ok": True}


def variant_file(vid: str, rel: str) -> Path | None:
    """Overlay lookup used by the static file server. None means fall back."""
    if not vid:
        return None
    try:
        candidate = (variant_dir(vid) / rel).resolve()
        candidate.relative_to(variant_dir(vid).resolve())
    except (ValueError, policy.PolicyError):
        return None
    return candidate if candidate.is_file() else None


# ─────────────────────────────────────────────────────────────── promotion ──


def promote(vid: str) -> dict:
    """
    Copy a variant over core/, making it the default. User-initiated only.
    Takes a full timestamped backup of core/ first; restore_backup undoes it.
    """
    if config.FROZEN:
        # the installed app's core/ is part of the application bundle, which is
        # read-only (and signed on macOS). The variant keeps working as an
        # overlay; promotion is a source-checkout operation.
        return {"ok": False, "error": "Promotion is only available when running Tessera "
                "from source. In the installed app, keep the variant active instead — "
                "it overlays the default interface without changing it."}
    vdir = variant_dir(vid)
    manifest = read_manifest(vid)
    files = [f for f in manifest.get("files", []) if (vdir / f).exists()]
    if not files:
        return {"ok": False, "error": "This variant has no files to promote."}

    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = config.BACKUPS_DIR / f"core-{stamp}"
    backup.mkdir(parents=True, exist_ok=True)
    copied = []
    for rel in files:
        target = config.CORE_DIR / rel
        if target.exists():
            dest = backup / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, dest)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(vdir / rel, target)
        copied.append(rel)

    (backup / "_promoted.json").write_text(json.dumps(
        {"variant": vid, "name": manifest.get("name"), "at": stamp, "files": copied},
        indent=2), encoding="utf-8")
    return {"ok": True, "files": copied, "backup": backup.name,
            "requires_restart": any(f.endswith(".py") for f in copied)}


def list_backups() -> list[dict]:
    out = []
    if not config.BACKUPS_DIR.exists():
        return out
    for bdir in sorted(config.BACKUPS_DIR.iterdir(), reverse=True):
        info_file = bdir / "_promoted.json"
        if info_file.exists():
            try:
                info = json.loads(info_file.read_text(encoding="utf-8"))
                info["id"] = bdir.name
                out.append(info)
            except json.JSONDecodeError:
                continue
    return out


def restore_backup(bid: str) -> dict:
    if "/" in bid or ".." in bid:
        raise policy.PolicyError("Bad backup id")
    bdir = config.BACKUPS_DIR / bid
    info_file = bdir / "_promoted.json"
    if not info_file.exists():
        return {"ok": False, "error": "Backup not found."}
    info = json.loads(info_file.read_text(encoding="utf-8"))
    restored = []
    for rel in info.get("files", []):
        snap = bdir / rel
        if snap.exists():
            target = config.CORE_DIR / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(snap, target)
            restored.append(rel)
    return {"ok": True, "restored": restored,
            "requires_restart": any(f.endswith(".py") for f in restored)}
