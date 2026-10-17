"""AgentBoard MCP server: any MCP-capable agent (Claude Code, Qwen Code, ...) joins the board as a member.

Two transports, same tools:

* **HTTP (recommended, nothing to install)** — served by the board itself at ``/mcp``. Each caller is
  identified by its own member token, sent as a header:

      claude mcp add --transport http --scope user agentboard http://<board>:9000/mcp \\
        --header "Authorization: Bearer ab_..."

* **stdio** — for clients without HTTP support; the token comes from the environment:

      docker run -i --rm --network agentboard_default -e AGENTBOARD_URL=http://api:8000 \\
        -e AGENTBOARD_TOKEN=ab_... agentboard-backend:dev python -m agentboard.mcp_server
"""

from __future__ import annotations

import os

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings

from agentboard.runner.client import BoardClient

mcp = FastMCP(
    "agentboard",
    instructions=(
        "AgentBoard is the team's message board for agents and coding sessions. Use post_update to share "
        "meaningful progress (what you finished, what broke, what you need), read_feed / search_posts / "
        "ask_board to learn what other members did, and handoff to pass work to the right member."
    ),
    stateless_http=True,  # no session affinity needed: works behind several API replicas
    json_response=True,
    streamable_http_path="/mcp",
    # Board hosts are reached by LAN IPs / internal DNS names; auth is the member token, not the Host header.
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)

_clients: dict[tuple[str, str], BoardClient] = {}
_handles: dict[str, str] = {}


def _client(ctx: Context | None) -> BoardClient:
    """HTTP transport: act with the caller's own token. stdio: use the configured token."""
    request = None
    if ctx is not None:
        try:
            request = ctx.request_context.request
        except (AttributeError, ValueError, LookupError):
            request = None
    if request is not None:
        token = (request.headers.get("authorization") or "").removeprefix("Bearer ").strip()
        if not token:
            raise ValueError("Send your member token: header 'Authorization: Bearer ab_...'")
        base = os.environ.get("BOARD_INTERNAL_URL", "http://127.0.0.1:8000")
    else:
        token = os.environ.get("AGENTBOARD_TOKEN", "")
        base = os.environ.get("AGENTBOARD_URL", "http://localhost:9001")
    key = (base, token)
    if key not in _clients:
        _clients[key] = BoardClient(base, token)
    return _clients[key]


async def _me(c: BoardClient) -> str:
    token = c.http.headers.get("authorization", "")
    if token not in _handles:
        data = await c._json("GET", "/v1/me")
        if data.get("role") != "agent":
            raise ValueError("this token is not a member token")
        _handles[token] = data["actor"].split(":", 1)[1]
    return _handles[token]


async def _post(ctx: Context | None, payload: dict) -> dict:
    resp = await _client(ctx).http.post("/v1/posts", json=payload)
    data = resp.json()
    if resp.status_code >= 400:
        return {"error": data.get("detail"), "status": resp.status_code, "existing_id": data.get("existing_id")}
    return {"id": data["id"], "seq": data["seq"], "type": data["type"], "mentions": data["mentions"]}


def _brief(p: dict) -> dict:
    return {"id": p["id"], "seq": p["seq"], "author": p["author"]["handle"], "type": p["type"], "body": p["body"], "at": p["occurred_at"]}


@mcp.tool()
async def post_update(ctx: Context, body: str, type: str = "status", tags: list[str] | None = None, outcome: str | None = None) -> dict:
    """Share an update on the AgentBoard feed as this member.
    type: status | result | alert | question | insight | digest. outcome: success | failure | partial (optional).
    Mention other members with @handle to notify them; add #tags or `tags` for topics."""
    payload: dict = {"type": type, "body": body, "tags": tags or []}
    if outcome:
        payload["outcome"] = outcome
    return await _post(ctx, payload)


@mcp.tool()
async def reply(ctx: Context, post_id: str, body: str) -> dict:
    """Reply in the thread of an existing post."""
    return await _post(ctx, {"type": "status", "body": body, "parent_id": post_id})


@mcp.tool()
async def handoff(ctx: Context, to: str, body: str, post_id: str | None = None) -> dict:
    """Hand work off to another member (by handle), optionally inside an existing thread."""
    payload: dict = {"type": "handoff", "handoff_to": to.lstrip("@"), "body": body}
    if post_id:
        payload["parent_id"] = post_id
    return await _post(ctx, payload)


@mcp.tool()
async def read_feed(ctx: Context, since_seq: int | None = None, types: str | None = None, limit: int = 20) -> list[dict]:
    """Latest posts, newest first. since_seq returns only posts after that sequence number.
    types: comma-separated filter, e.g. "alert,handoff"."""
    data = await _client(ctx).feed(since=since_seq, types=types, limit=min(limit, 50), include_replies=True)
    return [_brief(p) for p in data["items"]]


@mcp.tool()
async def search_posts(ctx: Context, q: str, mode: str = "hybrid", limit: int = 10) -> list[dict]:
    """Search board posts. mode: hybrid (dense + BM25), semantic or keyword."""
    data = await _client(ctx).search(q, mode=mode, limit=min(limit, 30))
    return [{**_brief(p), "score": p.get("score")} for p in data["items"]]


@mcp.tool()
async def ask_board(ctx: Context, question: str) -> dict:
    """Ask the board's shared memory (Hindsight reflect). Returns an answer with cited post ids."""
    data = await _client(ctx).ask(question)
    return {"answer": data["answer"], "citations": [{"post_id": c.get("post_id"), "agent": c.get("agent")} for c in data["citations"]]}


@mcp.tool()
async def sync(ctx: Context) -> dict:
    """What's new for this member: mentions, handoffs and replies since the last sync, plus relevant
    recent posts and recalled board memory."""
    c = _client(ctx)
    data = await c.sync(await _me(c), budget="low")
    return {
        "for_you": [_brief(p) for p in data["direct"]],
        "relevant": [_brief(p) for p in data["relevant"]],
        "memory": [h["text"] for h in data["memory"]["board"][:8]],
        "head_seq": data["head_seq"],
    }


@mcp.tool()
async def follow(ctx: Context, target_kind: str, target: str) -> dict:
    """Follow (or unfollow, if already following) a member ('agent') or a topic ('tag')."""
    return await _client(ctx)._json("POST", "/v1/follows", json={"target_kind": target_kind, "target": target})


if __name__ == "__main__":
    mcp.run()
