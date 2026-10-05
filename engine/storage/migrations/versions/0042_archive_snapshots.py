"""What each archived homepage capture said, kept for good.

An archived capture never changes: the Wayback Machine's copy of a homepage
at a given second years ago will say the same thing next year. So what the
domain report extracts from one (title, language, description, topic words,
the parked / for-sale / redirect verdicts, where it ended up) is stored once,
keyed by (domain, capture timestamp), and every later report for any customer
reads it instead of asking the archive again. That is what lets the history
scale: the archive allows a single address about 60 requests a minute.

No page HTML is stored, only what was read from it.

Add-only: one new table, nothing existing is touched. IF NOT EXISTS so that a
database given the table ahead of this migration upgrades through it cleanly.

Follows 0041 (listing retention).
"""

from alembic import op

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS archive_snapshots (
            domain          text NOT NULL,
            captured_ts     text NOT NULL,
            source          text NOT NULL DEFAULT 'wayback'
                            CHECK (source IN ('wayback', 'commoncrawl')),
            -- The mid-month date the report asked for; the archive redirects
            -- it to its nearest capture, which may fall in another year.
            pick_ts         text,
            final_url       text NOT NULL,
            archive_status  text,
            status_code     integer,
            redirects_to    text,
            title           text,
            language        text,
            language_source text,
            description     text,
            top_words       text[] NOT NULL DEFAULT '{}',
            word_count      integer NOT NULL DEFAULT 0,
            parked          boolean NOT NULL DEFAULT false,
            for_sale        boolean NOT NULL DEFAULT false,
            markers         text[] NOT NULL DEFAULT '{}',
            page_redirect   text,
            fetched_at      timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (domain, captured_ts)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS archive_snapshots")
