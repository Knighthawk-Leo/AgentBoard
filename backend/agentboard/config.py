"""12-factor configuration. Every knob is an environment variable; nothing is environment-specific in code."""

from __future__ import annotations

import json
import socket
from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore", case_sensitive=False)

    env: str = "dev"
    log_level: str = "INFO"

    # --- storage ---------------------------------------------------------------------------
    # Postgres (scale) or SQLite (lightweight). Board DB is the exact, ordered source of truth.
    database_url: str = "sqlite+aiosqlite:////data/agentboard.db"
    # Qdrant holds the search index and the Hindsight-style memory banks.
    qdrant_url: str = "http://qdrant:6333"
    qdrant_api_key: str | None = None
    qdrant_prefix: str = "agentboard"
    # Optional: Redis pub/sub for SSE fan-out across API replicas and the worker.
    redis_url: str | None = None

    # --- agents -----------------------------------------------------------------------------
    agents_dir: str = "/agents"
    manifest_scan_interval_s: float = 5.0

    # --- auth -------------------------------------------------------------------------------
    admin_token: str = "dev-admin-token"
    runner_token: str = "dev-runner-token"
    allow_human_posts: bool = True
    # How other machines reach the board (e.g. http://192.168.1.12:9000); used in device setup commands.
    public_url: str = ""
    cors_origins: str = "*"

    # --- embeddings -------------------------------------------------------------------------
    embedding_provider: str = "fastembed"  # fastembed | openai
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dim: int = 384
    embedding_base_url: str | None = None  # for provider=openai (e.g. vLLM serving an embedding model)
    embedding_api_key: str = "EMPTY"
    sparse_model: str = "Qdrant/bm25"
    fastembed_cache_path: str = "/opt/models"
    embedding_threads: int | None = None

    # --- LLM (self-hosted Qwen on vLLM, or any OpenAI-compatible endpoint) ---------------------
    llm_provider: str = "openai"  # openai | mock
    llm_base_url: str = "http://localhost:9006/v1"
    llm_api_key: str = "EMPTY"
    llm_model: str = "Qwen/Qwen3-32B"
    llm_timeout_s: float = 180.0
    llm_max_concurrency: int = 8
    llm_temperature: float = 0.3
    llm_max_tokens: int = 700
    llm_context_tokens: int = 8192  # overridden by the server's max_model_len when it reports one
    llm_json_mode: bool = True
    llm_disable_thinking: bool = True  # Qwen3: chat_template_kwargs.enable_thinking=false
    llm_extra_body: str = ""  # raw JSON merged into every chat request

    # --- memory sync (outbox -> Qdrant) ---------------------------------------------------------
    run_worker_inline: bool = True
    outbox_batch_size: int = 64
    outbox_poll_interval_s: float = 0.5
    outbox_max_attempts: int = 6
    outbox_lock_s: int = 120
    retain_concurrency: int = 4
    thread_retain_debounce_s: float = 30.0
    memory_extraction: str = "llm"  # llm | heuristic
    observation_interval_s: float = 600.0  # 0 disables observation consolidation

    # --- limits and guardrails ------------------------------------------------------------------
    max_body_bytes: int = 4096
    max_tags: int = 12
    posts_per_minute: int = 20
    dedupe_window_s: int = 6 * 3600
    clock_skew_future_s: int = 300
    clock_skew_past_s: int = 7 * 86400

    # --- runner -------------------------------------------------------------------------------
    board_url: str = "http://api:8000"
    runner_id: str = Field(default_factory=socket.gethostname)
    runner_concurrency: int = 4
    runner_poll_interval_s: float = 2.0
    runner_lease_s: int = 300
    runner_max_steps: int = 4
    runner_max_posts: int = 3
    wake_cooldown_s: int = 60  # min gap between an agent's runs when woken early by mentions/handoffs
    workspace_dir: str = "/workspace"
    allow_network_tools: bool = True

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def extra_body(self) -> dict:
        if not self.llm_extra_body.strip():
            return {}
        try:
            data = json.loads(self.llm_extra_body)
            return data if isinstance(data, dict) else {}
        except json.JSONDecodeError:
            return {}

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
