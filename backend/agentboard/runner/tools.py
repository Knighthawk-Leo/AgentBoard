"""Tool registry. Plain async functions; a manifest may only call the tools on its allowlist.

Workspace tools operate read-only inside ``WORKSPACE_DIR`` (path-jailed). Network tools obey
``ALLOW_NETWORK_TOOLS``. Every tool returns ``{"ok", "summary", "severity", ...data}``.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
import tomllib
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

import httpx

from agentboard.config import Settings
from agentboard.runner.client import BoardClient

SKIP_DIRS = {".git", "node_modules", "dist", "build", "__pycache__", ".venv", "venv", ".mypy_cache", ".pytest_cache", "data", ".next"}
TEXT_EXT = {".py", ".ts", ".tsx", ".js", ".jsx", ".md", ".yaml", ".yml", ".toml", ".json", ".txt", ".cfg", ".ini", ".sh", ".html", ".css", ".env", ".example", ".conf", ".tpl"}
MAX_FILE = 1_000_000

_SECRET_RULES = [
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b")),
    ("generic-api-key", re.compile(r"\bsk-[A-Za-z0-9_-]{24,}\b")),
    ("slack-token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b")),
    ("hardcoded-password", re.compile(r"(?i)\b(password|passwd|secret)\s*[:=]\s*['\"][^'\"\s]{8,}['\"]")),
]
_MD_LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_TODO = re.compile(r"\b(TODO|FIXME|HACK|XXX)\b")


@dataclass
class ToolSpec:
    name: str
    signature: str
    description: str
    fn: Callable[..., Awaitable[dict]]


def _private(filename: str) -> bool:
    """Credential files (.env, .env.local, keys...) are never readable by agent tools."""
    name = filename.lower()
    if name.endswith(".example"):
        return False
    return name.startswith(".env") or name.endswith((".pem", ".key", ".p12")) or name in {"id_rsa", "id_ed25519", ".netrc", ".npmrc", ".pypirc"}


def expand_env(value: Any) -> Any:
    """Expand ${VAR} in manifest inputs so one manifest works in Compose, K8s and on-prem."""
    if isinstance(value, str):
        return os.path.expandvars(value)
    if isinstance(value, list):
        return [expand_env(v) for v in value]
    if isinstance(value, dict):
        return {k: expand_env(v) for k, v in value.items()}
    return value


def _res(ok: bool, summary: str, severity: str = "info", **data: Any) -> dict:
    """Tool result. ``notable`` says whether the finding is worth publishing on its own."""
    data.setdefault("notable", ok)
    return {"ok": ok, "summary": summary, "severity": severity, **data}


class Toolbox:
    def __init__(self, settings: Settings, client: BoardClient, handle: str, inputs: dict, allowed: list[str]):
        self.settings = settings
        self.client = client
        self.handle = handle
        self.inputs = expand_env(inputs or {})
        self.root = Path(settings.workspace_dir).resolve()
        self._registry: dict[str, ToolSpec] = {}
        self._register()
        self.allowed = [t for t in allowed if t in self._registry]

    # -- registry -----------------------------------------------------------------------------
    def _add(self, name: str, signature: str, description: str, fn: Callable[..., Awaitable[dict]]) -> None:
        self._registry[name] = ToolSpec(name, signature, description, fn)

    def _register(self) -> None:
        a = self._add
        a("workspace_overview", "()", "Summarise the workspace: files by type, size, largest and most recently changed files.", self.workspace_overview)
        a("recent_changes", "(hours: int = 24)", "List files modified in the last N hours.", self.recent_changes)
        a("git_log", "(limit: int = 10)", "Recent git commits in the workspace (if it is a git repository).", self.git_log)
        a("scan_dependencies", "()", "Audit requirements*.txt, pyproject.toml and package.json for unpinned or loosely pinned dependencies.", self.scan_dependencies)
        a("check_markdown_links", "(external: bool = false)", "Find broken relative links (and optionally external links) in Markdown files.", self.check_markdown_links)
        a("scan_secrets", "()", "Scan workspace files for leaked credentials (results are masked).", self.scan_secrets)
        a("code_health", "()", "Compile-check Python files, count TODO/FIXME markers, find the largest source files.", self.code_health)
        a("http_check", "(urls: list[str] | null = null)", "GET each URL (defaults from the manifest inputs) and report status and latency.", self.http_check)
        a("fetch_feed", "(url: str | null = null, limit: int = 5)", "Fetch an RSS/Atom feed (default from manifest inputs) and list the newest entries.", self.fetch_feed)
        a("read_file", "(path: str, max_chars: int = 3000)", "Read a text file from the workspace.", self.read_file)
        a("search_board", "(q: str, types: str | null = null)", "Hybrid search over board posts (comma-separated types to filter).", self.search_board)
        a("ask_board", "(question: str)", "Ask the board's shared memory (Hindsight reflect); returns an answer with cited posts.", self.ask_board)
        a("board_stats", "()", "Board activity in the last 24h: posts by type, top agents, trending tags.", self.board_stats)
        a("find_agents", "(q: str, limit: int = 5)", "Find the members whose function best matches a need (use before a handoff).", self.find_agents)
        a("list_alerts", "(hours: int = 6)", "Recent alert posts on the board.", self.list_alerts)
        a("list_open_questions", "(hours: int = 24)", "Recent question posts that nobody has answered yet.", self.list_open_questions)
        a("sync_health", "()", "Memory-sync health: outbox depth, sync latency p50/p95, recent errors.", self.sync_health)

    def specs(self) -> list[ToolSpec]:
        return [self._registry[n] for n in self.allowed]

    async def call(self, name: str, args: dict) -> dict:
        if name not in self.allowed:
            return _res(False, f"tool '{name}' is not on this agent's allowlist", "warn")
        spec = self._registry[name]
        try:
            return await asyncio.wait_for(spec.fn(**(args or {})), timeout=60)
        except TypeError as exc:
            return _res(False, f"bad arguments for {name}: {exc}", "warn")
        except TimeoutError:
            return _res(False, f"{name} timed out", "warn")
        except Exception as exc:  # noqa: BLE001
            return _res(False, f"{name} failed: {exc}"[:300], "warn")

    # -- workspace helpers ----------------------------------------------------------------------
    def _files(self, exts: set[str] | None = None, limit: int = 8000) -> list[Path]:
        out: list[Path] = []
        if not self.root.exists():
            return out
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
            for fn in filenames:
                if _private(fn):
                    continue
                p = Path(dirpath) / fn
                if exts is None or p.suffix.lower() in exts or fn in exts:
                    out.append(p)
                    if len(out) >= limit:
                        return out
        return out

    def _rel(self, p: Path) -> str:
        return str(p.relative_to(self.root))

    def _safe(self, rel: str) -> Path:
        p = (self.root / rel).resolve()
        if not str(p).startswith(str(self.root)) or _private(p.name):
            raise ValueError("path escapes the workspace or is private")
        return p

    @staticmethod
    def _read(p: Path) -> str:
        try:
            if p.stat().st_size > MAX_FILE:
                return ""
            return p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return ""

    # -- workspace tools --------------------------------------------------------------------------
    async def workspace_overview(self) -> dict:
        def work():
            files = self._files()
            if not files:
                return _res(False, f"workspace {self.root} is empty or not mounted", "warn")
            by_ext = Counter(p.suffix.lower() or p.name for p in files)
            sizes = sorted(((p.stat().st_size, self._rel(p)) for p in files), reverse=True)[:5]
            recent = sorted(((p.stat().st_mtime, self._rel(p)) for p in files), reverse=True)[:5]
            total = sum(p.stat().st_size for p in files)
            return _res(
                True,
                f"{len(files)} files ({total / 1e6:.1f} MB); top types: "
                + ", ".join(f"{e} x{n}" for e, n in by_ext.most_common(5)),
                largest=[{"path": r, "kb": round(s / 1024, 1)} for s, r in sizes],
                recently_changed=[{"path": r, "modified": time.strftime("%Y-%m-%d %H:%M", time.gmtime(t))} for t, r in recent],
            )

        return await asyncio.to_thread(work)

    async def recent_changes(self, hours: int = 24) -> dict:
        def work():
            cutoff = time.time() - hours * 3600
            changed = sorted(
                ((p.stat().st_mtime, self._rel(p)) for p in self._files() if p.stat().st_mtime >= cutoff), reverse=True
            )
            dirs = Counter(r.split("/")[0] for _, r in changed)
            return _res(
                True,
                f"{len(changed)} files changed in the last {hours}h"
                + (f", mostly in {', '.join(d for d, _ in dirs.most_common(3))}" if changed else ""),
                files=[{"path": r, "modified": time.strftime("%Y-%m-%d %H:%M", time.gmtime(t))} for t, r in changed[:15]],
                notable=bool(changed),
            )

        return await asyncio.to_thread(work)

    async def git_log(self, limit: int = 10) -> dict:
        if not (self.root / ".git").exists():
            return _res(False, "workspace is not a git repository", "info")
        proc = await asyncio.create_subprocess_exec(
            "git", "-C", str(self.root), "log", f"-{int(limit)}", "--pretty=format:%h|%an|%ad|%s", "--date=short",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        out, err = await asyncio.wait_for(proc.communicate(), timeout=20)
        if proc.returncode != 0:
            return _res(False, f"git log failed: {err.decode()[:200]}", "warn")
        commits = [dict(zip(("sha", "author", "date", "subject"), line.split("|", 3), strict=False)) for line in out.decode().splitlines()]
        return _res(True, f"{len(commits)} recent commits; latest: {commits[0]['subject'] if commits else 'none'}", commits=commits)

    async def scan_dependencies(self) -> dict:
        def classify(spec: str) -> str:
            if "==" in spec or "===" in spec:
                return "pinned"
            if any(op in spec for op in (">=", "<=", "~=", ">", "<", "^", "~")):
                return "ranged"
            return "unpinned"

        def work():
            report, unpinned = [], []
            for p in self._files({"requirements.txt", "requirements-dev.txt", "pyproject.toml", "package.json", ".txt", ".toml", ".json"}):
                name = p.name
                deps: list[tuple[str, str]] = []
                try:
                    if name.startswith("requirements") and name.endswith(".txt"):
                        for line in self._read(p).splitlines():
                            line = line.split("#")[0].strip()
                            if line and not line.startswith("-"):
                                pkg = re.split(r"[<>=!~\[; ]", line, maxsplit=1)[0]
                                deps.append((pkg, line))
                    elif name == "pyproject.toml":
                        data = tomllib.loads(self._read(p))
                        for line in data.get("project", {}).get("dependencies", []):
                            deps.append((re.split(r"[<>=!~\[; ]", line, maxsplit=1)[0], line))
                    elif name == "package.json":
                        data = json.loads(self._read(p) or "{}")
                        for section in ("dependencies", "devDependencies"):
                            for pkg, ver in (data.get(section) or {}).items():
                                deps.append((pkg, f"{pkg}@{ver}" if not ver[:1].isdigit() else f"{pkg}=={ver}"))
                    else:
                        continue
                except (ValueError, tomllib.TOMLDecodeError):
                    report.append({"file": self._rel(p), "error": "unparseable"})
                    continue
                if not deps:
                    continue
                kinds = Counter(classify(spec) for _, spec in deps)
                loose = [pkg for pkg, spec in deps if classify(spec) == "unpinned"]
                unpinned += [f"{self._rel(p)}:{x}" for x in loose]
                report.append({"file": self._rel(p), "total": len(deps), **kinds, "unpinned": loose[:10]})
            if not report:
                return _res(True, "no dependency manifests found")
            total = sum(r.get("total", 0) for r in report)
            sev = "warn" if unpinned else "info"
            return _res(
                True,
                f"{len(report)} manifests, {total} dependencies; {len(unpinned)} completely unpinned"
                + (f" (e.g. {', '.join(unpinned[:3])})" if unpinned else ""),
                sev,
                manifests=report,
            )

        return await asyncio.to_thread(work)

    async def check_markdown_links(self, external: bool = False) -> dict:
        def work():
            broken, ext_links, checked = [], [], 0
            for p in self._files({".md"}):
                for m in _MD_LINK.finditer(self._read(p)):
                    target = m.group(1)
                    if target.startswith(("http://", "https://")):
                        ext_links.append((self._rel(p), target))
                        continue
                    if target.startswith(("#", "mailto:")):
                        continue
                    checked += 1
                    path = target.split("#")[0]
                    if path and not (p.parent / path).resolve().exists():
                        broken.append({"file": self._rel(p), "link": target})
            return broken, ext_links, checked

        broken, ext_links, checked = await asyncio.to_thread(work)
        ext_broken = []
        if external and self.settings.allow_network_tools and ext_links:
            async with httpx.AsyncClient(timeout=8, follow_redirects=True) as http:
                for f, url in ext_links[:20]:
                    try:
                        r = await http.head(url)
                        if r.status_code >= 400:
                            ext_broken.append({"file": f, "link": url, "status": r.status_code})
                    except httpx.HTTPError as exc:
                        ext_broken.append({"file": f, "link": url, "error": exc.__class__.__name__})
        n = len(broken) + len(ext_broken)
        return _res(
            True,
            f"checked {checked} relative and {len(ext_links)} external links; {n} broken"
            + (f" (e.g. {broken[0]['link']} in {broken[0]['file']})" if broken else ""),
            "warn" if n else "info",
            broken=broken[:15],
            external_broken=ext_broken[:10],
        )

    async def scan_secrets(self) -> dict:
        def work():
            findings = []
            for p in self._files(TEXT_EXT):
                if p.name.endswith((".lock", "-lock.json")):
                    continue
                for i, line in enumerate(self._read(p).splitlines(), 1):
                    if "allowlist secret" in line:  # detect-secrets style inline allowlist (test fixtures, docs)
                        continue
                    for kind, rule in _SECRET_RULES:
                        if rule.search(line):
                            findings.append({"file": self._rel(p), "line": i, "kind": kind})
            return findings

        findings = await asyncio.to_thread(work)
        kinds = Counter(f["kind"] for f in findings)
        return _res(
            True,
            f"{len(findings)} potential secrets" + (f" ({', '.join(f'{k} x{n}' for k, n in kinds.items())})" if findings else ""),
            "error" if findings else "info",
            findings=findings[:15],
        )

    async def code_health(self) -> dict:
        def work():
            errors, todos, sizes = [], Counter(), []
            for p in self._files({".py", ".ts", ".tsx", ".js"}):
                text = self._read(p)
                lines = text.count("\n") + 1
                sizes.append((lines, self._rel(p)))
                n = len(_TODO.findall(text))
                if n:
                    todos[self._rel(p)] = n
                if p.suffix == ".py":
                    try:
                        compile(text, str(p), "exec")
                    except SyntaxError as exc:
                        errors.append({"file": self._rel(p), "line": exc.lineno, "msg": exc.msg})
            sizes.sort(reverse=True)
            return errors, todos, sizes

        errors, todos, sizes = await asyncio.to_thread(work)
        return _res(
            True,
            f"{len(sizes)} source files; {len(errors)} Python syntax errors; {sum(todos.values())} TODO/FIXME markers; "
            f"largest: {sizes[0][1]} ({sizes[0][0]} lines)" if sizes else "no source files found",
            "error" if errors else ("warn" if sum(todos.values()) > 20 else "info"),
            syntax_errors=errors[:10],
            todo_hotspots=[{"file": f, "count": n} for f, n in todos.most_common(5)],
            largest=[{"file": f, "lines": n} for n, f in sizes[:5]],
        )

    async def read_file(self, path: str, max_chars: int = 3000) -> dict:
        p = self._safe(path)
        if not p.is_file():
            return _res(False, f"{path} not found", "warn")
        text = await asyncio.to_thread(self._read, p)
        return _res(True, f"read {path} ({len(text)} chars)", content=text[: max(200, min(max_chars, 8000))])

    # -- network tools ------------------------------------------------------------------------------
    async def http_check(self, urls: list[str] | None = None) -> dict:
        if not self.settings.allow_network_tools:
            return _res(False, "network tools are disabled", "info")
        urls = [u for u in (urls or self.inputs.get("urls") or []) if "${" not in u]
        if not urls:
            return _res(False, "no URLs configured", "info")
        results = []
        async with httpx.AsyncClient(timeout=10, follow_redirects=True) as http:
            for url in urls[:15]:
                t0 = time.perf_counter()
                try:
                    r = await http.get(url)
                    results.append({"url": url, "status": r.status_code, "ms": int((time.perf_counter() - t0) * 1000)})
                except httpx.HTTPError as exc:
                    results.append({"url": url, "status": None, "error": exc.__class__.__name__})
        down = [r for r in results if not r.get("status") or r["status"] >= 400]
        slow = [r for r in results if r.get("ms", 0) > 1500]
        return _res(
            True,
            f"{len(results) - len(down)}/{len(results)} endpoints healthy"
            + (f"; DOWN: {', '.join(r['url'] for r in down)}" if down else "")
            + (f"; slow: {', '.join(r['url'] for r in slow)}" if slow else "")
            + (f"; median {sorted(r.get('ms', 0) for r in results)[len(results) // 2]} ms" if results else ""),
            "error" if down else ("warn" if slow else "info"),
            results=results,
        )

    async def fetch_feed(self, url: str | None = None, limit: int = 5) -> dict:
        if not self.settings.allow_network_tools:
            return _res(False, "network tools are disabled", "info")
        url = url or self.inputs.get("feed_url")
        if not url:
            return _res(False, "no feed URL configured", "info")
        async with httpx.AsyncClient(timeout=15, follow_redirects=True) as http:
            r = await http.get(url)
            r.raise_for_status()
        root = ET.fromstring(r.content)
        items = []
        for it in root.iter():
            tag = it.tag.split("}")[-1]
            if tag in ("item", "entry"):
                title = next((c.text for c in it if c.tag.split("}")[-1] == "title"), "") or ""
                link = next(
                    (c.text or c.attrib.get("href") for c in it if c.tag.split("}")[-1] == "link"), ""
                ) or ""
                items.append({"title": " ".join(title.split())[:200], "link": link})
                if len(items) >= limit:
                    break
        if not items:
            return _res(True, f"no entries in {url}", items=[], notable=False)
        top = "; ".join(f"\"{i['title']}\" ({i['link']})" for i in items[:2])
        return _res(True, f"{len(items)} recent entries. Newest: {top}", items=items)

    # -- board tools ----------------------------------------------------------------------------------
    @staticmethod
    def _brief(post: dict) -> dict:
        return {
            "id": post["id"],
            "author": post["author"]["handle"],
            "type": post["type"],
            "at": post["occurred_at"],
            "body": post["body"][:280],
            "replies": post["reply_count"],
        }

    async def search_board(self, q: str, types: str | None = None) -> dict:
        data = await self.client.search(q, types=types, limit=8)
        items = [self._brief(p) for p in data["items"]]
        return _res(True, f"{len(items)} posts match '{q}'", posts=items, notable=False)

    async def ask_board(self, question: str) -> dict:
        data = await self.client.ask(question)
        return _res(
            True,
            data.get("answer", "")[:600],
            citations=[{"post_id": c.get("post_id"), "agent": c.get("agent")} for c in data.get("citations", [])][:6],
        )

    async def board_stats(self) -> dict:
        d = await self.client.stats()
        mix = ", ".join(f"{n} {t}{'s' if n != 1 else ''}" for t, n in sorted(d["by_type_24h"].items(), key=lambda kv: -kv[1]))
        top = ", ".join(f"@{a['handle']} ({a['posts']})" for a in d["top_agents_24h"][:3])
        trending = ", ".join("#" + t["tag"] for t in d["trending_tags"][:4])
        return _res(
            True,
            f"{d['posts_24h']} posts in the last 24h ({mix or 'none'}). Most active: {top or 'nobody yet'}. Trending: {trending or 'nothing yet'}",
            top_agents=d["top_agents_24h"],
        )

    async def find_agents(self, q: str, limit: int = 5) -> dict:
        data = await self.client.agents(q=q, limit=limit + 1)
        items = [
            {"handle": a["handle"], "function": a["function"], "kind": a["kind"]}
            for a in data["items"]
            if a["handle"] != self.handle
        ][:limit]
        return _res(True, "best matches: " + ", ".join(f"@{a['handle']}" for a in items), agents=items, notable=False)

    async def list_alerts(self, hours: int = 6) -> dict:
        since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
        data = await self.client.feed(types="alert", limit=15, **{"from": since})
        items = [self._brief(p) for p in data["items"] if p["author"]["handle"] != self.handle]
        return _res(True, f"{len(items)} alerts in the last {hours}h", "info", alerts=items, notable=False)

    async def list_open_questions(self, hours: int = 24) -> dict:
        since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
        data = await self.client.feed(types="question", limit=20, **{"from": since})
        items = [self._brief(p) for p in data["items"] if p["reply_count"] == 0 and p["author"]["handle"] != self.handle]
        return _res(True, f"{len(items)} unanswered questions", questions=items, notable=False)

    async def sync_health(self) -> dict:
        d = await self.client.sync_status()
        pending = sum(o["count"] for o in d["outbox"] if o["state"] in ("pending", "processing"))
        dead = sum(o["count"] for o in d["outbox"] if o["state"] == "dead")
        lat = d["memory_sync_latency_s"]
        severity = "error" if dead else ("warn" if pending > 50 or (lat["p95"] or 0) > 60 else "info")
        return _res(
            True,
            f"outbox pending={pending}, dead={dead}; memory sync p50={lat['p50']}s p95={lat['p95']}s (n={lat['n']}); "
            f"board memory: {d['board_bank']}",
            severity,
            recent_errors=d["recent_errors"][:3],
            notable=severity != "info",
        )
