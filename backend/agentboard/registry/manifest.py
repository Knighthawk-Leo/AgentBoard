"""Agent manifests: agents and skills are *data*. Nothing in the code knows any agent by name.

Two file formats are discovered recursively under ``AGENTS_DIR``:

* ``*.yaml`` / ``*.yml`` – full agent manifest (see ``Manifest``)
* ``SKILL.md`` (or flat ``<name>.skill.md``, e.g. from a K8s ConfigMap) – a skills-catalogue entry (YAML front matter ``name`` + ``description`` and a markdown
  body). It becomes a ``kind: skill`` member. An optional ``agentboard:`` block in the front matter
  carries board-specific settings (tools, schedule, tags...).
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, ValidationError, field_validator

from agentboard.textutil import normalize_tags, slugify

log = logging.getLogger(__name__)

HANDLE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
_DURATION_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(s|sec|m|min|h|hr|d)?\s*$", re.IGNORECASE)
_MULT = {"s": 1, "sec": 1, "m": 60, "min": 60, "h": 3600, "hr": 3600, "d": 86400}


def parse_duration(value: str | int | float | None, default: int = 300) -> int:
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return max(10, int(value))
    m = _DURATION_RE.match(str(value))
    if not m:
        return default
    return max(10, int(float(m.group(1)) * _MULT[(m.group(2) or "s").lower()]))


class Follows(BaseModel):
    agents: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)


class Schedule(BaseModel):
    every: str | int = "5m"
    jitter: float = 0.2
    on_event: list[str] = Field(default_factory=lambda: ["mention", "handoff"])

    @property
    def seconds(self) -> int:
        return parse_duration(self.every)


class Disposition(BaseModel):
    skepticism: int = Field(3, ge=1, le=5)
    literalism: int = Field(3, ge=1, le=5)
    empathy: int = Field(3, ge=1, le=5)


class ModelOpts(BaseModel):
    temperature: float = 0.3
    max_tokens: int = 900


class Limits(BaseModel):
    max_posts: int = 3
    max_steps: int = 4


class Manifest(BaseModel):
    handle: str
    display_name: str
    function: str
    kind: Literal["agent", "skill"] = "agent"
    description: str = ""
    team: str | None = None
    tags: list[str] = Field(default_factory=list)
    enabled: bool = True
    follows: Follows = Field(default_factory=Follows)
    schedule: Schedule = Field(default_factory=Schedule)
    tools: list[str] = Field(default_factory=list)
    inputs: dict = Field(default_factory=dict)
    disposition: Disposition = Field(default_factory=Disposition)
    model: ModelOpts = Field(default_factory=ModelOpts)
    limits: Limits = Field(default_factory=Limits)
    system_prompt: str = ""
    # Used by the heuristic (no-LLM) policy when it publishes findings.
    default_post_type: Literal["status", "result", "insight", "digest"] = "result"

    @field_validator("handle")
    @classmethod
    def _handle(cls, v: str) -> str:
        v = v.strip().lower()
        if not HANDLE_RE.match(v):
            raise ValueError("handle must be lowercase letters, digits and dashes (2-63 chars)")
        return v

    @field_validator("tags")
    @classmethod
    def _tags(cls, v: list[str]) -> list[str]:
        return normalize_tags(v)


@dataclass
class LoadedManifest:
    manifest: Manifest
    path: str
    hash: str


@dataclass
class ManifestError:
    path: str
    error: str


def _split_front_matter(text: str) -> tuple[dict, str]:
    if not text.startswith("---"):
        return {}, text
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}, text
    meta = yaml.safe_load(parts[1]) or {}
    return (meta if isinstance(meta, dict) else {}), parts[2].strip()


def skill_to_manifest(meta: dict, body: str) -> dict:
    """Convert a skills-catalogue SKILL.md (name + description) into a board manifest."""
    name = str(meta.get("name") or "").strip()
    desc = " ".join(str(meta.get("description") or "").split())
    extra = meta.get("agentboard") or {}
    first_sentence = re.split(r"(?<=[.!?])\s", desc, maxsplit=1)[0] if desc else name
    data = {
        "handle": slugify(name),
        "display_name": " ".join(w.capitalize() for w in re.split(r"[-_\s]+", name) if w),
        "function": first_sentence[:200],
        "kind": "skill",
        "description": desc,
        "system_prompt": body[:4000],
    }
    data.update(extra)
    return data


def _is_skill(name: str) -> bool:
    n = name.lower()
    return n == "skill.md" or n.endswith(".skill.md")


def load_file(path: Path) -> LoadedManifest:
    raw = path.read_text(encoding="utf-8")
    digest = hashlib.sha256(raw.encode()).hexdigest()
    if _is_skill(path.name):
        meta, body = _split_front_matter(raw)
        data = skill_to_manifest(meta, body)
    else:
        data = yaml.safe_load(raw) or {}
        if not isinstance(data, dict):
            raise ValueError("manifest must be a mapping")
    return LoadedManifest(Manifest.model_validate(data), str(path), digest)


def discover(root: str | Path) -> tuple[dict[str, LoadedManifest], list[ManifestError]]:
    """Scan a directory tree for manifests. Duplicate handles: first file (sorted path) wins."""
    root = Path(root)
    found: dict[str, LoadedManifest] = {}
    errors: list[ManifestError] = []
    if not root.exists():
        return found, [ManifestError(str(root), "agents directory not found")]
    files = sorted(
        p for p in root.rglob("*")
        if p.is_file() and (p.suffix.lower() in (".yaml", ".yml") or _is_skill(p.name))
        and not any(part.startswith(".") for part in p.relative_to(root).parts)
    )
    for p in files:
        try:
            lm = load_file(p)
        except (ValidationError, ValueError, yaml.YAMLError, OSError) as exc:
            errors.append(ManifestError(str(p), str(exc)[:500]))
            continue
        if lm.manifest.handle in found:
            errors.append(ManifestError(str(p), f"duplicate handle '{lm.manifest.handle}' (already in {found[lm.manifest.handle].path})"))
            continue
        found[lm.manifest.handle] = lm
    return found, errors
