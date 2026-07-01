-- Rollups (DESIGN §7). REFRESH ... CONCURRENTLY post-cycle; requires unique index.

-- Daily median/p25/p75 rent by neighborhood x beds.
CREATE MATERIALIZED VIEW mv_price_trends AS
SELECT neighborhood_id, beds, date_trunc('day', first_seen) AS day,
       percentile_cont(0.25) WITHIN GROUP (ORDER BY price) AS p25,
       percentile_cont(0.50) WITHIN GROUP (ORDER BY price) AS median,
       percentile_cont(0.75) WITHIN GROUP (ORDER BY price) AS p75,
       count(*) AS n
FROM listings WHERE price IS NOT NULL
GROUP BY 1, 2, 3;
CREATE UNIQUE INDEX mv_price_trends_key
  ON mv_price_trends (neighborhood_id, beds, day);

-- Neighborhood comparison snapshot (active listings).
CREATE MATERIALIZED VIEW mv_neighborhood_stats AS
SELECT neighborhood_id,
       percentile_cont(0.50) WITHIN GROUP (ORDER BY price) AS median_rent,
       percentile_cont(0.50) WITHIN GROUP (ORDER BY price::numeric
         / NULLIF(sqft, 0)) FILTER (WHERE sqft > 0) AS median_ppsf,
       count(*) AS inventory
FROM listings WHERE delisted_at IS NULL AND price IS NOT NULL
GROUP BY 1;
CREATE UNIQUE INDEX mv_neighborhood_stats_key
  ON mv_neighborhood_stats (neighborhood_id);
