"""The README's tool list is the server's tool list.

The README is what an agent, a directory and a person read first, and it is
exported with the open core. A list typed out by hand falls behind: newly
registered tools (the domain report, its snapshots, the domain screen) went
missing from every copy of it.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from engine.mcp import server

README = Path(__file__).resolve().parents[2] / "README.md"


def _readme_tools() -> set[str]:
    text = README.read_text(encoding="utf-8")
    section = text.split("### Tools", 1)[1].split("\n## ", 1)[0].split("\n### ", 1)[0]
    return set(re.findall(r"`([a-zA-Z]+)`", section))


@pytest.mark.anyio
async def test_the_readme_names_every_tool_the_server_registers() -> None:
    served = {t.name for t in await server.mcp.list_tools()}
    listed = _readme_tools()
    assert served - listed == set(), f"README is missing: {sorted(served - listed)}"
    assert listed - served == set(), (
        f"README names tools the server lacks: {sorted(listed - served)}"
    )
