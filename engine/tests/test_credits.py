"""Credit rules — the cases any other pricer of the same table must agree on."""

from __future__ import annotations

from engine.core.credits import DEFAULT_COSTS, credits_for, key_for
from engine.core.models import Cost

CASES = [
    (Cost(tier="http", proxy_bytes=0), 1),
    (Cost(tier="impersonate", proxy_bytes=0), 1),
    (Cost(tier="impersonate", proxy_bytes=4096, proxy_used=True), 2),
    # Browser-class, split by proxy use like direct/proxied.
    (Cost(tier="browser"), 1),
    (Cost(tier="mobile"), 1),
    (Cost(tier="browser", proxy_bytes=1, proxy_used=True), 9),
    (Cost(tier="stealth_hard", proxy_bytes=9000, proxy_used=True), 9),
    (Cost.from_cache(cache_own=True), 0),
    (Cost.from_cache(), 1),  # unowned defaults to charged, not free
    (Cost(tier="http", pdf_pages=12), 13),
    # Your own row, re-read: still free, PDF surcharge included.
    (Cost(tier="browser", cached=True, cache_own=True, pdf_pages=12), 0),
    # Somebody else's row: a cache hit, but not work this customer paid for.
    (Cost(tier="browser", cached=True, cache_own=False, pdf_pages=12), 1),
]


def test_locked_rules() -> None:
    for cost, expected in CASES:
        assert credits_for(cost) == expected, (cost, expected)


def test_follows_an_edited_table_not_a_constant() -> None:
    table = dict(DEFAULT_COSTS, browser=8)
    assert credits_for(Cost(tier="browser"), table) == 8


def test_key_for_classes() -> None:
    assert key_for(Cost(tier="mobile")) == "browser"
    for tier in ("browser", "stealth", "stealth_hard", "mobile"):
        assert key_for(Cost(tier=tier)) == "browser", tier
        assert key_for(Cost(tier=tier, proxy_bytes=1)) == "browser_proxied", tier
    assert key_for(Cost(tier="http", proxy_bytes=1)) == "proxied"
    assert key_for(Cost(tier="http")) == "direct"
    assert key_for(Cost.from_cache(cache_own=True)) == "cached"
    # The default is NOT own: an unowned row — stored before attribution, or
    # by a monitor with no owner — must charge rather than give away.
    assert key_for(Cost.from_cache()) == "cached_shared"


def test_a_cache_hit_never_costs_more_than_fetching_it_fresh() -> None:
    """Whatever the table says, reading a stored row must not out-price doing
    the work — otherwise the cache is a penalty and callers set maxAge=0."""
    from engine.core.credits import DEFAULT_COSTS

    for tier, proxy_bytes, fresh_key in (
        ("http", 0, "direct"),
        ("stealth_hard", 0, "browser"),
        ("stealth_hard", 50_000, "browser_proxied"),
    ):
        fresh = credits_for(Cost(tier=tier, proxy_bytes=proxy_bytes))
        shared = credits_for(Cost(tier=tier, cached=True))
        own = credits_for(Cost(tier=tier, cached=True, cache_own=True))
        assert own <= shared <= fresh, (tier, own, shared, fresh)
        assert fresh == DEFAULT_COSTS[fresh_key]


def test_the_shared_rate_is_configurable_from_the_desk() -> None:
    """Like every other price. An operator who wants the old free-for-all sets
    it to 0 explicitly; silence still means the default."""
    cost = Cost(tier="stealth_hard", cached=True)

    assert credits_for(cost, {"cached_shared": 0}) == 0
    assert credits_for(cost, {"cached_shared": 3}) == 3
    assert credits_for(cost, {}) == 1, "an absent key must fall back to the default, not to free"


def test_the_browser_split_prices_from_the_operators_table() -> None:
    """The live table overrides the defaults per key. One saved before the split
    (browser = 5, no browser_proxied row) still prices a proxied browser page at
    the default, never at zero; each key is tuned on its own."""
    old_table = {"direct": 1, "proxied": 2, "browser": 5}
    assert (
        credits_for(Cost(tier="stealth", proxy_bytes=10), old_table)
        == DEFAULT_COSTS["browser_proxied"]
    )
    assert credits_for(Cost(tier="stealth"), old_table) == 5

    table = {"browser": 1, "browser_proxied": 24}
    assert credits_for(Cost(tier="browser"), table) == 1
    assert credits_for(Cost(tier="browser", proxy_bytes=10), table) == 24
    # A plain page is untouched by either key.
    assert credits_for(Cost(tier="http"), table) == 1
    assert credits_for(Cost(tier="impersonate", proxy_bytes=10), table) == 2


def test_flat_priced_products_do_not_move_with_the_browser_keys() -> None:
    """Company, leads, the domain report and the other flat units bill from
    their own keys, never from a fetch rung, so re-pricing browser pages
    cannot change them."""
    cheap = {"browser": 1, "browser_proxied": 5}
    dear = {"browser": 50, "browser_proxied": 500}
    for extras in (
        {"company": 1},
        {"lead": 3, "lead_contacts": 2, "lead_person": 1},
        {"domain_quick": 1},
        {"domain_buyer": 1},
        {"domain_deep": 1},
        {"domain": 1},
        {"serp": 1, "serp_ai_overview": 1},
    ):
        cost = Cost(extras=extras)
        assert credits_for(cost, cheap) == credits_for(cost, dear), extras
