"""
The security boundary between the assistant and everything else.

Two rules do the heavy lifting:

  1. READ is allow-listed by glob and then deny-listed. The deny list wins.
     The assistant can see the default annotator's own source and its own
     variants. It cannot see data/, llm/, keys, logs, or your annotations.

  2. WRITE is confined to variants/ by real-path containment, checked after
     symlink resolution. There is no code path that lets a model write into
     core/. Promoting a variant into core/ is a separate, human-initiated
     action that takes a timestamped backup first.

These limits live in config.LLM_SECURITY and are read from disk, not from the
conversation. No message from a user or a model can widen them.
"""

from __future__ import annotations

import fnmatch
from pathlib import Path

import config

SEC = config.LLM_SECURITY


class PolicyError(PermissionError):
    """Raised when the assistant reaches somewhere it is not allowed to go."""


def _variants() -> Path:
    return config.VARIANTS_DIR.resolve()


def _rel(path: Path) -> str:
    """App-relative name. variants/ may live outside ROOT (packaged app), but is
    always named variants/... so the glob rules read the same either way."""
    path = path.resolve()
    try:
        rest = path.relative_to(_variants()).as_posix()
        return "variants" if rest == "." else f"variants/{rest}"
    except ValueError:
        return path.relative_to(config.ROOT.resolve()).as_posix()


def _matches(rel: str, patterns: list[str]) -> bool:
    for pattern in patterns:
        if fnmatch.fnmatch(rel, pattern):
            return True
        # make "core/web/**/*.js" also cover "core/web/js/app.js"
        if "**/" in pattern and fnmatch.fnmatch(rel, pattern.replace("**/", "")):
            return True
    return False


def resolve_inside_root(candidate: str | Path) -> Path:
    cand = Path(candidate)
    if cand.is_absolute():
        path = cand.resolve()
    elif cand.parts and cand.parts[0] == "variants":
        path = (_variants().joinpath(*cand.parts[1:])).resolve()
    else:
        path = (config.ROOT / cand).resolve()
    for base in (config.ROOT.resolve(), _variants()):
        try:
            path.relative_to(base)       # real containment, not a string prefix
            return path
        except ValueError:
            continue
    raise PolicyError(f"Path is outside the app folder: {candidate}")


def can_read(candidate: str | Path) -> bool:
    try:
        rel = _rel(resolve_inside_root(candidate))
    except (PolicyError, ValueError):
        return False
    if _matches(rel, SEC["read_deny"]):
        return False
    return _matches(rel, SEC["read_allow"])


def assert_readable(candidate: str | Path) -> Path:
    path = resolve_inside_root(candidate)
    if not can_read(path):
        raise PolicyError(f"The assistant is not allowed to read {candidate}.")
    return path


def write_root() -> Path:
    root = _variants()
    root.mkdir(parents=True, exist_ok=True)
    return root


def assert_writable(candidate: str | Path, base: str | Path | None = None) -> Path:
    """
    Only paths that really live inside a variant come back from here.

    `base` is the specific variant folder. Containment is checked against it
    after symlink resolution, so a path cannot climb into a sibling variant,
    and never into core/ or data/ whatever it looks like on the way in.
    """
    root = write_root()
    base = Path(base).resolve() if base else root
    try:
        base.relative_to(root)
    except ValueError:
        raise PolicyError(f"Write base is outside {SEC['write_root']}/: {base}")

    path = Path(candidate)
    if path.is_absolute():
        raise PolicyError(f"Absolute paths are not allowed in a variant: {candidate}")
    path = (base / path).resolve()
    try:
        path.relative_to(base)
    except ValueError:
        raise PolicyError(
            f"The assistant may only write inside {SEC['write_root']}/ — refused {candidate}.")
    if path.name.startswith("."):
        raise PolicyError("Hidden files are not allowed in a variant.")
    if path.suffix.lower() not in {".py", ".js", ".css", ".html", ".json", ".md", ".txt"}:
        raise PolicyError(f"File type not allowed in a variant: {path.suffix or '(none)'}")
    return path


def readable_tree() -> list[str]:
    """Every file the assistant is permitted to see, for its file picker."""
    out = set()
    # only the places the allow-list can ever match; the packaged app's ROOT
    # also holds the whole Python runtime, which is never readable anyway
    roots = [config.ROOT / "core", config.ROOT / "config.py", _variants()]
    for base in roots:
        paths = [base] if base.is_file() else (base.rglob("*") if base.exists() else [])
        for path in paths:
            if path.is_file() and can_read(path):
                try:
                    out.add(_rel(path))
                except ValueError:
                    continue
    return sorted(out)


def describe() -> dict:
    """Rendered verbatim in Settings so the limits are inspectable, not implied."""
    return {
        "read_allow": SEC["read_allow"],
        "read_deny": SEC["read_deny"],
        "write_root": SEC["write_root"] + "/",
        "share_annotation_data": SEC["share_annotation_data"],
        "share_file_paths": SEC["share_file_paths"],
        "allow_python_variants": SEC["allow_python_variants"],
        "python_variants_require_restart": SEC["python_variants_require_restart"],
        "max_files_per_change": SEC["max_files_per_change"],
        "readable_files": len(readable_tree()),
    }
