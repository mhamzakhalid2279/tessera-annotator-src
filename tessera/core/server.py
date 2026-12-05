"""
The local server.

Standard library only, so `python run.py` works on a fresh machine with no
install step. Pillow and openpyxl are optional and only needed for specific
features (odd image formats, mask export, Excel export).

Security posture for a localhost app:
  * binds loopback, never 0.0.0.0
  * rejects requests whose Host header is not loopback, which blocks DNS
    rebinding from a page the user has open in another tab
  * every /api route requires a session token minted at startup and handed to
    the page in its HTML, which blocks drive-by requests from other origins
  * media is served only from inside a project's own source folder
"""

from __future__ import annotations

import io
import json
import mimetypes
import os
import secrets
import struct
import threading
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import config
from core import exporters, importers, store

SESSION_TOKEN = secrets.token_urlsafe(24)
_THUMB_LOCK = threading.Lock()

mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("image/webp", ".webp")


# ───────────────────────────────────────────────────────────────────  media ──


def _dimensions_no_pillow(data: bytes) -> tuple[int, int]:
    """Header-only size probe for the common formats, so Pillow stays optional."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        w, h = struct.unpack(">II", data[16:24])
        return w, h
    if data[:2] == b"\xff\xd8":                       # JPEG
        i = 2
        while i < len(data) - 9:
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                          0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                h, w = struct.unpack(">HH", data[i + 5:i + 9])
                return w, h
            if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            i += 2 + struct.unpack(">H", data[i + 2:i + 4])[0]
    if data[:6] in (b"GIF87a", b"GIF89a"):
        w, h = struct.unpack("<HH", data[6:10])
        return w, h
    if data[:2] == b"BM":
        w, h = struct.unpack("<ii", data[18:26])
        return abs(w), abs(h)
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP" and data[12:16] == b"VP8 ":
        w, h = struct.unpack("<HH", data[26:30])
        return w & 0x3FFF, h & 0x3FFF
    return 0, 0


def _load_pillow():
    try:
        from PIL import Image
        try:                                    # optional HEIC/HEIF support
            import pillow_heif
            pillow_heif.register_heif_opener()
        except Exception:
            pass
        return Image
    except ImportError:
        return None


BROWSER_SAFE = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".jfif"}


def read_media(path: Path) -> tuple[bytes, str, int, int]:
    """Bytes the browser can render, plus true pixel dimensions."""
    raw = path.read_bytes()
    ext = path.suffix.lower()
    Image = _load_pillow()

    if ext in BROWSER_SAFE:
        width, height = _dimensions_no_pillow(raw)
        if not width and Image:
            with Image.open(io.BytesIO(raw)) as img:
                width, height = img.size
        mime = mimetypes.guess_type(path.name)[0] or "image/jpeg"
        return raw, mime, width, height

    if not Image:
        raise RuntimeError(
            f"{ext} images need Pillow to display. Install it with: pip install pillow")
    with Image.open(io.BytesIO(raw)) as img:
        width, height = img.size
        buffer = io.BytesIO()
        img.convert("RGBA" if img.mode in ("RGBA", "LA", "P") else "RGB").save(
            buffer, format="PNG")
    return buffer.getvalue(), "image/png", width, height


def make_thumb(path: Path, cache: Path) -> bytes:
    with _THUMB_LOCK:
        if cache.exists():
            return cache.read_bytes()
    Image = _load_pillow()
    if not Image:
        raise RuntimeError("Thumbnails need Pillow.")
    with Image.open(path) as img:
        img.draft("RGB", (config.THUMB_SIZE * 2, config.THUMB_SIZE * 2))
        img = img.convert("RGB")
        img.thumbnail((config.THUMB_SIZE, config.THUMB_SIZE))
        buffer = io.BytesIO()
        img.save(buffer, "JPEG", quality=config.THUMB_QUALITY)
    data = buffer.getvalue()
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(data)
    return data


# ─────────────────────────────────────────────────────────────────  routing ──


class Router:
    def __init__(self):
        self.routes: list[tuple[str, str, callable]] = []

    def add(self, method: str, pattern: str, handler):
        self.routes.append((method, pattern, handler))

    def get(self, pattern):
        return lambda fn: (self.add("GET", pattern, fn), fn)[1]

    def post(self, pattern):
        return lambda fn: (self.add("POST", pattern, fn), fn)[1]

    def delete(self, pattern):
        return lambda fn: (self.add("DELETE", pattern, fn), fn)[1]

    def match(self, method: str, path: str):
        for route_method, pattern, handler in self.routes:
            if route_method != method:
                continue
            params = _match_pattern(pattern, path)
            if params is not None:
                return handler, params
        return None, None


def _match_pattern(pattern: str, path: str):
    p_parts, path_parts = pattern.strip("/").split("/"), path.strip("/").split("/")
    if len(p_parts) != len(path_parts):
        return None
    params = {}
    for expected, actual in zip(p_parts, path_parts):
        if expected.startswith("{") and expected.endswith("}"):
            params[expected[1:-1]] = urllib.parse.unquote(actual)
        elif expected != actual:
            return None
    return params


api = Router()

# routes are registered in core/routes.py to keep this file about transport
from core import routes  # noqa: E402  (circular-by-design: routes needs `api`)

routes.register(api)


# ─────────────────────────────────────────────────────────────────  handler ──


class Handler(BaseHTTPRequestHandler):
    server_version = f"{config.APP_NAME}/{config.VERSION}"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass                                   # run.py owns the console output

    # -- helpers ------------------------------------------------------------
    def _send(self, status: int, body: bytes, mime: str, extra: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, payload, status: int = 200):
        self._send(status, json.dumps(payload).encode("utf-8"), "application/json")

    def _error(self, status: int, message: str):
        self._json({"ok": False, "error": message}, status)

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost", "[::1]", "::1", "")

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > config.REQUEST_MAX_BYTES:
            raise ValueError("Request body too large.")
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError:
            raise ValueError("Request body was not valid JSON.")

    # -- verbs --------------------------------------------------------------
    def do_GET(self):
        self._handle("GET")

    def do_HEAD(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_DELETE(self):
        self._handle("DELETE")

    def _handle(self, method: str):
        if not self._host_ok():
            return self._error(403, "Tessera only answers requests addressed to localhost.")
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        try:
            if path.startswith("/api/"):
                token = self.headers.get("X-Tessera-Token") or (query.get("token", [""])[0])
                if token != SESSION_TOKEN:
                    return self._error(403, "Stale session. Reload the page.")
                handler, params = api.match(method, path)
                if not handler:
                    return self._error(404, f"No route for {method} {path}")
                body = self._body() if method in ("POST", "DELETE") else {}
                result = handler(self, params, query, body)
                if result is not None:
                    self._json(result)
                return

            if method != "GET":
                return self._error(405, "Method not allowed here.")
            return self._serve_static(path)

        except (FileNotFoundError,) as exc:
            self._error(404, str(exc) or "Not found")
        except (ValueError, PermissionError) as exc:
            self._error(400, str(exc))
        except Exception as exc:                       # noqa: BLE001
            traceback.print_exc()
            self._error(500, f"{type(exc).__name__}: {exc}")

    # -- static -------------------------------------------------------------
    def _serve_static(self, path: str):
        from llm import sandbox

        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        if ".." in rel:
            return self._error(400, "Bad path")

        active = store.load_settings().get("active_variant", "")
        overridden = False
        candidate = sandbox.variant_file(active, f"web/{rel}")
        if candidate:
            target, overridden = candidate, True
        else:
            target = (config.WEB_DIR / rel).resolve()
            if not str(target).startswith(str(config.WEB_DIR.resolve())):
                return self._error(400, "Bad path")
        if not target.is_file():
            return self._error(404, f"Not found: {rel}")

        data = target.read_bytes()
        mime = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if target.suffix in (".html", ".css", ".js"):
            mime += "; charset=utf-8"
        if target.name == "index.html":
            data = (data.decode("utf-8")
                    .replace("{{SESSION_TOKEN}}", SESSION_TOKEN)
                    .replace("{{APP_NAME}}", config.APP_NAME)
                    .replace("{{VERSION}}", config.VERSION)).encode("utf-8")
        headers = {"Cache-Control": "no-store"}
        if overridden:
            headers["X-Tessera-Variant"] = active
        self._send(200, data, mime, headers)


def build_server(port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((config.HOST, port), Handler)
    server.daemon_threads = True
    return server
