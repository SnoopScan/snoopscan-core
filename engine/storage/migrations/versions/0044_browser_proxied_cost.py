"""Split the browser-class price by proxy use: add the `browser_proxied` row.

Every browser-class page used to bill `browser`, whether it went out through a
residential exit or not. The exit is what costs: compute without one is cheap,
while bandwidth through one costs around two orders of magnitude more per
page. `credits.key_for` now bills a browser-class
page with proxy bytes as `browser_proxied` (default 5) and one without as
`browser` (default 1).

This only backfills the new row, and only where the table is already
populated (as 0009 did), so the price shows rather than a gap. It
does NOT touch the existing `browser` row: that is the operator's price, and
a migration that rewrote it would change what customers pay on deploy. Until
the operator sets `browser` to 1,
a live table keeps charging its saved `browser` price for pages with no exit,
and `browser_proxied` at 5 for pages with one, so nothing gets dearer.

Revision ID: 0044
Revises: 0043
"""

from __future__ import annotations

from alembic import op

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        INSERT INTO credit_costs (key, credits, updated_at)
        SELECT 'browser_proxied', 5, now()
        WHERE EXISTS (SELECT 1 FROM credit_costs)
        ON CONFLICT (key) DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM credit_costs WHERE key = 'browser_proxied'")
