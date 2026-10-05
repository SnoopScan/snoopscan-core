"""Domain marketplace listings, and a record of every ingest run.

`domain_listings` holds auction, closeout, sale and drop-list rows, one per
listing per marketplace, normalised to one shape. A listing is keyed on
(marketplace, listing_key): the marketplace's own listing id where it
publishes one, otherwise type + domain + end date, so a name relisted in a
later cycle is a new row and the old one stays as price history.

Rows whose end time has passed are KEPT: they are the comps. A daily job
removes rows older than 180 days by age, and nothing else deletes from here.

`listing_ingest_runs` records every run, including the ones that found the
source unchanged, so "is the data fresh" is a query rather than a guess.

Add-only: two new tables, nothing existing is touched.
"""

from alembic import op

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None

LISTING_TYPES = (
    "expired_auction",
    "closeout",
    "owner_auction",
    "buy_now",
    "make_offer",
    "drop",
    "backorder",
    "other",
)


def upgrade() -> None:
    types = ", ".join(f"'{t}'" for t in LISTING_TYPES)
    op.execute(
        f"""
        CREATE TABLE domain_listings (
            id                bigserial PRIMARY KEY,
            marketplace       text NOT NULL,
            listing_key       text NOT NULL,
            source_listing_id text,
            listing_type      text NOT NULL CHECK (listing_type IN ({types})),
            domain            text NOT NULL,
            tld               text NOT NULL,
            price             numeric(14, 2),
            currency          text NOT NULL DEFAULT 'USD',
            bids              integer,
            reserve_met       boolean,
            buy_now           numeric(14, 2),
            ends_at           timestamptz,
            renewal           numeric(14, 2),
            fees              jsonb,
            url               text,
            age_years         smallint,
            metrics           jsonb NOT NULL DEFAULT '{{}}'::jsonb,
            first_seen        timestamptz NOT NULL DEFAULT now(),
            last_seen         timestamptz NOT NULL DEFAULT now(),
            fetched_at        timestamptz NOT NULL DEFAULT now(),
            source_built_at   timestamptz,
            source_file       text,
            raw               jsonb NOT NULL DEFAULT '{{}}'::jsonb,
            CONSTRAINT domain_listings_key UNIQUE (marketplace, listing_key)
        )
        """
    )
    op.execute("CREATE INDEX domain_listings_domain ON domain_listings (domain)")
    op.execute("CREATE INDEX domain_listings_ends_at ON domain_listings (ends_at)")
    op.execute("CREATE INDEX domain_listings_tld ON domain_listings (tld)")
    op.execute(
        """
        CREATE TABLE listing_ingest_runs (
            id              bigserial PRIMARY KEY,
            source          text NOT NULL,
            source_file     text,
            source_version  text,
            source_built_at timestamptz,
            started_at      timestamptz NOT NULL DEFAULT now(),
            finished_at     timestamptz,
            rows            integer NOT NULL DEFAULT 0,
            status          text NOT NULL DEFAULT 'running'
                CHECK (status IN ('running', 'ok', 'unchanged', 'failed')),
            error           text
        )
        """
    )
    op.execute(
        "CREATE INDEX listing_ingest_runs_source ON listing_ingest_runs (source, started_at DESC)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE listing_ingest_runs")
    op.execute("DROP TABLE domain_listings")
