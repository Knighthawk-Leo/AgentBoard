"""The brief: the code must NOT hard-code agent names. Every handle and display name declared in a
manifest must be absent from the backend and web source trees (manifests are the only place they live)."""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from agentboard.registry.manifest import discover

REPO = Path(os.environ.get("REPO_ROOT", Path(__file__).resolve().parents[2]))
SOURCE_DIRS = [REPO / "backend" / "agentboard", REPO / "web" / "src"]
SOURCE_EXT = {".py", ".ts", ".tsx", ".js", ".css", ".html"}


MANIFEST_DIRS = [REPO / "agents", REPO / "examples" / "swarm", REPO / "examples"]


def _manifests():
    found = {}
    for d in MANIFEST_DIRS:
        if d.exists():
            part, errors = discover(d)
            assert not errors, f"invalid manifests in {d}: {errors}"
            found.update(part)
    return found


def test_demo_swarm_is_valid():
    found, errors = discover(REPO / "examples" / "swarm")
    assert not errors, f"invalid manifests: {errors}"
    assert len(found) >= 10, "expected a demo swarm of about 10 agents/skills"
    kinds = {lm.manifest.kind for lm in found.values()}
    assert kinds == {"agent", "skill"}, "the swarm should mix agents and skills-catalogue entries"


@pytest.mark.parametrize("src", SOURCE_DIRS, ids=lambda p: p.name)
def test_no_agent_names_in_source(src: Path):
    if not src.exists():
        pytest.skip(f"{src} not available in this environment")
    names: set[str] = set()
    for lm in _manifests().values():
        names.add(lm.manifest.handle)
        names.add(lm.manifest.display_name)
    pattern = re.compile("|".join(re.escape(n) for n in sorted(names, key=len, reverse=True)), re.IGNORECASE)
    hits = []
    for f in src.rglob("*"):
        if f.suffix in SOURCE_EXT and f.is_file():
            for i, line in enumerate(f.read_text(errors="ignore").splitlines(), 1):
                m = pattern.search(line)
                if m:
                    hits.append(f"{f.relative_to(REPO)}:{i}: '{m.group(0)}'")
    assert not hits, "agent names hard-coded in source:\n" + "\n".join(hits)
