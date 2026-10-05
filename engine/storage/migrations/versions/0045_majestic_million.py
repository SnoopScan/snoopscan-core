"""The Majestic Million: today's list, and each listed domain's last 90 days.

Majestic publishes the top 1M domains by referring subnets as one CSV a day,
under CC BY 3.0. The domain report shows a listed domain's rank and referring
subnets, credited to Majestic, and says plainly when a domain is not listed.

- `majestic_million` is the latest list only: one row per domain, replaced
  in one transaction per ingest, so a reader never sees half a list.
- `majestic_million_load` is the UNLOGGED staging table the CSV is copied
  into before that swap. It holds nothing between ingests.
- `majestic_million_history` keeps each domain's global rank for the last 90
  list days as one integer array (NULL for a day it was not listed), starting
  at `first_day`. One row per domain rather than one per domain per day: about
  0.5 GB at 90 days instead of about 9 GB.
- `majestic_million_ingests` records each list loaded, which is also how a
  report knows whether the list has been loaded at all ("not loaded" and "not
  in the top 1M" are different answers).

Add-only: four new tables, nothing existing is touched.
"""

from alembic import op

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS majestic_million (
            domain            text PRIMARY KEY,
            global_rank       integer NOT NULL,
            tld_rank          integer NOT NULL,
            tld               text NOT NULL,
            ref_subnets       integer NOT NULL,
            ref_ips           integer NOT NULL,
            -- The rank in the previous day's list, as the CSV gives it;
            -- NULL for a domain that was not in it.
            prev_global_rank  integer,
            list_date         date NOT NULL
        )
        """
    )
    op.execute(
        """
        CREATE UNLOGGED TABLE IF NOT EXISTS majestic_million_load (
            domain            text NOT NULL,
            global_rank       integer NOT NULL,
            tld_rank          integer NOT NULL,
            tld               text NOT NULL,
            ref_subnets       integer NOT NULL,
            ref_ips           integer NOT NULL,
            prev_global_rank  integer
        )
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS majestic_million_history (
            domain     text PRIMARY KEY,
            first_day  date NOT NULL,
            ranks      integer[] NOT NULL
        )
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS majestic_million_ingests (
            list_date        date PRIMARY KEY,
            source_modified  text,
            rows             integer NOT NULL,
            loaded_at        timestamptz NOT NULL DEFAULT now()
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS majestic_million_ingests")
    op.execute("DROP TABLE IF EXISTS majestic_million_history")
    op.execute("DROP TABLE IF EXISTS majestic_million_load")
    op.execute("DROP TABLE IF EXISTS majestic_million")
