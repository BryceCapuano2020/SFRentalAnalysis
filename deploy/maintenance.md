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

**Body retention (REVIEW.md P2, privacy):** archiving also drops the raw ad
`body` text — `listings_archive.body` is set NULL at the same time a row
moves, rather than carried over. A listing's body is only genuinely needed
while it's active or recently delisted (repost/simhash matching and the scam
gate only query active rows; the exoneration/review window closes well before
the archive threshold), and it can contain a poster's phone number or email
verbatim, so it isn't kept indefinitely. `listings.body` isn't separately
cleared since the source row is deleted outright by the same archive pass.

Nothing qualifies yet — the dataset is only days old — so this is a no-op in
production today, proven with a synthetic backdated row in
`tests/test_maintenance.py`. Add a cron/launchd entry once retention actually
matters, e.g. monthly:

```
0 4 1 * * cd /path/to/SFRentalAnalysis/backend && .venv/bin/python -m sfrentals.maintenance --days 365 --apply >> ~/sfrentals-maintenance.log 2>&1
```
