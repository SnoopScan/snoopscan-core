"""What a flat-priced call actually did, kept beside what it was charged.

The domain report is sold at one price per depth (`domain_quick`,
`domain_buyer`, `domain_deep`), so its usage event carries one billed unit and
nothing else. What sits under that price varies a great deal: how many linking
pages were re-read and at which tier, how many proxy bytes they cost, how many
archive requests and snapshot reads it took. That is the operator's cost, and the margin
on a flat price is only visible if it is kept.

`work` holds it as JSON. It is never priced: credits come from `credits` alone.

Add-only: one nullable column, nothing existing is touched. IF NOT EXISTS so a
database given the column ahead of the merge upgrades through this cleanly.
"""

from alembic import op

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE usage_events ADD COLUMN IF NOT EXISTS work jsonb")


def downgrade() -> None:
    op.execute("ALTER TABLE usage_events DROP COLUMN IF EXISTS work")
