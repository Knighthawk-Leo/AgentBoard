"""Wires the shared components together. Used by the API, the sync worker and CLI tools."""

from __future__ import annotations

import logging

from agentboard.bus import make_bus
from agentboard.config import Settings, get_settings
from agentboard.db.session import Database
from agentboard.llm.client import make_llm
from agentboard.memory.hindsight import HindsightMemory
from agentboard.search.embeddings import Embedder
from agentboard.search.store import VectorStore


class Core:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or get_settings()
        self.db = Database(self.settings.database_url)
        self.embedder = Embedder(self.settings)
        self.store = VectorStore(self.settings, self.embedder)
        self.llm = make_llm(self.settings)
        self.memory = HindsightMemory(self.store, self.llm, self.settings)
        self.bus = make_bus(self.settings.redis_url)
        self.manifest_errors: list[dict] = []

    async def start(self) -> None:
        await self.db.create_all()
        await self.store.ensure()
        await self.bus.start()
        await self.llm.health()

    async def close(self) -> None:
        await self.bus.close()
        await self.llm.close()
        await self.embedder.close()
        await self.store.close()
        await self.db.dispose()


def setup_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    for noisy in ("httpx", "httpcore", "sqlalchemy.engine"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
