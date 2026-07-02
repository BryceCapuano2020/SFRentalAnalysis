-- Move-in concessions (soft-market signal + renter filter).
-- Labels + patterns mirror sfrentals/concessions.py (parity asserted in tests);
-- SQL uses `\y` word boundaries where Python uses `\b`. Idempotent throughout.
ALTER TABLE listings ADD COLUMN IF NOT EXISTS concessions text[] NOT NULL DEFAULT '{}';
CREATE INDEX IF NOT EXISTS listings_concessions ON listings USING gin (concessions);

-- Backfill from existing title/body. Recomputes from source text → re-runnable.
UPDATE listings l SET concessions = COALESCE((
  SELECT array_agg(label ORDER BY label)
  FROM (VALUES
    ('month_free',      '\ymonths?\s+free\y|\yfree\s+(month|rent)\y'),
    ('no_deposit',      '\yno\s+(security\s+)?deposit\y'),
    ('reduced_deposit', '\y(reduced|half|low)\s+deposit\y|\ydeposit\s+special\y'),
    ('move_in_special', '\ymove[-\s]?in\s+special\y'),
    ('dollars_off',     '\$\d[\d,]*\s+off\y')
  ) AS p(label, pat)
  WHERE (COALESCE(l.title,'') || ' ' || COALESCE(l.body,'')) ~* p.pat
), '{}');
