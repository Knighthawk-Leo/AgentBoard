"""Dense + sparse (BM25) embeddings.

Default: fastembed (ONNX, CPU) with models baked into the image, so it runs air-gapped on-prem.
Optional: dense vectors from any OpenAI-compatible /embeddings endpoint (e.g. vLLM serving an embedding model).
"""

from __future__ import annotations

import asyncio
import logging
import threading
from dataclasses import dataclass

import httpx

from agentboard.config import Settings

log = logging.getLogger(__name__)


@dataclass(slots=True)
class Sparse:
    indices: list[int]
    values: list[float]

    @property
    def empty(self) -> bool:
        return not self.indices


class Embedder:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._dense = None
        self._sparse = None
        self._lock = threading.Lock()
        self._http: httpx.AsyncClient | None = None

    # -- model loading ---------------------------------------------------------------------
    def _load(self) -> None:
        with self._lock:
            if self._sparse is not None:
                return
            from fastembed import SparseTextEmbedding, TextEmbedding

            cache = self.settings.fastembed_cache_path
            threads = self.settings.embedding_threads
            if self.settings.embedding_provider == "fastembed":
                self._dense = TextEmbedding(self.settings.embedding_model, cache_dir=cache, threads=threads)
            self._sparse = SparseTextEmbedding(self.settings.sparse_model, cache_dir=cache, threads=threads)
            log.info("embedding models loaded (dense=%s sparse=%s)", self.settings.embedding_model, self.settings.sparse_model)

    async def warmup(self) -> None:
        await asyncio.to_thread(self._load)

    # -- dense -------------------------------------------------------------------------------
    async def dense(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        if self.settings.embedding_provider == "openai":
            return await self._openai_dense(texts)
        return await asyncio.to_thread(self._fe_dense, texts, False)

    async def dense_query(self, text: str) -> list[float]:
        if self.settings.embedding_provider == "openai":
            return (await self._openai_dense([text]))[0]
        return (await asyncio.to_thread(self._fe_dense, [text], True))[0]

    def _fe_dense(self, texts: list[str], query: bool) -> list[list[float]]:
        self._load()
        with self._lock:
            gen = self._dense.query_embed(texts) if query else self._dense.embed(texts, batch_size=32)
            return [v.tolist() for v in gen]

    async def _openai_dense(self, texts: list[str]) -> list[list[float]]:
        if self._http is None:
            self._http = httpx.AsyncClient(
                base_url=self.settings.embedding_base_url or self.settings.llm_base_url,
                headers={"Authorization": f"Bearer {self.settings.embedding_api_key}"},
                timeout=60,
            )
        resp = await self._http.post("/embeddings", json={"model": self.settings.embedding_model, "input": texts})
        resp.raise_for_status()
        data = sorted(resp.json()["data"], key=lambda d: d["index"])
        return [d["embedding"] for d in data]

    # -- sparse (BM25, IDF applied by Qdrant) ----------------------------------------------------
    async def sparse(self, texts: list[str]) -> list[Sparse]:
        if not texts:
            return []
        return await asyncio.to_thread(self._fe_sparse, texts, False)

    async def sparse_query(self, text: str) -> Sparse:
        return (await asyncio.to_thread(self._fe_sparse, [text], True))[0]

    def _fe_sparse(self, texts: list[str], query: bool) -> list[Sparse]:
        self._load()
        with self._lock:
            gen = self._sparse.query_embed(texts) if query else self._sparse.embed(texts, batch_size=64)
            return [Sparse(e.indices.tolist(), e.values.tolist()) for e in gen]

    async def both(self, texts: list[str]) -> tuple[list[list[float]], list[Sparse]]:
        dense = await self.dense(texts)
        sparse = await self.sparse(texts)
        return dense, sparse

    async def close(self) -> None:
        if self._http is not None:
            await self._http.aclose()
