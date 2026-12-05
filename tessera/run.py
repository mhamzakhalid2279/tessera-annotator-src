#!/usr/bin/env python3
"""
Tessera — start here.

    python run.py

Opens the workbench in your default browser. Everything runs on your own
machine; nothing is uploaded unless you turn on the assistant and send it a
message.

Optional flags:
    --port 9000       use a specific port
    --no-browser      start the server without opening a window
    --safe            ignore any active variant and run the default annotator
"""

from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import config                                    # noqa: E402
from core import store                           # noqa: E402

DIM = "\033[2m"
BOLD = "\033[1m"
OFF = "\033[0m"
ACCENT = "\033[38;5;99m"


def supports_colour() -> bool:
    if not sys.stdout.isatty():
        return False
    return sys.platform != "win32" or bool(os.environ.get("WT_SESSION"))


def paint(text: str, style: str) -> str:
    return f"{style}{text}{OFF}" if supports_colour() else text


def free_port(start: int, limit: int) -> int:
    for port in range(start, start + limit):
        with socket.socket() as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind((config.HOST, port))
                return port
            except OSError:
                continue
    raise SystemExit(f"No free port between {start} and {start + limit}.")


def check_optional_deps() -> list[str]:
    notes = []
    try:
        import PIL  # noqa: F401
    except ImportError:
        notes.append("Pillow is missing — TIFF/HEIC images, thumbnails and mask "
                     "export are unavailable. Fix: pip install pillow")
    try:
        import openpyxl  # noqa: F401
    except ImportError:
        notes.append("openpyxl is missing — Excel export is unavailable. "
                     "Fix: pip install openpyxl")
    try:
        import cryptography  # noqa: F401
    except ImportError:
        notes.append("cryptography is missing — API keys fall back to weaker "
                     "at-rest protection. Fix: pip install cryptography")
    return notes


def banner(url: str, notes: list[str], variant: str) -> None:
    print()
    print(paint(f"  {config.APP_NAME} {config.VERSION}", BOLD),
          paint(f"· {config.APP_TAGLINE}", DIM))
    print(paint("  ─────────────────────────────────────────────────────────", DIM))
    print(f"  Open        {paint(url, ACCENT)}")
    print(f"  Projects    {paint(str(config.PROJECTS_DIR), DIM)}")
    print(f"  Exports     {paint(str(config.EXPORTS_DIR), DIM)}")
    if variant:
        print(f"  Variant     {paint(variant, ACCENT)} {paint('(assistant overlay active)', DIM)}")
    for note in notes:
        print(f"  {paint('note', DIM)}        {note}")
    print()
    print(paint("  Ctrl+C to stop.", DIM))
    print()


def main() -> None:
    # The banner draws with box characters; a redirected Windows console is
    # cp1252 and would crash on them before the server ever started.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:                              # noqa: BLE001
            pass
    parser = argparse.ArgumentParser(add_help=True, description=config.APP_TAGLINE)
    parser.add_argument("--port", type=int, default=config.PORT)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--safe", action="store_true",
                        help="run the default annotator, ignoring any active variant")
    args = parser.parse_args()

    store.ensure_dirs()
    if args.safe:
        store.save_settings({"active_variant": ""})

    from core.server import build_server        # imported late so --safe lands first

    port = free_port(args.port, config.PORT_SCAN_LIMIT)
    url = f"http://{config.HOST}:{port}/"
    server = build_server(port)

    active = store.load_settings().get("active_variant", "")
    banner(url, check_optional_deps(), active)

    if config.OPEN_BROWSER_ON_START and not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print(paint("\n  Stopped. Your work is saved.\n", DIM))
        server.shutdown()


if __name__ == "__main__":
    main()
