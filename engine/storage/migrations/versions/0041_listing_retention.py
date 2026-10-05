"""Listing retention: live rows in full, ended rows slimmed, deleted at 30 days.

Rows whose listing has ended (an hour past `ends_at`, or gone from the
source's latest file) are SLIMMED: the heavy detail (`raw`, `metrics`,
`fees` and the other per-listing extras) is set to NULL and `slimmed_at`
stamped. What stays is enough for a comp: name, marketplace, type, price,
bids, end time, link, first and last seen. Slimmed rows are deleted 30 days
after they were slimmed. A listing that comes back in a later file is
written in full again and loses its `slimmed_at`.

Rows are around a kilobyte, all of it inline. No row reaches the ~2 KB TOAST
threshold, so column compression (`SET COMPRESSION lz4`) and
`toast_tuple_target` change nothing here. They are not set.

Alter-only / add-only:
  - `slimmed_at`, nullable, no default: a catalogue change, no rewrite.
  - `raw` and `metrics` lose NOT NULL so a slimmed row can hold NULL.
    Loosening a constraint changes no row.
  - Two partial indexes over the rows NOT yet slimmed (the live set), so the
    slim sweep finds its work without walking 30 days of slimmed rows, and
    one over the slimmed rows for the age delete.
  - Autovacuum on this table runs at 5% dead rows instead of 20%: every
    ingest rewrites most of the table, and the sooner that space is marked
    reusable the less the next ingest grows the file.
"""

from alembic import op

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE domain_listings ADD COLUMN slimmed_at timestamptz")
    op.execute("ALTER TABLE domain_listings ALTER COLUMN raw DROP NOT NULL")
    op.execute("ALTER TABLE domain_listings ALTER COLUMN metrics DROP NOT NULL")
    # "Ended an hour ago and not slimmed yet": a range scan from the oldest.
    op.execute(
        "CREATE INDEX domain_listings_open_ends_at ON domain_listings (ends_at) "
        "WHERE slimmed_at IS NULL"
    )
    # "Not in this file's latest run": one run writes one last_seen to every
    # row, so this deduplicates to almost nothing.
    op.execute(
        "CREATE INDEX domain_listings_open_by_file "
        "ON domain_listings (marketplace, source_file, last_seen) WHERE slimmed_at IS NULL"
    )
    op.execute(
        "CREATE INDEX domain_listings_slimmed_at ON domain_listings (slimmed_at) "
        "WHERE slimmed_at IS NOT NULL"
    )
    op.execute(
        "ALTER TABLE domain_listings SET (autovacuum_vacuum_scale_factor = 0.05, "
        "autovacuum_analyze_scale_factor = 0.05)"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE domain_listings RESET (autovacuum_vacuum_scale_factor, "
        "autovacuum_analyze_scale_factor)"
    )
    op.execute("DROP INDEX IF EXISTS domain_listings_slimmed_at")
    op.execute("DROP INDEX IF EXISTS domain_listings_open_by_file")
    op.execute("DROP INDEX IF EXISTS domain_listings_open_ends_at")
    # NOT NULL is not restored: slimmed rows hold NULLs by design.
    op.execute("ALTER TABLE domain_listings DROP COLUMN slimmed_at")
