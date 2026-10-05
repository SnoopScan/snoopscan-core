"""Which KIND of request a URL is, so a route learned for one kind stays there.

The engine learns how to reach a site — whether it needs an exit, which type,
the cheapest rung that works, the circuit breaker — and it used to learn all of
it per DOMAIN. One domain serves very different things, and a lesson from one
of them was applied to all of them:

- Unrelated google.com pages could set "requires residential", and Google
  Maps, fetched by the browser rung on the same domain, would go residential
  too. Maps answers near-empty pages there, and those trip the domain's
  breaker for everything else on it.
- A store's /products.json that refuses a datacenter address and answers
  through a residential exit would write that exit into the same fields, so
  every HTML scrape of the store would pay residential too.

So a route is learned per (domain, route class). The classes are few and
decided from the URL alone, before anything is fetched:

    page   an ordinary HTML page. The default, and the class the existing
           domain_profiles columns have always described.
    api    a machine-readable endpoint a platform publishes: products.json,
           /wp-json/, a Store API, GraphQL, a feed, a sitemap.
    maps   the Google Maps application (google.<tld>/maps, maps.google.<tld>).
    serp   a search engine's results page (google.<tld>/search, bing.com/search,
           the DuckDuckGo html/lite pages, Yahoo, Yandex, Baidu).

A class is deliberately coarse. One per URL path would never accumulate enough
evidence to learn anything; one per domain is the bug above. These four are the
places where the same domain has been measured to answer differently.
"""

from __future__ import annotations

from typing import Final
from urllib.parse import urlsplit

PAGE: Final = "page"
API: Final = "api"
MAPS: Final = "maps"
SERP: Final = "serp"

ROUTE_CLASSES: Final = (PAGE, API, MAPS, SERP)

# A feed or other raw XML document, by its URL. Also what caps a request at the
# HTTP tiers (scrape_service): a browser wraps XML in its own viewer.
_FEED_SUFFIXES = (".rss", ".atom", ".xml")
_FEED_SEGMENTS = frozenset({"feed", "rss", "atom"})

# Path pieces that name a platform's own machine-readable endpoint.
_API_SEGMENTS = ("/wp-json/", "/api/", "/graphql", "/ghost/api/")
_API_SUFFIXES = (".json", ".jsonld")


def is_feed_url(url: str) -> bool:
    """A URL whose answer is a feed or other raw XML document.

    Decided from the URL alone, before any fetch, because it chooses the ladder:
    `/r/x/.rss`, `/feed`, `sitemap.xml`, `?format=rss`. A miss costs nothing but
    the old behaviour; a false positive only caps a page at the HTTP tiers.
    """
    parts = urlsplit(url)
    path = parts.path.lower().rstrip("/")
    if path.endswith(_FEED_SUFFIXES):
        return True
    if path.rsplit("/", 1)[-1] in _FEED_SEGMENTS:
        return True
    query = parts.query.lower()
    return any(f"{k}={v}" in query for k in ("format", "feed") for v in ("rss", "atom"))


def _is_google(host: str) -> bool:
    """google.com, www.google.co.uk, google.de — not googleapis or a lookalike."""
    labels = host.split(".")
    if labels and labels[0] in ("www", "maps"):
        labels = labels[1:]
    return len(labels) >= 2 and labels[0] == "google" and len(labels) <= 3


def _is_serp(host: str, path: str) -> bool:
    if _is_google(host):
        return path == "/search" or path.startswith("/search/")
    bare = host.removeprefix("www.")
    if bare == "bing.com":
        return path == "/search" or path.startswith("/search/")
    if bare in ("duckduckgo.com", "html.duckduckgo.com", "lite.duckduckgo.com"):
        return path.startswith(("/html", "/lite")) or bare != "duckduckgo.com"
    if bare.endswith("search.yahoo.com"):
        return path.startswith("/search")
    if bare in ("yandex.com", "yandex.ru"):
        return path.startswith("/search")
    if bare == "baidu.com":
        return path == "/s"
    return False


def route_class_of(url: str) -> str:
    """The route class a URL is learned under. Never raises: `page` on doubt."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return PAGE
    host = (parts.hostname or "").lower().rstrip(".")
    path = parts.path.lower() or "/"
    if _is_google(host) and (host.startswith("maps.") or path.startswith("/maps")):
        return MAPS
    if _is_serp(host, path):
        return SERP
    trimmed = path.rstrip("/")
    query = parts.query.lower()
    if (
        trimmed.endswith(_API_SUFFIXES)
        or any(seg in path + "/" for seg in _API_SEGMENTS)
        or "format=json" in query
        or is_feed_url(url)
    ):
        return API
    return PAGE


__all__ = [
    "API",
    "MAPS",
    "PAGE",
    "ROUTE_CLASSES",
    "SERP",
    "is_feed_url",
    "route_class_of",
]
