"""
The assistant.

Two modes:

  guide  — answers questions about using the annotator. Sees no code, no data.
  build  — reads the app's own source and proposes a change to a variant.

Build mode runs a short read loop: the model may ask for up to four files at a
time, up to three rounds, before it must either propose a change or say
something. Every file it asks for goes through policy.assert_readable, so the
loop cannot be talked into reading data/ or a key file.

Everything leaving this process is scrubbed by redact.scrub first.
"""

from __future__ import annotations

import json
import re

import config
from core import store
from llm import policy, prompts, providers, redact, sandbox

READ_ROUNDS = 3
READ_FILES_PER_ROUND = 4

_READ_BLOCK = re.compile(r"```tessera-read\s*(.*?)```", re.S)
_CHANGE_BLOCK = re.compile(r"```tessera-change\s*(.*?)```", re.S)


class AgentError(RuntimeError):
    pass


def _settings():
    settings = store.load_settings()
    return settings["llm"]


def _model_config():
    llm = _settings()
    provider = llm.get("provider") or config.LLM_DEFAULT_PROVIDER
    model = llm.get("model") or config.LLM_PROVIDERS[provider]["models"][0]
    return provider, model, llm


def _outbound(messages: list[dict], share_paths: bool) -> list[dict]:
    if not config.LLM_SECURITY["redact_outbound"]:
        return messages
    return [{"role": m["role"], "content": redact.scrub(str(m.get("content", "")), share_paths)}
            for m in messages]


def _strip_change_blocks(text: str) -> str:
    text = _CHANGE_BLOCK.sub("", text)
    return _READ_BLOCK.sub("", text).strip()


def _parse_change(text: str) -> dict | None:
    match = _CHANGE_BLOCK.search(text)
    if not match:
        return None
    try:
        change = json.loads(match.group(1).strip())
    except json.JSONDecodeError as exc:
        raise AgentError(f"The assistant produced a change block that isn't valid JSON: {exc.msg}")
    if not isinstance(change.get("files"), list):
        raise AgentError("The change block had no file list.")
    return change


def _parse_reads(text: str) -> list[str]:
    match = _READ_BLOCK.search(text)
    if not match:
        return []
    try:
        paths = json.loads(match.group(1).strip())
    except json.JSONDecodeError:
        return []
    return [str(p) for p in paths][:READ_FILES_PER_ROUND] if isinstance(paths, list) else []


def _read_files(paths: list[str]) -> tuple[dict[str, str], list[str]]:
    """Reads what policy allows. Refusals come back as messages, not exceptions."""
    files, refused = {}, []
    for rel in paths:
        try:
            path = policy.assert_readable(rel)
            body = path.read_text(encoding="utf-8", errors="replace")
            if len(body) > 120_000:
                body = body[:120_000] + "\n… (file truncated for length)"
            files[rel] = body
        except (policy.PolicyError, OSError) as exc:
            refused.append(f"{rel}: {exc}")
    return files, refused


def guide(history: list[dict], message: str) -> dict:
    provider, model, llm = _model_config()
    turns = history[-config.LLM_HISTORY_TURNS:] + [{"role": "user", "content": message}]
    text = providers.complete(
        provider, model, prompts.GUIDE,
        _outbound(turns, llm.get("share_file_paths", False)),
        temperature=0.4)
    return {"mode": "guide", "reply": text.strip(), "change": None}


def build(history: list[dict], message: str, variant_id: str | None) -> dict:
    """
    Returns a staged proposal. Nothing is written to disk here — the change is
    validated and handed back so the user can read the diff and decide.
    """
    provider, model, llm = _model_config()
    share_paths = llm.get("share_file_paths", False)
    tree = policy.readable_tree()

    collected: dict[str, str] = {}
    notes: list[str] = []
    turns = [{"role": m["role"], "content": m["content"]}
             for m in history[-config.LLM_HISTORY_TURNS:]]
    turns.append({"role": "user", "content": message})

    reply = ""
    for _ in range(READ_ROUNDS + 1):
        context = prompts.build_context(collected, tree, variant_id)
        system = prompts.BUILD + "\n\n" + context
        reply = providers.complete(
            provider, model, system, _outbound(turns, share_paths), temperature=0.15)

        wanted = _parse_reads(reply)
        if not wanted or _CHANGE_BLOCK.search(reply):
            break
        new_files, refused = _read_files([p for p in wanted if p not in collected])
        collected.update(new_files)
        notes.extend(refused)
        turns.append({"role": "assistant", "content": reply})
        follow = "Here are the files. Continue."
        if refused:
            follow += " These were refused by the security policy: " + "; ".join(refused)
        turns.append({"role": "user", "content": follow})
    else:
        notes.append("The assistant kept asking for files, so the read loop was cut short.")

    change = _parse_change(reply)
    result = {
        "mode": "build",
        "reply": _strip_change_blocks(reply) or "Here is the change.",
        "change": None,
        "read": sorted(collected),
        "notes": notes,
    }
    if change:
        check = sandbox.validate_change(change)
        result["change"] = {
            "summary": change.get("summary", "Untitled change"),
            "notes": change.get("notes", ""),
            "files": check["files"],
            "ok": check["ok"],
            "problems": check["problems"],
            "touches_python": check["touches_python"],
            "raw": change,
        }
    return result


def chat(mode: str, history: list[dict], message: str, variant_id: str | None = None) -> dict:
    if not config.LLM_ENABLED:
        raise AgentError("The assistant is switched off in config.py.")
    message = (message or "").strip()
    if not message:
        raise AgentError("Type something first.")
    if len(message) > 20_000:
        raise AgentError("That message is too long. Trim it and try again.")
    return build(history, message, variant_id) if mode == "build" else guide(history, message)
