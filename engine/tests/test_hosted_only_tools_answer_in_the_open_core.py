"""In the published core, every hosted-only agent tool answers, never crashes.

The open core ships without the lead-gen pipeline, the platform shortcuts and
the domain buyer's report.
Each tool must say "not available on this deployment" when its module is
missing, rather than import it unguarded (as findContacts once did) and raise.
The modules are hidden here the way the export hides them: the import fails.
"""

from __future__ import annotations

import sys

import pytest

from engine.mcp import server

HIDDEN = (
    "engine.leadgen",
    "engine.leadgen.discovery",
    "engine.leadgen.firmographics",
    "engine.leadgen.hiring",
    "engine.leadgen.people",
    "engine.leads",
    "engine.leads.models",
    "engine.platforms",
    "engine.platforms.service",
    "engine.core.domain_report",
    "engine.api.routes.domain_report",
)


@pytest.fixture
def open_core(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in HIDDEN:
        monkeypatch.setitem(sys.modules, name, None)
        # `from engine.core import domain_report` reads the attribute an
        # earlier import left on the parent package before it looks in
        # sys.modules, so hiding the module alone does not hide it.
        parent, _, child = name.rpartition(".")
        if parent in sys.modules and sys.modules[parent] is not None:
            monkeypatch.delattr(sys.modules[parent], child, raising=False)
    monkeypatch.setattr(server, "_credits_refusal", lambda: None)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("tool", "kwargs"),
    [
        ("findContacts", {"url": "https://example.com"}),
        ("company", {"url": "https://example.com"}),
        ("people", {"company": "Example"}),
        ("hiring", {"url": "https://example.com"}),
        ("findLeads", {"who": "roofers", "where": "Houston, TX"}),
        ("listProducts", {"url": "https://shop.example.com"}),
        ("listPosts", {"url": "https://blog.example.com"}),
        ("domainReport", {"url": "example.com"}),
        ("domainSnapshots", {"url": "example.com"}),
        ("domainScreen", {"names": ["example.com"]}),
    ],
)
async def test_a_hosted_only_tool_says_so(open_core: None, tool: str, kwargs: dict) -> None:
    fn = getattr(server, tool)
    fn = getattr(fn, "fn", fn)
    out = await fn(**kwargs)
    assert "not available on this deployment" in out, out
