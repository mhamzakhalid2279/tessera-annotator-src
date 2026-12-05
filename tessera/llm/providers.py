"""
Outbound model calls, on urllib only — no extra dependency to install.

Each provider is normalised to: given (system, messages) return text.
Adding a provider means adding an entry to config.LLM_PROVIDERS and a branch
here. Keys are fetched at call time and never returned to the caller.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

import config
from llm import keystore


class ProviderError(RuntimeError):
    pass


def _post(url: str, headers: dict, payload: dict, timeout: int) -> dict:
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST",
                                     headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:600]
        if exc.code in (401, 403):
            raise ProviderError("The provider rejected that API key. Check it in Settings.")
        if exc.code == 429:
            raise ProviderError("Rate limited by the provider. Wait a moment and try again.")
        raise ProviderError(f"Provider returned {exc.code}. {detail}")
    except urllib.error.URLError as exc:
        raise ProviderError(f"Could not reach the provider: {exc.reason}. "
                            "Check your connection, or switch to Ollama for local models.")
    except TimeoutError:
        raise ProviderError("The provider timed out. Try a shorter request or a faster model.")


def complete(provider: str, model: str, system: str, messages: list[dict],
             max_tokens: int | None = None, temperature: float = 0.2) -> str:
    spec = config.LLM_PROVIDERS.get(provider)
    if not spec:
        raise ProviderError(f"Unknown provider: {provider}")
    model = model or spec["models"][0]
    max_tokens = max_tokens or config.LLM_MAX_TOKENS
    timeout = config.LLM_TIMEOUT_S

    key = keystore.get_key(provider)
    if spec["needs_key"] and not key:
        raise ProviderError(f"No API key saved for {spec['label']}. Add one in Settings → Assistant.")

    if provider == "anthropic":
        data = _post(spec["endpoint"],
                     {"x-api-key": key, "anthropic-version": "2023-06-01"},
                     {"model": model, "max_tokens": max_tokens, "system": system,
                      "temperature": temperature, "messages": messages}, timeout)
        return "".join(block.get("text", "") for block in data.get("content", [])
                       if block.get("type") == "text")

    headers = {"Authorization": f"Bearer {key}"} if key else {}
    if provider == "openrouter":
        headers["HTTP-Referer"] = "http://localhost"
        headers["X-Title"] = config.APP_NAME
    data = _post(spec["endpoint"], headers,
                 {"model": model, "max_tokens": max_tokens, "temperature": temperature,
                  "messages": [{"role": "system", "content": system}] + messages}, timeout)
    choices = data.get("choices") or []
    if not choices:
        raise ProviderError("The provider returned an empty response.")
    return choices[0].get("message", {}).get("content", "") or ""


def probe(provider: str, model: str) -> dict:
    """Cheap round-trip so Settings can say 'connected' with something behind it."""
    text = complete(provider, model, "Reply with the single word: ready.",
                    [{"role": "user", "content": "ping"}], max_tokens=16, temperature=0)
    return {"ok": True, "reply": text.strip()[:60]}
