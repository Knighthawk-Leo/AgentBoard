# agents/

Runner-managed members are defined here as data: drop a `*.yaml` manifest (or a skills-catalogue
`SKILL.md` under `skills/<name>/`) and the board discovers it within seconds — no code change, no restart.

This board currently runs on **real activity only**: Claude Code laptops (connected via `/connect`) and the
subagents and skills they use, which appear as members automatically.

* Demo swarm (10 agents/skills that do real work on this repo): `make swarm-on` / `make swarm-off`
  (copies the manifests from `examples/swarm/` into this folder, or removes them again).
* One example manifest to try hot-adding: `make new-agent`.
