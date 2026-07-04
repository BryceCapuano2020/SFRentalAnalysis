-- Content fingerprints as stored SIGNALS (no blocking policy yet; a later commit
-- consumes them). Scam rings repost one template body / stolen photos across
-- neighborhoods & prices; per-listing rules can't see that, corpus-level
-- fingerprints can. body_simhash = 64-bit simhash of the body; image_hashes =
-- perceptual dhashes of the first listing photos. Idempotent (IF NOT EXISTS).
ALTER TABLE listings
  ADD COLUMN IF NOT EXISTS body_simhash bigint,
  ADD COLUMN IF NOT EXISTS image_hashes bigint[] NOT NULL DEFAULT '{}';

-- Four 16-bit bands of body_simhash for near-dup (Hamming<=3) blocking: by
-- pigeonhole two hashes within Hamming 3 must agree on >=1 of the 4 bands, so an
-- indexed equality on any band is a lossless prefilter for the exact-hamming pass
-- (avoids a full-table hamming scan). Sign-safe: body_simhash is a signed bigint,
-- but & 65535 keeps only the low 16 bits after the shift, which are identical
-- whether >> sign-extends or not.
ALTER TABLE listings
  ADD COLUMN IF NOT EXISTS sh_band0 integer GENERATED ALWAYS AS ((body_simhash & 65535)::integer) STORED,
  ADD COLUMN IF NOT EXISTS sh_band1 integer GENERATED ALWAYS AS (((body_simhash >> 16) & 65535)::integer) STORED,
  ADD COLUMN IF NOT EXISTS sh_band2 integer GENERATED ALWAYS AS (((body_simhash >> 32) & 65535)::integer) STORED,
  ADD COLUMN IF NOT EXISTS sh_band3 integer GENERATED ALWAYS AS (((body_simhash >> 48) & 65535)::integer) STORED;

CREATE INDEX IF NOT EXISTS listings_sh_band0 ON listings (sh_band0);
CREATE INDEX IF NOT EXISTS listings_sh_band1 ON listings (sh_band1);
CREATE INDEX IF NOT EXISTS listings_sh_band2 ON listings (sh_band2);
CREATE INDEX IF NOT EXISTS listings_sh_band3 ON listings (sh_band3);

-- Exact photo-hash overlap (&&) for image_dup_signal.
CREATE INDEX IF NOT EXISTS listings_image_hashes ON listings USING gin (image_hashes);
