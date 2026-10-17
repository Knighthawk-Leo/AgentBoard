"""Provider-agnostic chat client.

``openai``: any OpenAI-compatible endpoint (self-hosted Qwen on vLLM by default; also works with
Claude via an OpenAI-compatible gateway, OpenAI, Ollama, TGI...). ``mock``: no model; callers fall
back to deterministic heuristics so the whole stack runs without a GPU.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field

import httpx

from agentboard.config import Settings

log = logging.getLogger(__name__)

_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


class LLMUnavailable(RuntimeError):
    pass


class LLMBadRequest(LLMUnavailable):
    """The server is up but rejected this request (e.g. context too long). Callers fall back; no cooldown."""


def estimate_tokens(messages: list[dict]) -> int:
    """Conservative token estimate (~3 chars/token for mixed English/JSON) plus per-message overhead."""
    return sum(len(str(m.get("content") or "")) for m in messages) // 3 + 8 * len(messages)


@dataclass
class ChatResult:
    text: str
    tokens_in: int = 0
    tokens_out: int = 0
    raw: dict = field(default_factory=dict)


def parse_json_lenient(text: str) -> dict | None:
    """Parse the first JSON object in a model reply (handles fences, think blocks, trailing commas)."""
    if not text:
        return None
    t = _THINK_RE.sub("", text).strip()
    t = _FENCE_RE.sub("", t).strip()
    try:
        obj = json.loads(t)
        return obj if isinstance(obj, dict) else {"items": obj}
    except json.JSONDecodeError:
        pass
    start = t.find("{")
    while start != -1:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(t)):
            ch = t[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            elif ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    chunk = re.sub(r",\s*([}\]])", r"\1", t[start : i + 1])
                    try:
                        obj = json.loads(chunk)
                        if isinstance(obj, dict):
                            return obj
                    except json.JSONDecodeError:
                        break
                    break
        start = t.find("{", start + 1)
    return None


class LLM:
    provider = "base"
    context_len = 8192

    @property
    def available(self) -> bool:
        return False

    async def chat(self, messages: list[dict], **kw) -> ChatResult:  # pragma: no cover - interface
        raise LLMUnavailable("no LLM configured")

    async def chat_json(self, messages: list[dict], **kw) -> tuple[dict | None, ChatResult]:
        res = await self.chat(messages, json_mode=True, **kw)
        return parse_json_lenient(res.text), res

    async def health(self) -> dict:
        return {"provider": self.provider, "ok": self.available}

    async def close(self) -> None:
        return None


class MockLLM(LLM):
    provider = "mock"


class OpenAICompatLLM(LLM):
    provider = "openai"

    def __init__(self, settings: Settings):
        self.settings = settings
        self.model = settings.llm_model
        self._sem = asyncio.Semaphore(settings.llm_max_concurrency)
        self._http = httpx.AsyncClient(
            base_url=settings.llm_base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {settings.llm_api_key}"},
            timeout=httpx.Timeout(settings.llm_timeout_s, connect=10),
        )
        self._json_mode_ok = settings.llm_json_mode
        self._thinking_kw_ok = settings.llm_disable_thinking
        self._healthy: bool | None = None
        self._failed_at = 0.0
        self.context_len = settings.llm_context_tokens  # refined from the server's max_model_len

    @property
    def available(self) -> bool:
        # After a failure, callers use their fallbacks; retry the endpoint optimistically once a minute.
        return self._healthy is not False or time.monotonic() - self._failed_at > 60

    def _mark_down(self) -> None:
        self._healthy = False
        self._failed_at = time.monotonic()

    async def chat(
        self,
        messages: list[dict],
        *,
        json_mode: bool = False,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> ChatResult:
        max_tokens = max_tokens or self.settings.llm_max_tokens
        prompt = estimate_tokens(messages)
        room = self.context_len - prompt - 64
        if room < 96:
            raise LLMBadRequest(f"prompt (~{prompt} tokens) does not fit the {self.context_len}-token context")
        body: dict = {
            "model": self.model,
            "messages": messages,
            "temperature": self.settings.llm_temperature if temperature is None else temperature,
            "max_tokens": min(max_tokens, room),
        }
        if json_mode and self._json_mode_ok:
            body["response_format"] = {"type": "json_object"}
        if self._thinking_kw_ok:
            body["chat_template_kwargs"] = {"enable_thinking": False}
        body.update(self.settings.extra_body)

        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                async with self._sem:
                    resp = await self._http.post("/chat/completions", json=body)
                if resp.status_code == 400:
                    err = resp.text.lower()
                    # Server rejected an optional extension: drop it once and remember.
                    if "response_format" in body and ("response_format" in err or "guided" in err or "json" in err):
                        self._json_mode_ok = False
                        body.pop("response_format")
                        continue
                    if "chat_template_kwargs" in body and ("chat_template" in err or "enable_thinking" in err):
                        self._thinking_kw_ok = False
                        body.pop("chat_template_kwargs")
                        continue
                    raise LLMBadRequest(f"LLM rejected the request: {resp.text[:300]}")
                if resp.status_code >= 500 or resp.status_code == 429:
                    raise httpx.HTTPStatusError("server error", request=resp.request, response=resp)
                resp.raise_for_status()
                data = resp.json()
                msg = data["choices"][0]["message"]
                text = _THINK_RE.sub("", msg.get("content") or "").strip()
                usage = data.get("usage") or {}
                self._healthy = True
                return ChatResult(
                    text=text,
                    tokens_in=int(usage.get("prompt_tokens") or 0),
                    tokens_out=int(usage.get("completion_tokens") or 0),
                    raw=data,
                )
            except (httpx.TransportError, httpx.HTTPStatusError) as exc:
                last_exc = exc
                if isinstance(exc, httpx.TimeoutException) and attempt >= 1:
                    break  # a slow model: don't stack up several full-length timeouts
                await asyncio.sleep(1.5 * (attempt + 1))
        self._mark_down()
        raise LLMUnavailable(f"LLM request failed: {last_exc}")

    async def health(self) -> dict:
        try:
            resp = await self._http.get("/models", timeout=5)
            resp.raise_for_status()
            data = resp.json().get("data", [])
            models = [m.get("id") for m in data]
            for m in data:
                if m.get("id") == self.model and m.get("max_model_len"):
                    self.context_len = int(m["max_model_len"])
            self._healthy = True
            return {
                "provider": self.provider,
                "ok": self.model in models,
                "model": self.model,
                "served": models,
                "context_len": self.context_len,
                **({} if self.model in models else {"error": f"model {self.model} is not served by this endpoint"}),
            }
        except Exception as exc:  # noqa: BLE001
            self._mark_down()
            return {"provider": self.provider, "ok": False, "model": self.model, "error": str(exc)[:200]}

    async def close(self) -> None:
        await self._http.aclose()


def make_llm(settings: Settings) -> LLM:
    if settings.llm_provider == "mock":
        return MockLLM()
    return OpenAICompatLLM(settings)
