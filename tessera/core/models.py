"""
Model catalog and downloader.

Tessera never downloads anything on its own. This module only lists the
weights each engine can use, says which are present, and — when the user
presses Download in Settings → Models, or runs `python -m core.models fetch` —
fetches them from the publisher's own URL into config.MODELS_DIR.

Downloads are resumable (`.part` files), run as ordinary background jobs, and
can be cancelled like any other job.
"""

from __future__ import annotations

import os
import sys
import time
import urllib.request
from pathlib import Path

import config

GH = "https://github.com/ultralytics/assets/releases/download"
HF_OWL = "https://huggingface.co/google/owlv2-base-patch16-ensemble/resolve/main"
# as published in openai/CLIP (clip/clip.py, _MODELS["ViT-B/32"])
CLIP_B32_URL = ("https://openaipublic.azureedge.net/clip/models/"
                "40d365715913c9da98579312b702a82c18be219cc2a73407c4526f58eba950af/ViT-B-32.pt")
CATALOG = {
    "world-l": {
        "name": "YOLO-World L", "role": "Fast engine — any word, about 1 s per image on CPU",
        "files": [("yolov8l-worldv2.pt", f"{GH}/v8.3.0/yolov8l-worldv2.pt", 94_224_632)],
        "needs": ["clip-b32"], "recommended": True,
    },
    "clip-b32": {
        "name": "CLIP ViT-B/32 text encoder", "role": "Turns your words into queries for YOLO-World",
        "files": [("clip/ViT-B-32.pt", CLIP_B32_URL, 353_976_522)],
        "recommended": True,
    },
    "owlv2": {
        "name": "OWLv2 (base, ensemble)",
        "role": "Accurate engine — unusual objects, aerial views, and find-by-example",
        "files": [(f"owlv2-base-patch16-ensemble/{f}", f"{HF_OWL}/{f}", size) for f, size in [
            ("config.json", 414), ("preprocessor_config.json", 425),
            ("tokenizer_config.json", 1100), ("special_tokens_map.json", 121),
            ("added_tokens.json", 67), ("vocab.json", 1_059_962), ("merges.txt", 524_619),
            ("model.safetensors", 619_918_824)]],
        "recommended": True,
    },
    "world-x": {
        "name": "YOLO-World X", "role": "Larger fast engine, used instead of L when present",
        "files": [("yolov8x-worldv2.pt", f"{GH}/v8.3.0/yolov8x-worldv2.pt", 146_355_704)],
        "needs": ["clip-b32"],
    },
    "sam2": {
        "name": "SAM 2.1 small", "role": "Polygon outlines from boxes — sharper than GrabCut",
        "files": [("sam2.1_s.pt", f"{GH}/v8.4.0/sam2.1_s.pt", 92_319_866)],
        "recommended": True,
    },
}

def path_of(rel: str) -> Path | None:
    return config.find_model(rel) or _legacy(rel)


def _legacy(rel: str) -> Path | None:
    """Weights the 1.4 layout kept next to run.py, or ultralytics' weights/."""
    bases = [config.ROOT, config.ROOT / "weights"]
    if not config.FROZEN:     # the packaged app's cwd is arbitrary; never trust it
        bases += [Path.cwd(), Path.cwd() / "weights"]
    for base in bases:
        if (base / rel).exists():
            return base / rel
    return None


def status() -> list[dict]:
    out = []
    for key, spec in CATALOG.items():
        present = [path_of(rel) is not None for rel, _, _ in spec["files"]]
        size = sum(s for _, _, s in spec["files"])
        out.append({"id": key, "name": spec["name"], "role": spec["role"],
                    "installed": all(present), "partial": any(present) and not all(present),
                    "bytes": size, "recommended": bool(spec.get("recommended")),
                    "needs": spec.get("needs", [])})
    return out


def _download(url: str, dest: Path, progress=None, check=None) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    have = part.stat().st_size if part.exists() else 0
    req = urllib.request.Request(url, headers={"User-Agent": "Tessera"})
    if have:
        req.add_header("Range", f"bytes={have}-")
    with urllib.request.urlopen(req, timeout=60) as resp:
        if have and resp.status != 206:                # server ignored the range
            have = 0
        total = have + int(resp.headers.get("Content-Length") or 0)
        mode = "ab" if have else "wb"
        with open(part, mode) as fh:
            done = have
            while True:
                if check:
                    check()
                chunk = resp.read(1 << 20)
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
    os.replace(part, dest)


def fetch(keys: list[str], progress=None, check=None) -> list[str]:
    """Download the given catalog entries (and what they need). Returns files fetched."""
    wanted, seen = [], set()

    def add(k):
        if k in seen or k not in CATALOG:
            return
        seen.add(k)
        for dep in CATALOG[k].get("needs", []):
            add(dep)
        wanted.append(k)

    for k in keys:
        add(k)
    got = []
    for k in wanted:
        for rel, url, _size in CATALOG[k]["files"]:
            if path_of(rel):
                continue
            dest = config.MODELS_DIR / rel
            for attempt in range(6):
                try:
                    _download(url, dest, (lambda d, t, rel=rel: progress(rel, d, t))
                              if progress else None, check)
                    got.append(rel)
                    break
                except Exception:                    # noqa: BLE001
                    if attempt == 5:
                        raise
                    time.sleep(3 * (attempt + 1))
    return got


def start_fetch_job(keys: list[str]):
    from core import jobs
    names = ", ".join(CATALOG[k]["name"] for k in keys if k in CATALOG)
    total = sum(1 for k in keys if k in CATALOG)

    def worker(job):
        state = {"last": 0.0}

        def progress(rel, done, total_bytes):
            now = time.time()
            if now - state["last"] > 0.5:
                state["last"] = now
                pct = f"{100 * done / total_bytes:.0f}%" if total_bytes else f"{done >> 20} MB"
                job.note(f"Downloading {rel} — {pct}")
        files = fetch(keys, progress, job.check)
        for _ in keys:
            job.step("done")
        return {"files": files}

    return jobs.start("models", f"Downloading {names}", max(1, total), worker)


if __name__ == "__main__":       # python -m core.models fetch owlv2 world-l
    args = sys.argv[1:]
    if not args or args[0] == "status":
        for row in status():
            print(f"{'✓' if row['installed'] else ' '} {row['id']:10s} {row['name']}")
    elif args[0] == "fetch":
        keys = args[1:] or [k for k, v in CATALOG.items() if v.get("recommended")]

        def show(rel, d, t):
            print(f"\r{rel}: {d >> 20}/{t >> 20} MB", end="", flush=True)
        print("\n".join(fetch(keys, show)) or "nothing to fetch")
