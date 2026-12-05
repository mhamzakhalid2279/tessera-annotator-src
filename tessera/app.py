#!/usr/bin/env python3
"""
Tessera as a desktop application.

    python app.py            (or the packaged Tessera.exe / Tessera.app)

Starts the same local server as run.py, on a free loopback port, and shows it
in a native window — WebView2 on Windows, WebKit on macOS — instead of a
browser tab. Closing the window stops the server. Nothing else changes: the
security model, the data layout and every feature are exactly those of run.py.

If no native webview is available it falls back to a chromeless browser window
(Edge/Chrome --app), then to the default browser.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import config                                    # noqa: E402


def _quiet_console() -> None:
    """A windowed build has no console; give stray prints somewhere to go."""
    if sys.stdout is None or sys.stderr is None:
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        log = open(config.DATA_DIR / "tessera.log", "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or log
        sys.stderr = sys.stderr or log


def _prepare_models() -> None:
    """Keep ultralytics' own settings and downloads inside Tessera's folder,
    so the app never writes to ~/AppData/Roaming/Ultralytics or the cwd."""
    cfg = config.HOME / "ultralytics"
    cfg.mkdir(parents=True, exist_ok=True)   # ultralytics treats a missing dir as unwritable
    os.environ.setdefault("YOLO_CONFIG_DIR", str(cfg))
    os.environ.setdefault("YOLO_OFFLINE", "true")
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")


def _start_server():
    from core import store
    store.ensure_dirs()
    from core.server import build_server
    from run import free_port
    port = free_port(config.PORT, config.PORT_SCAN_LIMIT)
    server = build_server(port)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://{config.HOST}:{port}/"


class Bridge:
    """Exposed to the page as window.pywebview.api. Deliberately tiny."""

    def __init__(self):
        self.window = None

    def pick_folder(self, start: str = "") -> str:
        import webview
        kind = getattr(getattr(webview, "FileDialog", None), "FOLDER", None) or webview.FOLDER_DIALOG
        result = self.window.create_file_dialog(kind, directory=start or str(Path.home()))
        return result[0] if result else ""


def _browser_fallback(url: str) -> None:
    candidates = []
    if sys.platform == "win32":
        pf = [os.environ.get("PROGRAMFILES(X86)", ""), os.environ.get("PROGRAMFILES", ""),
              os.environ.get("LOCALAPPDATA", "")]
        for base in pf:
            candidates += [Path(base) / "Microsoft/Edge/Application/msedge.exe",
                           Path(base) / "Google/Chrome/Application/chrome.exe"]
    elif sys.platform == "darwin":
        candidates += [Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
                       Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge")]
    else:
        for name in ("google-chrome", "chromium", "microsoft-edge"):
            if shutil.which(name):
                candidates.append(Path(shutil.which(name)))
    for exe in candidates:
        if exe and exe.exists():
            subprocess.Popen([str(exe), f"--app={url}", "--window-size=1440,900"])
            return
    import webbrowser
    webbrowser.open(url)


def main() -> None:
    _quiet_console()
    _prepare_models()
    if "--safe" in sys.argv:
        from core import store
        store.ensure_dirs()
        store.save_settings({"active_variant": ""})

    server, url = _start_server()

    try:
        import webview
    except Exception:                                  # noqa: BLE001
        webview = None

    if webview is None or "--browser" in sys.argv:
        _browser_fallback(url)
        print(f"Tessera is running at {url} — close this window to stop.")
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
        server.shutdown()
        return

    bridge = Bridge()
    # Fit the screen: 1440x900 when there is room, otherwise ~92% of it, and
    # open maximised on small laptop screens where a window would only clip.
    width, height, small = 1440, 900, False
    try:
        scr = webview.screens[0]
        width, height = min(width, int(scr.width * 0.92)), min(height, int(scr.height * 0.88))
        small = scr.width < 1500 or scr.height < 900
    except Exception:                                  # noqa: BLE001
        pass
    window = webview.create_window(
        f"{config.APP_NAME} {config.VERSION}", url, js_api=bridge,
        width=width, height=height, min_size=(min(960, width), min(640, height)),
        background_color="#0B0B10", text_select=True, maximized=small)
    bridge.window = window
    try:
        webview.settings["ALLOW_DOWNLOADS"] = True
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    except Exception:                                  # noqa: BLE001
        pass
    webview.start(private_mode=False,
                  storage_path=str(config.HOME / "webview"))
    server.shutdown()
    os._exit(0)    # background jobs are threads; the window is the app's lifetime


if __name__ == "__main__":
    main()
