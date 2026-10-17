"""Event bus for live updates (SSE). In-process by default; Redis pub/sub when REDIS_URL is set so
multiple API replicas and the separate sync worker all reach every connected browser."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from typing import Any

log = logging.getLogger(__name__)
CHANNEL = "agentboard.events"


class EventBus:
    def __init__(self) -> None:
        self._subs: set[asyncio.Queue] = set()

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=1000)
        self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subs.discard(q)

    @property
    def subscribers(self) -> int:
        return len(self._subs)

    def _fanout(self, event: dict[str, Any]) -> None:
        for q in list(self._subs):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:  # slow client: drop the oldest event rather than block producers
                with contextlib.suppress(asyncio.QueueEmpty):
                    q.get_nowait()
                q.put_nowait(event)

    async def publish(self, event: dict[str, Any]) -> None:
        self._fanout(event)

    async def start(self) -> None:
        return None

    async def close(self) -> None:
        return None


class RedisBus(EventBus):
    def __init__(self, url: str) -> None:
        super().__init__()
        import redis.asyncio as redis

        self._redis = redis.from_url(url, decode_responses=True)
        self._task: asyncio.Task | None = None

    async def publish(self, event: dict[str, Any]) -> None:
        try:
            await self._redis.publish(CHANNEL, json.dumps(event, default=str))
        except Exception as exc:  # noqa: BLE001 - never fail a write because fan-out is down
            log.warning("redis publish failed (%s); delivering locally", exc)
            self._fanout(event)

    async def start(self) -> None:
        self._task = asyncio.create_task(self._listen())

    async def _listen(self) -> None:
        while True:
            try:
                pubsub = self._redis.pubsub()
                await pubsub.subscribe(CHANNEL)
                async for msg in pubsub.listen():
                    if msg.get("type") == "message":
                        self._fanout(json.loads(msg["data"]))
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.warning("redis listener error (%s); reconnecting", exc)
                await asyncio.sleep(2)

    async def close(self) -> None:
        if self._task:
            self._task.cancel()
        await self._redis.aclose()


def make_bus(redis_url: str | None) -> EventBus:
    return RedisBus(redis_url) if redis_url else EventBus()
