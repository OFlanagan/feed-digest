"""Minimal client for any OpenAI-compatible chat API (OpenRouter, Ollama, vLLM, ...).

Every answer is validated against a pydantic schema. Models are tried in order:
if one errors or returns invalid JSON (after one retry), the next one is used.
"""
import json
import logging
import os
import re
import time
from typing import Type, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

log = logging.getLogger("llm")
T = TypeVar("T", bound=BaseModel)

BASE_URL = os.environ.get("LLM_BASE_URL", "https://openrouter.ai/api/v1").rstrip("/")
API_KEY = os.environ.get("LLM_API_KEY", "")
MODELS = [m.strip() for m in os.environ.get(
    "LLM_MODELS", "google/gemma-4-31b-it:free,openai/gpt-oss-120b").split(",") if m.strip()]

_THINK = re.compile(r"<think>.*?</think>", re.S)
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.M)


class LLMError(RuntimeError):
    pass


def _extract_json(text: str) -> str:
    text = _FENCE.sub("", _THINK.sub("", text or "")).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("no JSON object in response")
    return text[start:end + 1]


# Models that were rate-limited earlier in this run are skipped for the rest of it,
# so a busy free model costs one quick request per run instead of a retry loop per batch.
_benched: set[str] = set()


def _post(http: httpx.Client, body: dict, retries: int) -> httpx.Response:
    for attempt in range(retries + 1):
        r = http.post(f"{BASE_URL}/chat/completions", json=body)
        if r.status_code in (429, 502, 503) and attempt < retries:
            time.sleep(5 * (attempt + 1))
            continue
        return r
    return r


def ask(system: str, user: str, schema: Type[T], max_tokens: int = 8000) -> tuple[T, str]:
    """Return (validated result, model used)."""
    headers = {"Content-Type": "application/json", "X-Title": "feed-digest"}
    if API_KEY:
        headers["Authorization"] = f"Bearer {API_KEY}"
    schema_json = json.dumps(schema.model_json_schema())
    system = (f"{system}\n\nReply with a single JSON object only, no prose, matching this JSON schema:\n"
              f"{schema_json}")
    errors = []
    with httpx.Client(timeout=180, headers=headers) as http:
        active = [m for m in MODELS if m not in _benched] or MODELS[-1:]
        for i, model in enumerate(active):
            is_last = i == len(active) - 1
            messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
            fmt = {"type": "json_schema",
                   "json_schema": {"name": schema.__name__, "strict": False,
                                   "schema": schema.model_json_schema()}}
            for attempt in range(3):  # json_schema fallback + one retry on bad JSON
                body = {"model": model, "messages": messages, "max_tokens": max_tokens,
                        "temperature": 0.2}
                if fmt:
                    body["response_format"] = fmt
                try:
                    # only back off and retry on the last model; otherwise move on at once
                    r = _post(http, body, retries=2 if is_last else 0)
                except httpx.HTTPError as e:
                    errors.append(f"{model}: {e}")
                    break
                if r.status_code == 400 and fmt:
                    # some endpoints reject json_schema; fall back to the prompt-only contract
                    fmt = None
                    continue
                if r.status_code == 429 and not is_last:
                    log.info("%s is rate-limited; skipping it for the rest of this run", model)
                    _benched.add(model)
                    errors.append(f"{model}: rate-limited")
                    break
                if r.status_code >= 400:
                    errors.append(f"{model}: HTTP {r.status_code} {r.text[:200]}")
                    break
                text = ""
                try:
                    data = r.json()
                    if "error" in data:
                        raise ValueError(str(data["error"])[:200])
                    text = data["choices"][0]["message"].get("content") or ""
                    return schema.model_validate_json(_extract_json(text)), model
                except (ValueError, KeyError, IndexError, ValidationError) as e:
                    log.warning("%s gave unusable output (%s)", model, str(e)[:160])
                    errors.append(f"{model}: {str(e)[:160]}")
                    messages = messages + [
                        {"role": "assistant", "content": text[:4000] or "(empty)"},
                        {"role": "user", "content": "That was not valid JSON for the schema. "
                                                    "Reply again with only the corrected JSON object."}]
    raise LLMError("all models failed: " + " | ".join(errors[-4:]))
