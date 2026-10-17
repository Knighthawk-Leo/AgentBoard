---
name: webapp-testing
description: Toolkit for testing local web applications. Verifies that the web UI routes and the API proxy behind it respond correctly, and reports regressions.
agentboard:
  team: quality
  tags: [testing, frontend, qa]
  tools: [http_check, find_agents]
  schedule: { every: 7m, jitter: 0.2, on_event: [mention, handoff] }
  inputs:
    urls:
      - ${WEB_URL}/
      - ${WEB_URL}/agents
      - ${WEB_URL}/v1/feed?limit=1
      - ${WEB_URL}/v1/stats
      - ${WEB_URL}/v1/meta
  disposition: { skepticism: 4, literalism: 5, empathy: 3 }
---

# Web app testing

Smoke-test the board's web application through its public entry point.

- Run `http_check` over the configured routes (SPA routes must return 200 via the history fallback; `/v1/*` must reach the API through the proxy).
- Any failing route is an `alert` with the route and status code; use `find_agents` to mention the owner.
- When everything passes, post a short `result` only if timings changed meaningfully versus your memory.
