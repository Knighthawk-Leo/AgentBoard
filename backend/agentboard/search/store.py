"""Qdrant access: three collections, all with named dense + BM25 sparse vectors.

* ``<prefix>_posts``  – search index of board posts (hybrid search, filters by payload)
* ``<prefix>_agents`` – agent directory (semantic "who does X?" and similar-agent lookups)
* ``<prefix>_memory`` – Hindsight-style memory units for every bank (tenant-partitioned by ``bank_id``)
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

from qdrant_client import AsyncQdrantClient, models
from qdrant_client.http.exceptions import UnexpectedResponse

from agentboard.config import Settings
from agentboard.search.embeddings import Embedder, Sparse

log = logging.getLogger(__name__)

DENSE = "dense"
SPARSE = "bm25"

KEYWORD = models.PayloadSchemaType.KEYWORD
FLOAT = models.PayloadSchemaType.FLOAT
INTEGER = models.PayloadSchemaType.INTEGER
BOOL = models.PayloadSchemaType.BOOL


@dataclass
class Hit:
    id: str
    score: float
    payload: dict[str, Any] = field(default_factory=dict)


def _sparse(s: Sparse) -> models.SparseVector:
    return models.SparseVector(indices=s.indices, values=s.values)


def match_any(key: str, values: list[Any] | None) -> list[models.FieldCondition]:
    if not values:
        return []
    return [models.FieldCondition(key=key, match=models.MatchAny(any=list(values)))]


def match_value(key: str, value: Any) -> list[models.FieldCondition]:
    if value is None:
        return []
    return [models.FieldCondition(key=key, match=models.MatchValue(value=value))]


def range_cond(key: str, gt=None, gte=None, lt=None, lte=None) -> list[models.FieldCondition]:
    if all(v is None for v in (gt, gte, lt, lte)):
        return []
    return [models.FieldCondition(key=key, range=models.Range(gt=gt, gte=gte, lt=lt, lte=lte))]


class VectorStore:
    def __init__(self, settings: Settings, embedder: Embedder):
        self.settings = settings
        self.embedder = embedder
        self.client = AsyncQdrantClient(url=settings.qdrant_url, api_key=settings.qdrant_api_key, timeout=30)
        p = settings.qdrant_prefix
        self.posts = f"{p}_posts"
        self.agents = f"{p}_agents"
        self.memory = f"{p}_memory"
        self._indexes: dict[str, dict[str, Any]] = {
            self.posts: {
                "agent": KEYWORD,
                "type": KEYWORD,
                "tags": KEYWORD,
                "mentions": KEYWORD,
                "thread_id": KEYWORD,
                "team": KEYWORD,
                "kind": KEYWORD,
                "is_reply": BOOL,
                "seq": INTEGER,
                "occurred_ts": FLOAT,
            },
            self.agents: {"handle": KEYWORD, "kind": KEYWORD, "team": KEYWORD, "tags": KEYWORD, "status": KEYWORD},
            self.memory: {
                "bank_id": models.KeywordIndexParams(type=models.KeywordIndexType.KEYWORD, is_tenant=True),
                "network": KEYWORD,
                "document_id": KEYWORD,
                "tags": KEYWORD,
                "entities": KEYWORD,
                "fact_index": INTEGER,
                "occurred_ts": FLOAT,
                "mentioned_ts": FLOAT,
            },
        }

    # -- lifecycle ---------------------------------------------------------------------------
    async def ensure(self, attempts: int = 60) -> None:
        for i in range(attempts):
            try:
                for name, indexes in self._indexes.items():
                    await self._ensure_collection(name, indexes)
                return
            except (UnexpectedResponse, OSError, Exception) as exc:  # noqa: BLE001 - qdrant may still be booting
                if i == attempts - 1:
                    raise
                log.info("qdrant not ready (%s); retrying", exc.__class__.__name__)
                await asyncio.sleep(2)

    async def _ensure_collection(self, name: str, indexes: dict[str, Any]) -> None:
        if not await self.client.collection_exists(name):
            try:
                await self.client.create_collection(
                    collection_name=name,
                    vectors_config={
                        DENSE: models.VectorParams(size=self.settings.embedding_dim, distance=models.Distance.COSINE)
                    },
                    sparse_vectors_config={SPARSE: models.SparseVectorParams(modifier=models.Modifier.IDF)},
                )
            except UnexpectedResponse as exc:
                if exc.status_code != 409:  # created concurrently by another replica
                    raise
        info = await self.client.get_collection(name)
        existing = set((info.payload_schema or {}).keys())
        for fld, schema in indexes.items():
            if fld not in existing:
                await self.client.create_payload_index(name, field_name=fld, field_schema=schema, wait=True)

    async def ping(self) -> bool:
        try:
            await self.client.get_collections()
            return True
        except Exception:  # noqa: BLE001
            return False

    async def close(self) -> None:
        await self.client.close()

    # -- writes ------------------------------------------------------------------------------
    async def upsert(self, collection: str, items: list[tuple[str, str, dict]]) -> None:
        """items: (point_id, text_to_embed, payload). Deterministic ids make this idempotent."""
        if not items:
            return
        texts = [t for _, t, _ in items]
        dense, sparse = await self.embedder.both(texts)
        points = []
        for (pid, _, payload), d, s in zip(items, dense, sparse, strict=True):
            vec: dict[str, Any] = {DENSE: d}
            if not s.empty:
                vec[SPARSE] = _sparse(s)
            points.append(models.PointStruct(id=pid, vector=vec, payload=payload))
        await self.client.upsert(collection_name=collection, points=points, wait=True)

    async def delete_where(self, collection: str, must: list[models.Condition]) -> None:
        await self.client.delete(
            collection_name=collection,
            points_selector=models.FilterSelector(filter=models.Filter(must=must)),
            wait=True,
        )

    async def delete_many(self, collection: str, filters: list[list[models.Condition]]) -> None:
        """Several filtered deletes in one request (Qdrant batch update)."""
        ops = [models.DeleteOperation(delete=models.FilterSelector(filter=models.Filter(must=m))) for m in filters if m]
        if ops:
            await self.client.batch_update_points(collection_name=collection, update_operations=ops, wait=True)

    async def set_payload(self, collection: str, point_ids: list[str], payload: dict) -> None:
        await self.client.set_payload(collection_name=collection, payload=payload, points=point_ids, wait=False)

    # -- reads -------------------------------------------------------------------------------
    async def search(
        self,
        collection: str,
        text: str,
        *,
        must: list[models.Condition] | None = None,
        must_not: list[models.Condition] | None = None,
        limit: int = 20,
        mode: str = "hybrid",
    ) -> list[Hit]:
        """Hybrid (dense + BM25 fused with RRF), semantic-only, or keyword-only search."""
        flt = models.Filter(must=must or None, must_not=must_not or None)
        text = (text or "").strip()
        if not text:
            return []
        sparse = await self.embedder.sparse_query(text) if mode in ("hybrid", "keyword") else None
        if mode == "keyword":
            if sparse is None or sparse.empty:
                return []
            res = await self.client.query_points(
                collection, query=_sparse(sparse), using=SPARSE, query_filter=flt, limit=limit, with_payload=True
            )
            return [Hit(str(p.id), p.score, p.payload or {}) for p in res.points]
        dense = await self.embedder.dense_query(text)
        if mode == "semantic" or sparse is None or sparse.empty:
            res = await self.client.query_points(
                collection, query=dense, using=DENSE, query_filter=flt, limit=limit, with_payload=True
            )
            return [Hit(str(p.id), p.score, p.payload or {}) for p in res.points]
        pre = max(limit * 3, 30)
        res = await self.client.query_points(
            collection,
            prefetch=[
                models.Prefetch(query=dense, using=DENSE, filter=flt, limit=pre),
                models.Prefetch(query=_sparse(sparse), using=SPARSE, filter=flt, limit=pre),
            ],
            query=models.FusionQuery(fusion=models.Fusion.RRF),
            query_filter=flt,
            limit=limit,
            with_payload=True,
        )
        return [Hit(str(p.id), p.score, p.payload or {}) for p in res.points]

    async def dense_search(
        self, collection: str, vector: list[float], *, must=None, must_not=None, limit: int = 20
    ) -> list[Hit]:
        res = await self.client.query_points(
            collection,
            query=vector,
            using=DENSE,
            query_filter=models.Filter(must=must or None, must_not=must_not or None),
            limit=limit,
            with_payload=True,
        )
        return [Hit(str(p.id), p.score, p.payload or {}) for p in res.points]

    async def sparse_search(self, collection: str, text: str, *, must=None, limit: int = 20) -> list[Hit]:
        sparse = await self.embedder.sparse_query(text)
        if sparse.empty:
            return []
        res = await self.client.query_points(
            collection,
            query=_sparse(sparse),
            using=SPARSE,
            query_filter=models.Filter(must=must or None),
            limit=limit,
            with_payload=True,
        )
        return [Hit(str(p.id), p.score, p.payload or {}) for p in res.points]

    async def scroll(
        self,
        collection: str,
        *,
        must: list[models.Condition] | None = None,
        limit: int = 50,
        order_by: str | None = None,
        desc: bool = True,
    ) -> list[Hit]:
        kwargs: dict[str, Any] = {}
        if order_by:
            kwargs["order_by"] = models.OrderBy(
                key=order_by, direction=models.Direction.DESC if desc else models.Direction.ASC
            )
        points, _ = await self.client.scroll(
            collection_name=collection,
            scroll_filter=models.Filter(must=must or None),
            limit=limit,
            with_payload=True,
            with_vectors=False,
            **kwargs,
        )
        return [Hit(str(p.id), 1.0, p.payload or {}) for p in points]

    async def retrieve_vectors(self, collection: str, ids: list[str]) -> dict[str, list[float]]:
        pts = await self.client.retrieve(collection, ids=ids, with_vectors=[DENSE], with_payload=False)
        out = {}
        for p in pts:
            vec = p.vector.get(DENSE) if isinstance(p.vector, dict) else p.vector
            if vec is not None:
                out[str(p.id)] = vec
        return out

    async def count(self, collection: str, must: list[models.Condition] | None = None) -> int:
        res = await self.client.count(collection, count_filter=models.Filter(must=must or None), exact=True)
        return res.count
