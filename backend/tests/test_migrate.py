"""migrate.matview_migrations: pure detection of matview-touching migrations
(Finding A2 -- CREATE MATERIALIZED VIEW always resets ownership to whoever
runs the DDL, silently breaking sfr_writer's REFRESH grant; see
deploy/db/roles.sql and runner._handle_matview_ownership). No DB needed --
these read real migration files off disk."""
from sfrentals import migrate


def test_detects_known_matview_migrations():
    hits = migrate.matview_migrations([
        "0021_dedupe_neighborhood_stats",  # DROP+CREATE mv_neighborhood_stats
        "0029_beds_bucket_index",          # plain index, no matview
    ])
    assert hits == ["0021_dedupe_neighborhood_stats"]


def test_ignores_migrations_that_only_drop_a_matview():
    # 0026 DROPs mv_price_trends outright (no CREATE) -- still matview DDL,
    # still worth flagging since it changes matview-owning surface.
    hits = migrate.matview_migrations(["0026_drop_price_trends_matview"])
    assert hits == ["0026_drop_price_trends_matview"]


def test_empty_and_non_matview_input_returns_no_hits():
    assert migrate.matview_migrations([]) == []
    assert migrate.matview_migrations(["0029_beds_bucket_index"]) == []


def test_unknown_version_is_skipped_not_errored():
    # Defensive: a version string with no matching file on disk shouldn't
    # raise (e.g. a future caller passing an already-rolled-back version).
    assert migrate.matview_migrations(["does_not_exist"]) == []
