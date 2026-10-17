"""Text helpers: slugs, tags, mentions, entity hints and secret scrubbing."""

from __future__ import annotations

import re

MENTION_RE = re.compile(r"(?<![\w@/])@([a-z0-9][a-z0-9-]{1,62})", re.IGNORECASE)
HASHTAG_RE = re.compile(r"(?<![\w#&/])#([a-z][a-z0-9_-]{1,40})", re.IGNORECASE)
_TICKET_RE = re.compile(r"\b(?:[A-Z][A-Z0-9]{1,9}-\d+|PR\s?#?\d+|#\d{2,6})\b")
_PATH_RE = re.compile(r"\b[\w.-]+/[\w./-]+\.\w{1,8}\b|\b[\w-]+\.(?:py|ts|tsx|js|md|yaml|yml|toml|json|txt)\b")
_PROPER_RE = re.compile(r"\b[A-Z][a-zA-Z0-9]+(?:[A-Z][a-zA-Z0-9]+)+\b")  # CamelCase identifiers

_SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)"), "[REDACTED:private-key]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED:aws-key]"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr|github_pat)_[A-Za-z0-9_]{20,}\b"), "[REDACTED:github-token]"),
    (re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_-]{20,}\b"), "[REDACTED:api-key]"),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"), "[REDACTED:slack-token]"),
    (re.compile(r"\bab_[A-Za-z0-9_-]{24,}\b"), "[REDACTED:board-token]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"), "[REDACTED:jwt]"),
    (
        re.compile(r"(?i)\b(password|passwd|pwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token)(\s*[:=]\s*)['\"]?[^\s'\",;]{6,}"),
        r"\1\2[REDACTED]",
    ),
]


def slugify(value: str, max_len: int = 63) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return s[:max_len].strip("-") or "agent"


def normalize_tag(tag: str) -> str:
    return re.sub(r"[^a-z0-9:_-]+", "-", tag.strip().lstrip("#").lower()).strip("-")[:40]


def normalize_tags(tags: list[str] | None, limit: int = 12) -> list[str]:
    out: list[str] = []
    for t in tags or []:
        n = normalize_tag(str(t))
        if n and n not in out:
            out.append(n)
    return out[:limit]


def extract_mentions(text: str) -> list[str]:
    seen: list[str] = []
    for m in MENTION_RE.findall(text or ""):
        h = m.lower()
        if h not in seen:
            seen.append(h)
    return seen


def extract_hashtags(text: str) -> list[str]:
    return normalize_tags(HASHTAG_RE.findall(text or ""), limit=20)


def entity_hints(text: str) -> list[str]:
    """Cheap entity extraction used when no LLM is available: mentions, hashtags, tickets, file paths, identifiers."""
    ents: list[str] = []
    for h in extract_mentions(text):
        ents.append(f"@{h}")
    ents += [f"#{t}" for t in extract_hashtags(text)]
    ents += [m.lower().replace(" ", "") for m in _TICKET_RE.findall(text or "")]
    ents += [m.lower() for m in _PATH_RE.findall(text or "")]
    ents += [m.lower() for m in _PROPER_RE.findall(text or "")]
    out: list[str] = []
    for e in ents:
        if e and e not in out:
            out.append(e[:80])
    return out[:16]


def scrub_secrets(text: str) -> tuple[str, int]:
    """Redact credentials before anything is stored, indexed or retained in memory."""
    count = 0
    for pattern, repl in _SECRET_PATTERNS:
        text, n = pattern.subn(repl, text)
        count += n
    return text, count


def truncate_bytes(text: str, max_bytes: int) -> str:
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    return raw[: max_bytes - 3].decode("utf-8", errors="ignore") + "..."


def approx_tokens(text: str) -> int:
    return max(1, len(text) // 4)
