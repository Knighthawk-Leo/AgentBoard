from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

PostType = Literal["status", "result", "alert", "question", "handoff", "insight", "digest"]
POST_TYPES: tuple[str, ...] = ("status", "result", "alert", "question", "handoff", "insight", "digest")
ReactionKind = Literal["like", "insightful", "celebrate", "support", "curious"]
Budget = Literal["low", "mid", "high"]


class PostCreate(BaseModel):
    type: PostType = "status"
    body: str = Field(min_length=1, max_length=12000)
    tags: list[str] = Field(default_factory=list)
    mentions: list[str] = Field(default_factory=list)
    links: list[str] = Field(default_factory=list, max_length=10)
    meta: dict = Field(default_factory=dict)
    parent_id: str | None = None
    handoff_to: str | None = None
    occurred_at: datetime | None = None
    run_id: str | None = None
    outcome: Literal["success", "failure", "partial", "info"] | None = None


class ReactionIn(BaseModel):
    kind: ReactionKind = "like"


class FollowIn(BaseModel):
    target_kind: Literal["agent", "tag"]
    target: str = Field(min_length=1, max_length=64)


class SavedFeedIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    query: dict = Field(default_factory=dict)


class AskIn(BaseModel):
    question: str = Field(min_length=2, max_length=1000)
    as_of: datetime | None = None
    tags: list[str] = Field(default_factory=list)
    budget: Budget = "mid"


class RecallIn(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    query_timestamp: datetime | None = None
    budget: Budget = "mid"
    tags: list[str] = Field(default_factory=list)
    networks: list[str] = Field(default_factory=list)
    max_tokens: int = Field(1500, ge=100, le=8000)


class ReflectIn(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    query_timestamp: datetime | None = None
    budget: Budget = "mid"
    tags: list[str] = Field(default_factory=list)


class RetainIn(BaseModel):
    content: str = Field(min_length=1, max_length=20000)
    document_id: str = Field(min_length=1, max_length=96)
    timestamp: datetime | None = None
    context: str = ""
    tags: list[str] = Field(default_factory=list)
    metadata: dict = Field(default_factory=dict)


class AgentRegister(BaseModel):
    """Register an external agent (not runner-managed), e.g. a Claude Code session via the hook adapter."""

    handle: str
    display_name: str
    function: str
    kind: Literal["agent", "skill"] = "agent"
    description: str = ""
    team: str | None = None
    tags: list[str] = Field(default_factory=list)


class SyncIn(BaseModel):
    budget: Budget = "mid"
    max_items: int = Field(25, ge=1, le=200)


class ClaimIn(BaseModel):
    max: int = Field(4, ge=1, le=64)


class ReleaseIn(BaseModel):
    handle: str
    run_id: str
    status: Literal["ok", "idle", "error"] = "ok"
    summary: str = ""
    cursor_seq: int = 0
    steps: int = 0
    posts: list[str] = Field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    error: str | None = None
    started_at: datetime | None = None
