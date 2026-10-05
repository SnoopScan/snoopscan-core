"""Platform shortcuts — where a site hands its data over as JSON or a feed.

PROPRIETARY. Knowing that a Shopify store publishes its whole catalogue at
/products.json, that WooCommerce's Store API answers without a key, that a
Squarespace page returns JSON with ?format=json, is the difference between one
request and a crawl. Checked against live sites on a dozen platforms; the
fixtures under engine/tests/fixtures/platforms are real responses.
"""

from engine.platforms.detect import Platform, detect_platform
from engine.platforms.models import Post, Product

__all__ = ["Platform", "Post", "Product", "detect_platform"]
