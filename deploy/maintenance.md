See [`incident.md`](incident.md) #5 for VACUUM/bloat triage if the DB is
growing unexpectedly fast or autovacuum looks behind — this doc is about
row *retention*, not vacuum mechanics.

# Retention: archiving old delisted listings

Closes REVIEW.md P2 (db tuning): keep `listings`/`price_history` lean as delisted
rows accumulate, without destroying data — a listing's detail page is the
surviving record once it's off Craigslist, so aged-out rows are **archived**,
never hard-deleted.

`sfrentals/maintenance.py` moves listings with `delisted_at` older than a
threshold (default 365 days), plus their `price_history`, into
`listings_archive` / `price_history_archive` (migration `0015`) — same columns,
no indexes/FKs, since archived rows aren't on any hot query path. Not wired
into the scrape cycle; run it manually or on a schedule.

```sh
# Dry-run: prints the count, moves nothing (default).
python -m sfrentals.maintenance --days 365

# Actually move the rows.
python -m sfrentals.maintenance --days 365 --apply
```

Nothing qualifies yet — the dataset is only days old — so this is a no-op in
production today, proven with a synthetic backdated row in
`tests/test_maintenance.py`. Add a cron/launchd entry once retention actually
matters, e.g. monthly:

```
0 4 1 * * cd /path/to/SFRentalAnalysis/backend && .venv/bin/python -m sfrentals.maintenance --days 365 --apply >> ~/sfrentals-maintenance.log 2>&1
```
