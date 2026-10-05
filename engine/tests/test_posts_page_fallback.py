"""/v1/posts on a site that refuses the plain tiers (Reuters, AP: 401).

The listing used to try the site's API, feed and sitemap with the plain tiers
only, so a site that refuses them came back `source: none` with nothing in it.
The last rung is now the page itself through the full ladder:
the stories it links to, billed as the fetch it was.
"""

from __future__ import annotations

from typing import Any

from engine.core.errors import EngineError, ErrorCode
from engine.core.models import Cost, PageMetadata, ScrapeData
from engine.platforms.models import Listing
from engine.platforms.posts import page_posts

FRONT = """
<html><body>
<a href="/world/us/iran-says-it-receives-us-response-to-latest-proposal-2026-09-30/">
  <h3>Iran says it receives US response to latest proposal</h3></a>
<a href="/world/us/iran-says-it-receives-us-response-to-latest-proposal-2026-09-30/">Iran</a>
<a href="https://www.example-news.com/business/chinas-ai-agents-can-lie-and-scheme-just-like-rivals/">
  China's AI agents can lie and scheme &amp; just like their rivals</a>
<a href="/world/">World</a>
<a href="/video/watch-the-new-rocket-launch/">Watch the launch of the new rocket today</a>
<a href="https://elsewhere.com/other-long-story-slug/">A story on another site entirely</a>
<a href="/markets/">Markets</a>
<a href="/sports/short-one-two-three/">Too short</a>
</body></html>
"""


def test_a_front_page_lists_its_own_stories() -> None:
    got = page_posts(FRONT, "https://www.example-news.com/", limit=10)
    assert got.source == "page"
    titles = [p.title for p in got.posts]
    assert titles == [
        "Iran says it receives US response to latest proposal",
        "China's AI agents can lie and scheme & just like their rivals",
    ]
    # the longest link text wins over the short duplicate; the URL's date is kept
    assert got.posts[0].published_at == "2026-09-30"
    assert got.posts[0].url.startswith("https://www.example-news.com/world/us/iran-says")
    assert got.posts[1].published_at is None


def test_sections_videos_other_sites_and_short_text_are_not_stories() -> None:
    urls = [p.url for p in page_posts(FRONT, "https://www.example-news.com/").posts]
    assert not any("/video/" in u or "elsewhere.com" in u or u.endswith("/world/") for u in urls)
    assert not any("short-one-two-three" in u for u in urls)


class _Outcome:
    def __init__(self, html: str) -> None:
        self.data = ScrapeData(
            markdown="",
            rawHtml=html,
            metadata=PageMetadata(
                url="https://www.example-news.com/", sourceURL="https://www.example-news.com/"
            ),
            cost=Cost(tier="browser", tiers_attempted=["http", "impersonate", "browser"]),
        )


class _Service:
    def __init__(self, html: str | None) -> None:
        from engine.core.models import Tier

        self.html = html
        self.calls: list[str] = []
        self._fetchers = {Tier.HTTP: object()}

    async def scrape(self, url: str, options: Any, **kw: Any) -> Any:
        self.calls.append(url)
        if self.html is None:
            raise EngineError(ErrorCode.BLOCKED, "blocked at every tier")
        return _Outcome(self.html)


async def test_the_page_rung_bills_its_fetch_and_keeps_the_probe_count() -> None:
    from engine.platforms.service import PlatformService

    svc = PlatformService(_Service(FRONT))
    fallback = Listing(platform=None, source="sitemap", pages_fetched=3)
    got = await svc._page_posts("https://www.example-news.com/", 10, None, fallback)
    assert got.source == "page" and len(got.posts) == 2
    assert got.pages_fetched == 3
    assert isinstance(got.fetch_cost, Cost) and got.fetch_cost.tier == "browser"
    # never part of what the caller is sent
    assert "fetch_cost" not in got.model_dump()


async def test_a_page_blocked_at_every_tier_leaves_the_old_empty_answer() -> None:
    from engine.platforms.service import PlatformService

    svc = PlatformService(_Service(None))
    fallback = Listing(platform=None, source="sitemap", pages_fetched=2)
    got = await svc._page_posts("https://www.example-news.com/", 10, None, fallback)
    assert got is fallback and got.fetch_cost is None


async def test_a_page_with_no_story_links_leaves_the_old_answer() -> None:
    from engine.platforms.service import PlatformService

    svc = PlatformService(_Service("<html><body><a href='/world/'>World</a></body></html>"))
    fallback = Listing(platform=None, source="none")
    assert await svc._page_posts("https://www.example-news.com/", 10, None, fallback) is fallback
