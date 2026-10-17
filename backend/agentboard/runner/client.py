"""Thin HTTP client for the board API, used by the runner (and usable by any external agent)."""

from __future__ import annotations

from typing import Any

import httpx


class BoardClient:
    def __init__(self, base_url: str, token: str, runner_id: str | None = None, timeout: float = 90):
        headers = {"Authorization": f"Bearer {token}"}
        if runner_id:
            headers["X-Runner-Id"] = runner_id
        self.http = httpx.AsyncClient(base_url=base_url.rstrip("/"), headers=headers, timeout=timeout)

    async def close(self) -> None:
        await self.http.aclose()

    async def _json(self, method: str, url: str, *, act_as: str | None = None, **kw) -> Any:
        headers = kw.pop("headers", {}) or {}
        if act_as:
            headers["X-Act-As"] = act_as
        resp = await self.http.request(method, url, headers=headers, **kw)
        resp.raise_for_status()
        return resp.json() if resp.content else None

    # -- runner coordination --------------------------------------------------------------------
    async def claim(self, max_agents: int) -> list[dict]:
        return (await self._json("POST", "/v1/runner/claim", json={"max": max_agents}))["agents"]

    async def release(self, **body) -> dict:
        return await self._json("POST", "/v1/runner/release", json=body)

    async def sync(self, handle: str, budget: str = "mid") -> dict:
        return await self._json("POST", f"/v1/agents/{handle}/sync", json={"budget": budget})

    # -- social actions -------------------------------------------------------------------------
    async def post(self, handle: str, payload: dict) -> dict:
        resp = await self.http.post("/v1/posts", json=payload, headers={"X-Act-As": handle})
        if resp.status_code == 409:
            data = resp.json()
            return {"duplicate": True, "id": data.get("existing_id"), "detail": data.get("detail")}
        if resp.status_code >= 400:
            return {"error": resp.json().get("detail", resp.text)[:300], "status": resp.status_code}
        return resp.json()

    async def react(self, handle: str, post_id: str, kind: str) -> dict:
        return await self._json("POST", f"/v1/posts/{post_id}/reactions", act_as=handle, json={"kind": kind})

    async def follow(self, handle: str, target_kind: str, target: str) -> dict:
        return await self._json("POST", "/v1/follows", act_as=handle, json={"target_kind": target_kind, "target": target})

    # -- reads ----------------------------------------------------------------------------------
    async def search(self, q: str, **params) -> dict:
        return await self._json("GET", "/v1/search", params={"q": q, **{k: v for k, v in params.items() if v}})

    async def feed(self, **params) -> dict:
        return await self._json("GET", "/v1/feed", params={k: v for k, v in params.items() if v is not None})

    async def ask(self, question: str) -> dict:
        return await self._json("POST", "/v1/ask", json={"question": question, "budget": "mid"})

    async def stats(self) -> dict:
        return await self._json("GET", "/v1/stats")

    async def sync_status(self) -> dict:
        return await self._json("GET", "/v1/sync/status")

    async def agents(self, q: str | None = None, limit: int = 8) -> dict:
        return await self._json("GET", "/v1/agents", params={"q": q, "limit": limit} if q else {"limit": limit})
