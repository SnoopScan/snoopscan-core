"""A key made without naming scopes can call the whole API.

The default was scrape, crawl and map, left over from when those were the
endpoints there were. A key created without naming scopes took that default,
and was refused on posts, products and the rest
with FORBIDDEN_SCOPE: a limit nobody had chosen, on a key whose permissions
could not then be edited.

Two things follow, and both are pinned here:

* None means every scope.
* A caller that names its scopes keeps exactly those, an empty list included.
  The keys that must stay narrow (the keyless-trial key, the stdio session
  key) say so themselves rather than leaning on the default.

The refusal itself names the missing scope and how to grant it.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from engine.api import keyless
from engine.api.app import app
from engine.api.scopes import ALL_SCOPES, granted
from engine.core.errors import ErrorCode, ForbiddenScope
from engine.mcp import server as mcp_server
from engine.mcp.errors import explain
from engine.settings import settings
from engine.storage import db
from engine.storage import repositories as repo

TOKEN = "test-internal-token"
H = {"X-Internal-Token": TOKEN}


def test_no_scopes_named_means_every_scope() -> None:
    assert granted(None) == list(ALL_SCOPES)
    for scope in ("posts", "products", "places", "parse"):
        assert scope in granted(None)


def test_named_scopes_are_kept_exactly() -> None:
    assert granted(["scrape"]) == ["scrape"]
    assert granted(["domain", "scrape"]) == ["domain", "scrape"]


def test_an_empty_list_is_a_decision_not_a_request_for_the_default() -> None:
    """`scopes or [...]` turned [] into the default. With the default now
    "everything", that would hand the lot to a caller that asked for nothing."""
    assert granted([]) == []


def test_the_default_is_a_copy() -> None:
    first = granted(None)
    first.append("not-a-scope")
    assert "not-a-scope" not in granted(None)


@pytest.fixture
def written(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    """What create_api_key hands the database, without a database."""
    rows: list[tuple[Any, ...]] = []

    async def fake_execute(sql: str, *args: Any) -> str:
        if "INSERT INTO api_keys" in sql:
            rows.append(args)
        return "OK"

    monkeypatch.setattr(db, "execute", fake_execute)
    return rows


def _scopes_written(rows: list[tuple[Any, ...]]) -> list[str]:
    assert len(rows) == 1, "exactly one key should have been inserted"
    # The fourth bound value: id, key_hash, label, scopes, ...
    return list(rows[0][3])


@pytest.mark.anyio
async def test_the_repository_stores_every_scope_when_none_are_given(
    written: list[tuple[Any, ...]],
) -> None:
    await repo.create_api_key("sk_test_plaintext_1", "local-dev", owner_ref="cust-uuid")
    assert _scopes_written(written) == list(ALL_SCOPES)


@pytest.mark.anyio
async def test_the_repository_stores_a_narrow_key_as_asked(
    written: list[tuple[Any, ...]],
) -> None:
    await repo.create_api_key(
        "sk_test_plaintext_2", "Free tool", owner_ref="free-tool", scopes=["scrape"]
    )
    assert _scopes_written(written) == ["scrape"]


@pytest.mark.anyio
async def test_the_keyless_trial_key_holds_no_scopes(
    written: list[tuple[Any, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """It exists so trial usage has a key to hang off, and is switched off the
    moment it is made. It must not come out of this change holding everything."""

    async def no_row(sql: str, *args: Any) -> None:
        return None

    monkeypatch.setattr(db, "fetchrow", no_row)
    monkeypatch.setattr(keyless, "_trial_key_id", None)

    await keyless.trial_key_id()

    assert _scopes_written(written) == []
    assert written[0][7] == keyless.TRIAL_OWNER


@pytest.mark.anyio
async def test_the_stdio_session_key_stays_on_the_three_it_always_had(
    written: list[tuple[Any, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_row(sql: str, *args: Any) -> None:
        return None

    monkeypatch.setattr(db, "fetchrow", no_row)

    await mcp_server._mcp_api_key_id()

    assert _scopes_written(written) == ["scrape", "crawl", "map"]


def test_the_internal_api_passes_no_scopes_through_as_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The route must not invent a list of its own: None has to reach the
    repository for the default to apply."""
    from engine import settings as settings_mod

    monkeypatch.setattr(settings_mod.get_settings(), "internal_token", TOKEN)
    seen: dict[str, Any] = {}

    async def fake_create(plaintext: str, label: str, **kw: Any) -> str:
        seen.update(kw)
        return "key_123"

    monkeypatch.setattr(repo, "create_api_key", fake_create)
    # An earlier test in this module can leave the Redis client and the pool
    # bound to its own, now-closed loop; the app's shutdown then raises "Event
    # loop is closed". Start it with neither (see test_api_parity.py).
    from engine.core import politeness
    from engine.storage import db

    politeness._redis = None
    db._pool = None
    with TestClient(app) as client:
        r = client.post("/internal/keys", headers=H, json={"owner_ref": "cust", "label": "Prod"})
        assert r.status_code == 201, r.text
        assert seen["scopes"] is None

        r = client.post(
            "/internal/keys",
            headers=H,
            json={"owner_ref": "cust", "label": "Narrow", "scopes": ["scrape"]},
        )
        assert r.status_code == 201, r.text
        assert seen["scopes"] == ["scrape"]


def test_the_refusal_names_the_scope_and_where_to_add_it() -> None:
    exc = ForbiddenScope("posts", "https://snoopscan.com")

    assert exc.code == ErrorCode.FORBIDDEN_SCOPE
    assert exc.http_status == 403
    assert "'posts'" in exc.message
    assert "API Keys → Edit" in exc.message
    assert "https://snoopscan.com/app/keys" in exc.message
    assert exc.detail == {"scope": "posts", "keys_url": "https://snoopscan.com/app/keys"}


def test_the_refusal_follows_the_configured_account_address() -> None:
    exc = ForbiddenScope("parse", "https://staging.example.test/")
    assert "https://staging.example.test/app/keys" in exc.message
    assert "//app/keys" not in exc.message


def test_the_chokepoint_raises_the_refusal_with_the_account_address() -> None:
    import inspect

    from engine.api import deps

    src = inspect.getsource(deps.require_api_key)
    assert "ForbiddenScope(needed, settings.account_url)" in src


def test_an_agent_is_told_the_scope_and_the_screen() -> None:
    text = explain(ForbiddenScope("posts", settings.account_url))

    assert "'posts' scope" in text
    assert "API Keys → Edit" in text
    assert f"{settings.account_url.rstrip('/')}/app/keys" in text
    assert "Retrying will not help" in text
    assert "different URL" not in text
