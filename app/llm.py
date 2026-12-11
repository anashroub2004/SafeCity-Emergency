"""LLM client used by the agents.

Supports any OpenAI-compatible chat API (OpenAI, Google Gemini, Groq, OpenRouter, local Ollama)
and the Anthropic Messages API. The LLM only *suggests* (classification, risk reasoning, warning text);
deterministic rules validate every answer, and humans approve every action. If the LLM is not
configured or fails, agents fall back to rules so the module keeps working.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any

import httpx

from .config import Settings

log = logging.getLogger("emergency.llm")

DEFAULT_BASE = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com/v1",
}


def extract_json(text: str) -> dict | None:
    """Pull the first JSON object out of a model reply (handles ```json fences)."""
    if not text:
        return None
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    candidate = fenced.group(1) if fenced else text[text.find("{"): text.rfind("}") + 1]
    try:
        data = json.loads(candidate)
        return data if isinstance(data, dict) else None
    except (json.JSONDecodeError, ValueError):
        return None


GEMINI_DEFAULT_FALLBACKS = ["gemini-3.5-flash-lite", "gemini-3.8-flash"]
RETRY_STATUS = {429, 500, 502, 503, 504}
COOLDOWN_S = 300  # skip a model for 5 minutes after it was busy or timed out


class LLMClient:
    def __init__(self, settings: Settings):
        self.s = settings
        self.calls = 0
        self.failures = 0
        self.last_error: str | None = None
        self.last_latency_ms: int | None = None
        self.last_model: str | None = None
        self._cooldown: dict[str, float] = {}

    def models(self) -> list[str]:
        """Main model first, then fallbacks; models in cooldown go last."""
        extra = [m.strip() for m in self.s.llm_fallback_models.split(",") if m.strip()]
        if not extra and "generativelanguage.googleapis.com" in (self.s.llm_base_url or ""):
            extra = GEMINI_DEFAULT_FALLBACKS
        ordered = list(dict.fromkeys([self.s.llm_model, *extra]))
        now = time.monotonic()
        return sorted(ordered, key=lambda m: self._cooldown.get(m, 0) > now)

    @property
    def enabled(self) -> bool:
        return self.s.llm_enabled

    def status(self) -> dict:
        return {
            "enabled": self.enabled,
            "provider": self.s.llm_provider if self.enabled else "none (rule-based fallback)",
            "model": self.s.llm_model if self.enabled else None,
            "calls": self.calls,
            "failures": self.failures,
            "last_error": self.last_error,
            "last_latency_ms": self.last_latency_ms,
            "last_model": self.last_model,
        }

    async def ask_json(self, system: str, user: str, max_tokens: int = 2000) -> dict | None:
        """Ask for a JSON object. Returns None when disabled or on any error (caller falls back to rules)."""
        if not self.enabled:
            return None
        self.calls += 1
        started = time.perf_counter()
        errors = []
        try:
            for model in self.models():
                for attempt in range(2):  # one quick retry per model for busy / temporary errors
                    try:
                        if self.s.llm_provider == "anthropic":
                            text = await self._anthropic(system, user, max_tokens, model)
                        else:
                            text = await self._openai(system, user, max_tokens, model)
                        data = extract_json(text)
                        if data is None:
                            raise ValueError("model reply was not a JSON object")
                        self.last_error = None
                        self.last_model = model
                        return data
                    except httpx.HTTPStatusError as exc:
                        code = exc.response.status_code
                        errors.append(f"{model}: HTTP {code}")
                        if code not in RETRY_STATUS:
                            raise  # 400/401/403: wrong key, model or request - retrying will not help
                        if attempt == 0:
                            await asyncio.sleep(1.5)
                            continue
                    except (httpx.TimeoutException, httpx.TransportError) as exc:
                        errors.append(f"{model}: {type(exc).__name__}")
                    except ValueError as exc:
                        errors.append(f"{model}: {exc}")
                    break
                self._cooldown[model] = time.monotonic() + COOLDOWN_S
            raise RuntimeError("all models failed (" + "; ".join(errors) + ")")
        except Exception as exc:  # network, auth, quota, bad JSON
            self.failures += 1
            self.last_error = f"{type(exc).__name__}: {str(exc)[:240]}"
            log.warning("LLM call failed, using rules: %s", self.last_error)
            return None
        finally:
            self.last_latency_ms = int((time.perf_counter() - started) * 1000)

    async def _openai(self, system: str, user: str, max_tokens: int, model: str) -> str:
        base = self.s.llm_base_url or DEFAULT_BASE["openai"]
        headers = {"Content-Type": "application/json"}
        if self.s.llm_api_key:
            headers["Authorization"] = f"Bearer {self.s.llm_api_key}"
        body: dict[str, Any] = {
            "model": model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": 0.2,
            "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},
        }
        if self.s.llm_reasoning_effort:  # thinking models spend tokens on reasoning; keep it short
            body["reasoning_effort"] = self.s.llm_reasoning_effort
        async with httpx.AsyncClient(timeout=self.s.llm_timeout_s) as client:
            r = await client.post(f"{base}/chat/completions", headers=headers, json=body)
            for optional in ("response_format", "reasoning_effort"):
                if r.status_code == 400 and optional in r.text and optional in body:
                    body.pop(optional)  # some compatible servers do not support this option
                    r = await client.post(f"{base}/chat/completions", headers=headers, json=body)
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"]

    async def _anthropic(self, system: str, user: str, max_tokens: int, model: str) -> str:
        base = self.s.llm_base_url or DEFAULT_BASE["anthropic"]
        headers = {
            "x-api-key": self.s.llm_api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        body = {
            "model": model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        async with httpx.AsyncClient(timeout=self.s.llm_timeout_s) as client:
            r = await client.post(f"{base}/messages", headers=headers, json=body)
            r.raise_for_status()
            return "".join(part.get("text", "") for part in r.json().get("content", []))
