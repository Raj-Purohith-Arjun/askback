"""The README is the product page: it speaks to a user, and its links go somewhere.

Finding IDs and plan step numbers mean nothing to someone who has just arrived, and a
pass count read off a front page is taken for a score. Both live in `docs/`.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
REPO = "https://github.com/Raj-Purohith-Arjun/askback/blob/main/"
AGENTS = "## Tested against real agents"


def _anchors(text: str) -> set[str]:
    """Heading anchors as GitHub makes them, for the headings these documents use."""
    prose = re.sub(r"^```.*?^```", "", text, flags=re.S | re.M)
    headings = re.findall(r"^#{1,6} +(.+?) *$", prose, flags=re.M)
    return {re.sub(r"[^\w\- ]", "", h.lower()).replace(" ", "-") for h in headings}


def test_it_names_no_finding_and_no_plan_step() -> None:
    # Over the whole file, link targets included. Not caught: either one inside a heading
    # anchor, which GitHub writes in lower case and without the dot.
    assert re.findall(r"(?<![A-Za-z0-9])F\d{1,3}(?![A-Za-z0-9])", README) == []
    assert re.findall(r"(?i)\bsteps?[ _-]+`?\d+\.\d+\w*", README) == []


def test_the_agents_section_gives_no_pass_or_fail_counts() -> None:
    assert AGENTS in README
    section = README.split(AGENTS, 1)[1].split("\n## ", 1)[0]
    assert "docs/VALIDATION.md" in section and "docs/FINDINGS.md" in section
    counts = r"(?i)\d+\s+(?:of\s+\d+\s+)?(?:\w+\s+)?(?:passed|passes|passing|failed|failures|errored|unmeasured)"
    assert re.findall(counts, section) == []


def test_its_links_into_the_repository_resolve() -> None:
    links = re.findall(re.escape(REPO) + r"([^)\"\s]+)", README)
    assert links, "no repository link found, so nothing was checked"
    for link in links:
        path, _, anchor = link.partition("#")
        target = ROOT / path
        assert target.exists(), link
        if anchor:
            assert anchor in _anchors(target.read_text(encoding="utf-8")), link


def test_it_says_which_release_the_example_action_runs() -> None:
    (major,) = re.findall(r"askback-action@(v\d+)\n", README)
    assert f"`@{major}` runs askback" in README


def test_the_roadmap_agrees_on_the_action_and_the_systems_run() -> None:
    roadmap = (ROOT / "docs" / "ROADMAP.md").read_text(encoding="utf-8")
    (major,) = re.findall(r"askback-action@(v\d+)\n", README)
    assert f"The Action is now at `{major}`" in roadmap
    assert f'"{AGENTS.removeprefix("## ")}"' in roadmap
    rows = [line for line in roadmap.splitlines() if line.startswith("|")]
    for name in ("Ollama", "Open WebUI", "PrivateGPT", "Onyx", "Dify", "AnythingLLM"):
        assert any(line.startswith((f"| [{name}]", f"| {name}")) for line in rows), name
