"""
API routes.

Handlers take (handler, params, query, body) and return a JSON-serialisable
object, or None if they have already written the response themselves (used for
binary media). Errors raise; core/server.py turns them into JSON.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import config
from core import exporters, importers, store


def register(api):

    # ── bootstrap & settings ────────────────────────────────────────────────

    @api.get("/api/bootstrap")
    def bootstrap(h, p, q, b):
        from core import autolabel, detect, refine
        from llm import keystore, policy, sandbox
        return {
            "ok": True,
            "app": {"name": config.APP_NAME, "version": config.VERSION,
                    "tagline": config.APP_TAGLINE},
            "settings": store.load_settings(),
            "formats": {k: {"label": v[0], "ext": v[1], "kinds": v[2]}
                        for k, v in config.EXPORT_FORMATS.items()},
            "palette": config.CLASS_PALETTE,
            "shortcuts": config.SHORTCUTS,
            "tools": config.DEFAULTS["enabled_tools"],
            "llm": {
                "enabled": config.LLM_ENABLED,
                "providers": {k: {"label": v["label"], "models": v["models"],
                                  "needs_key": v["needs_key"]}
                              for k, v in config.LLM_PROVIDERS.items()},
                "keys": keystore.status(),
                "policy": policy.describe(),
                "variants": sandbox.list_variants(),
                "backups": sandbox.list_backups(),
            },
            "refine": {**refine.describe(), "detect": detect.describe()},
            "autolabel": {**autolabel.capability(), "settings": config.AUTOLABEL},
            "projects": store.list_projects(),
            "home": str(Path.home()),
        }

    @api.post("/api/settings")
    def set_settings(h, p, q, b):
        return {"ok": True, "settings": store.save_settings(b or {})}

    # ── file system browsing (a web page cannot see real folder paths) ──────

    @api.post("/api/browse")
    def browse(h, p, q, b):
        raw = (b or {}).get("path") or str(Path.home())
        base = Path(raw).expanduser()
        if not base.exists():
            base = Path.home()
        base = base.resolve()
        entries, media = [], 0
        try:
            for child in sorted(base.iterdir(), key=lambda c: (not c.is_dir(), c.name.lower())):
                if child.name.startswith("."):
                    continue
                try:
                    is_dir = child.is_dir()
                except OSError:
                    continue
                if is_dir:
                    entries.append({"name": child.name, "path": str(child), "dir": True})
                elif child.suffix.lower() in config.IMAGE_EXTS | config.TEXT_EXTS:
                    media += 1
                if len(entries) > 500:
                    break
        except PermissionError:
            raise PermissionError(f"No permission to read {base}")
        return {"ok": True, "path": str(base), "parent": str(base.parent),
                "entries": entries, "media_here": media,
                "drives": _drives()}

    def _drives():
        if os.name != "nt":
            return [str(Path.home()), "/"]
        found = []
        for letter in "CDEFGH":
            root = Path(f"{letter}:/")
            if root.exists():
                found.append(str(root))
        return found or [str(Path.home())]

    # ── projects ────────────────────────────────────────────────────────────

    @api.get("/api/projects")
    def projects(h, p, q, b):
        return {"ok": True, "projects": store.list_projects()}

    @api.post("/api/projects")
    def create_project(h, p, q, b):
        meta = store.create_project((b or {}).get("name", ""), (b or {}).get("source", ""))
        return {"ok": True, "project": meta}

    @api.get("/api/projects/{pid}")
    def open_project(h, p, q, b):
        pid = p["pid"]
        return {"ok": True, "project": store.get_project(pid),
                "items": store.get_items(pid), "progress": store.progress(pid)}

    @api.post("/api/projects/{pid}")
    def patch_project(h, p, q, b):
        return {"ok": True, "project": store.update_project(p["pid"], b or {})}

    @api.delete("/api/projects/{pid}")
    def drop_project(h, p, q, b):
        store.delete_project(p["pid"])
        return {"ok": True}

    @api.post("/api/projects/{pid}/rescan")
    def rescan(h, p, q, b):
        result = store.rescan_project(p["pid"])
        return {"ok": True, **result, "items": store.get_items(p["pid"])}

    @api.get("/api/projects/{pid}/progress")
    def project_progress(h, p, q, b):
        return {"ok": True, "progress": store.progress(p["pid"])}

    # ── media ───────────────────────────────────────────────────────────────

    @api.get("/api/projects/{pid}/media/{item}")
    def media(h, p, q, b):
        from core.server import read_media
        path = store.item_path(p["pid"], p["item"])
        data, mime, width, height = read_media(path)
        if width and height:
            store.set_item_size(p["pid"], p["item"], width, height)
        h._send(200, data, mime, {"Cache-Control": "private, max-age=600",
                                  "X-Image-Width": str(width), "X-Image-Height": str(height)})
        return None

    @api.get("/api/projects/{pid}/thumb/{item}")
    def thumb(h, p, q, b):
        from core.server import make_thumb
        path = store.item_path(p["pid"], p["item"])
        cache = store.project_dir(p["pid"]) / "thumbs" / f"{p['item']}.jpg"
        try:
            data = make_thumb(path, cache)
        except Exception:
            h._send(204, b"", "image/jpeg")
            return None
        h._send(200, data, "image/jpeg", {"Cache-Control": "private, max-age=86400"})
        return None

    @api.get("/api/projects/{pid}/text/{item}")
    def text_item(h, p, q, b):
        path = store.item_path(p["pid"], p["item"])
        body = path.read_text(encoding="utf-8", errors="replace")
        if len(body) > 400_000:
            body = body[:400_000] + "\n\n… document truncated at 400,000 characters."
        return {"ok": True, "text": body, "chars": len(body)}

    # ── boundary refinement ─────────────────────────────────────────────────

    @api.post("/api/projects/{pid}/refine/{item}")
    def refine_region(h, p, q, b):
        """
        Take a rough mask and give back the object's real outline.

        The mask arrives as row-major run lengths rather than an image, so this
        works with no image library on the client side and stays small: a
        typical brush stroke is a few kilobytes.
        """
        from core import refine
        b = b or {}
        runs = b.get("runs")
        width, height = int(b.get("width", 0)), int(b.get("height", 0))
        if not runs or width <= 0 or height <= 0:
            raise ValueError("The refine request had no mask.")
        if width * height > 40_000_000:
            raise ValueError("That mask is too large to refine.")

        overrides = {}
        for key in ("band_px", "smooth", "min_area", "min_hole_area", "keep_holes",
                    "fill_gaps", "iterations", "use_detector", "assert_core",
                    "smooth_rounds_contour"):
            if key in b and b[key] is not None:
                overrides[key] = b[key]

        detect_overrides = {}
        for key in ("enabled", "backend", "confidence", "classes", "box_pad"):
            value = (b.get("detect") or {}).get(key)
            if value is not None:
                detect_overrides[key] = value
        try:
            result = refine.refine(store.item_path(p["pid"], p["item"]), runs,
                                   width, height, b.get("backend", "auto"), overrides,
                                   b.get("erase_runs"), detect_overrides or None)
        except refine.RefineError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, **result}

    # ── auto-annotation ─────────────────────────────────────────────────────

    @api.post("/api/projects/{pid}/autolabel")
    def autolabel_start(h, p, q, b):
        from core import autolabel
        b = b or {}
        words = b.get("words") or []
        if isinstance(words, str):
            words = [w.strip() for w in words.split(",")]
        try:
            job = autolabel.start_label(
                p["pid"], words, b.get("scope") or {"mode": "all"},
                b.get("mode", "bbox"), bool(b.get("replace")),
                b.get("detect"), b.get("refine"),
                use_examples=b.get("use_examples", True) is not False,
                auto_threshold=b.get("auto_threshold", True) is not False)
        except autolabel.AutoLabelError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "job": job.snapshot()}

    # ── models ──────────────────────────────────────────────────────────────

    @api.get("/api/models")
    def models_status(h, p, q, b):
        from core import autolabel, models
        return {"ok": True, "models": models.status(), "folder": str(config.MODELS_DIR),
                "autolabel": autolabel.capability()}

    @api.post("/api/models/fetch")
    def models_fetch(h, p, q, b):
        """Downloads only what the user asked for, from the publisher's URL."""
        from core import jobs, models
        keys = [k for k in (b or {}).get("models", []) if k in models.CATALOG]
        if not keys:
            raise ValueError("Choose at least one model.")
        if jobs.has_running("models"):
            raise ValueError("A model download is already running.")
        return {"ok": True, "job": models.start_fetch_job(keys).snapshot()}

    @api.post("/api/projects/{pid}/autorefine")
    def autolabel_refine(h, p, q, b):
        from core import autolabel
        b = b or {}
        try:
            job = autolabel.start_refine(
                p["pid"], b.get("scope") or {"mode": "all"},
                b.get("only_auto", True), b.get("min_iou"), b.get("refine"),
                b.get("keep_boxes"))
        except autolabel.AutoLabelError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "job": job.snapshot()}

    @api.post("/api/projects/{pid}/autolabel/preview")
    def autolabel_preview(h, p, q, b):
        """How many images the current scope covers, before committing to a run."""
        from core import autolabel, detect
        b = b or {}
        words = b.get("words") or []
        if isinstance(words, str):
            words = [w.strip() for w in words.split(",")]
        items = autolabel.select_items(p["pid"], b.get("scope") or {"mode": "all"})
        words = [w.strip() for w in words if w and w.strip()]
        examples = autolabel.hand_examples(p["pid"], words) if words else {}
        return {"ok": True, "images": len(items),
                "unsupported": detect.unsupported_words(words),
                "vocabulary": detect.vocabulary_mode(),
                "engines": detect.engines(),
                "examples": {w: sum(len(bx) for _, bx in v) for w, v in examples.items()}}

    @api.post("/api/projects/{pid}/autolabel/clear")
    def autolabel_clear(h, p, q, b):
        from core import autolabel
        result = autolabel.clear_auto(p["pid"], (b or {}).get("scope") or {"mode": "all"})
        return {"ok": True, **result, "progress": store.progress(p["pid"])}

    # ── jobs ────────────────────────────────────────────────────────────────

    @api.get("/api/jobs")
    def jobs_list(h, p, q, b):
        from core import jobs
        return {"ok": True, "jobs": jobs.listing((q.get("project") or [None])[0])}

    @api.get("/api/jobs/{jid}")
    def job_status(h, p, q, b):
        from core import jobs
        job = jobs.get(p["jid"])
        if not job:
            raise FileNotFoundError("That job is no longer known.")
        return {"ok": True, "job": job.snapshot()}

    @api.post("/api/jobs/{jid}/cancel")
    def job_cancel(h, p, q, b):
        from core import jobs
        job = jobs.get(p["jid"])
        if not job:
            raise FileNotFoundError("That job is no longer known.")
        job.cancel()
        return {"ok": True, "job": job.snapshot()}

    # ── annotations ─────────────────────────────────────────────────────────

    @api.get("/api/projects/{pid}/ann/{item}")
    def get_ann(h, p, q, b):
        return {"ok": True, "record": store.load_annotations(p["pid"], p["item"])}

    @api.post("/api/projects/{pid}/ann/{item}")
    def put_ann(h, p, q, b):
        record = store.save_annotations(p["pid"], p["item"], b or {})
        return {"ok": True, "record": record, "progress": store.progress(p["pid"])}

    @api.post("/api/projects/{pid}/ann-bulk")
    def bulk_ann(h, p, q, b):
        saved = 0
        for item_id, payload in ((b or {}).get("records") or {}).items():
            store.save_annotations(p["pid"], item_id, payload)
            saved += 1
        return {"ok": True, "saved": saved, "progress": store.progress(p["pid"])}

    # ── export / import ─────────────────────────────────────────────────────

    @api.post("/api/projects/{pid}/export")
    def run_export(h, p, q, b):
        b = b or {}
        result = exporters.run_export(
            p["pid"], b.get("format", "yolo_detect"), b.get("scope", "all"),
            b.get("item"), b.get("include_unlabeled"))
        return {"ok": True, **result}

    @api.post("/api/projects/{pid}/import")
    def run_import(h, p, q, b):
        b = b or {}
        result = importers.run_import(
            p["pid"], b.get("format", "yolo"), b.get("path", ""),
            bool(b.get("replace", True)), b.get("class_names"))
        return {"ok": True, **result, "project": store.get_project(p["pid"])}

    @api.get("/api/download")
    def download(h, p, q, b):
        raw = (q.get("path") or [""])[0]
        target = Path(raw).resolve()
        root = config.EXPORTS_DIR.resolve()
        if not str(target).startswith(str(root)) or not target.is_file():
            raise PermissionError("Downloads are limited to the exports folder.")
        h._send(200, target.read_bytes(), "application/octet-stream",
                {"Content-Disposition": f'attachment; filename="{target.name}"'})
        return None

    @api.get("/api/reveal")
    def reveal(h, p, q, b):
        """Open the exports folder in the OS file manager."""
        import subprocess
        target = config.EXPORTS_DIR
        target.mkdir(parents=True, exist_ok=True)
        try:
            if os.name == "nt":
                os.startfile(target)                       # noqa: S606
            elif os.uname().sysname == "Darwin":
                subprocess.Popen(["open", str(target)])
            else:
                subprocess.Popen(["xdg-open", str(target)])
            return {"ok": True, "path": str(target)}
        except Exception as exc:                           # noqa: BLE001
            return {"ok": False, "error": str(exc), "path": str(target)}

    # ── assistant ───────────────────────────────────────────────────────────

    @api.get("/api/llm/status")
    def llm_status(h, p, q, b):
        from llm import keystore, policy, sandbox
        return {"ok": True, "keys": keystore.status(), "policy": policy.describe(),
                "variants": sandbox.list_variants(), "backups": sandbox.list_backups(),
                "active": store.load_settings().get("active_variant", "")}

    @api.post("/api/llm/key")
    def llm_key(h, p, q, b):
        from llm import keystore
        b = b or {}
        provider = b.get("provider", config.LLM_DEFAULT_PROVIDER)
        if provider not in config.LLM_PROVIDERS:
            raise ValueError("Unknown provider.")
        keystore.set_key(provider, b.get("key", ""))
        return {"ok": True, "keys": keystore.status()}

    @api.post("/api/llm/test")
    def llm_test(h, p, q, b):
        from llm import providers
        b = b or {}
        settings = store.load_settings()["llm"]
        try:
            return {"ok": True, **providers.probe(
                b.get("provider") or settings["provider"],
                b.get("model") or settings["model"])}
        except Exception as exc:                           # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    @api.post("/api/llm/chat")
    def llm_chat(h, p, q, b):
        from llm import agent
        b = b or {}
        started = time.time()
        try:
            result = agent.chat(b.get("mode", "guide"), b.get("history", []),
                                b.get("message", ""), b.get("variant"))
            result["ok"] = True
            result["elapsed"] = round(time.time() - started, 1)
            return result
        except Exception as exc:                           # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    @api.get("/api/llm/variants")
    def variants(h, p, q, b):
        from llm import sandbox
        return {"ok": True, "variants": sandbox.list_variants(),
                "active": store.load_settings().get("active_variant", "")}

    @api.post("/api/llm/variants")
    def new_variant(h, p, q, b):
        from llm import sandbox
        return {"ok": True, "variant": sandbox.create_variant((b or {}).get("name", ""))}

    @api.post("/api/llm/variants/{vid}/apply")
    def apply_variant(h, p, q, b):
        from llm import sandbox
        change = (b or {}).get("change") or {}
        result = sandbox.apply_change(p["vid"], change, source="assistant")
        if result.get("ok") and (b or {}).get("activate", True):
            store.save_settings({"active_variant": p["vid"]})
        return result

    @api.post("/api/llm/variants/{vid}/undo")
    def undo_variant(h, p, q, b):
        from llm import sandbox
        return sandbox.undo_revision(p["vid"])

    @api.post("/api/llm/variants/{vid}/promote")
    def promote_variant(h, p, q, b):
        from llm import sandbox
        return sandbox.promote(p["vid"])

    @api.delete("/api/llm/variants/{vid}")
    def del_variant(h, p, q, b):
        from llm import sandbox
        if store.load_settings().get("active_variant") == p["vid"]:
            store.save_settings({"active_variant": ""})
        return sandbox.delete_variant(p["vid"])

    @api.post("/api/llm/activate")
    def activate(h, p, q, b):
        vid = (b or {}).get("variant", "")
        settings = store.save_settings({"active_variant": vid})
        return {"ok": True, "active": settings.get("active_variant", "")}

    @api.post("/api/llm/backups/{bid}/restore")
    def restore(h, p, q, b):
        from llm import sandbox
        return sandbox.restore_backup(p["bid"])

    @api.get("/api/llm/source")
    def source(h, p, q, b):
        """Lets the user read exactly what the assistant is allowed to read."""
        from llm import policy
        rel = (q.get("path") or [""])[0]
        if not rel:
            return {"ok": True, "files": policy.readable_tree()}
        path = policy.assert_readable(rel)
        return {"ok": True, "path": rel,
                "content": path.read_text(encoding="utf-8", errors="replace")[:200_000]}

    # ── lifecycle ───────────────────────────────────────────────────────────

    @api.post("/api/shutdown")
    def shutdown(h, p, q, b):
        import threading
        threading.Timer(0.4, lambda: os._exit(0)).start()
        return {"ok": True}
