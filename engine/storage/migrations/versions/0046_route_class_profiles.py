"""Learned routes per (domain, route class), and a direct re-probe on a clock.

A domain's learned route — needs an exit or not, which type, the floor, the
breaker — was one set of columns per domain, so a lesson from one kind of
request was applied to every other kind on the domain (see
engine/core/route_class.py).

- `domain_route_profiles` holds the learned state for every class except
  `page`. `page` keeps living in `domain_profiles`, unchanged, so nothing that
  was learned is lost or moved. A class with no row starts from the defaults.
- `domain_profiles.direct_probed_at` / `domain_route_profiles.direct_probed_at`:
  when a flagged route was last tried direct (or first flagged). A route that
  is rarely used never reached the every-Nth-success re-probe, so a temporary
  rate limit kept it on a paid exit indefinitely. NULL on a flagged row means
  "never re-proved": the next request re-probes it once.
- `fetch_log.route_class`: which class each attempt was for, so the breaker's
  failure window is judged per class. NULL is a row written before this, read
  as `page`.

Add-only: one new table and two nullable columns. Adding a nullable column
with no default does not rewrite the table.
"""

from alembic import op

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS domain_route_profiles (
            domain               text NOT NULL,
            route_class          text NOT NULL,

            min_working_tier     text NOT NULL DEFAULT 'http',
            requires_proxy       boolean NOT NULL DEFAULT false,
            required_proxy_type  text,
            detected_waf         text,

            success_count        bigint NOT NULL DEFAULT 0,
            failure_count        bigint NOT NULL DEFAULT 0,
            block_count          bigint NOT NULL DEFAULT 0,

            avg_content_length   integer,
            stdev_content_length integer,

            circuit_open_until   timestamptz,
            circuit_opens        integer NOT NULL DEFAULT 0,
            climbs_above_floor   integer NOT NULL DEFAULT 0,
            blocks_at_floor      integer NOT NULL DEFAULT 0,

            avg_success_ms       integer,
            stdev_success_ms     integer,
            timed_success_count  integer NOT NULL DEFAULT 0,

            direct_probed_at     timestamptz,
            last_success_at      timestamptz,
            last_block_at        timestamptz,
            created_at           timestamptz NOT NULL DEFAULT now(),
            updated_at           timestamptz NOT NULL DEFAULT now(),

            PRIMARY KEY (domain, route_class)
        )
        """
    )
    op.execute("DROP TRIGGER IF EXISTS trg_domain_route_profiles_updated ON domain_route_profiles")
    op.execute(
        "CREATE TRIGGER trg_domain_route_profiles_updated BEFORE UPDATE ON domain_route_profiles "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )
    op.execute("ALTER TABLE domain_profiles ADD COLUMN IF NOT EXISTS direct_probed_at timestamptz")
    op.execute("ALTER TABLE fetch_log ADD COLUMN IF NOT EXISTS route_class text")


def downgrade() -> None:
    op.execute("ALTER TABLE fetch_log DROP COLUMN IF EXISTS route_class")
    op.execute("ALTER TABLE domain_profiles DROP COLUMN IF EXISTS direct_probed_at")
    op.execute("DROP TABLE IF EXISTS domain_route_profiles")
