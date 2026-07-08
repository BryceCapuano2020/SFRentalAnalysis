// Market Pulse — "the SF rental market at a glance". A renter-facing section:
// a rent ladder by size (the anchor), 14-day supply flow, deal/flag tiles, and
// beds-standardized amenity premiums. Thin-data states are surfaced honestly.

import { useMemo } from 'react';
import { Chart } from './Chart';
import { AsyncState, Card } from './ui';
import { supplyOption } from './charts/options';
import { useMarketStats } from '../api/queries';
import type { MarketAmenity, MarketBedsBucket, MarketCoverage } from '../api/types';
import { SINCE_LAUNCH } from '../utils/copy';
import { ladderScale, premiumScale, sizeLabel, visiblePremiums } from '../utils/market';
import { fmtInt, fmtPct, fmtSignedUsd, fmtUsd, fmtUsdK } from '../utils/format';

// Below this disclosure share a coverage field is called out as still accruing
// (laundry/parking/housing_type have no backfill — they fill in as churn lands).
const COVERAGE_FLOOR = 0.5;

const shareOf = (amenities: MarketAmenity[], key: string): number | null =>
  amenities.find((a) => a.key === key)?.share ?? null;

export function MarketPulse() {
  const market = useMarketStats();
  const d = market.data;
  // Chart.tsx uses notMerge — memoize on the data so a parent re-render
  // doesn't force a needless ECharts teardown/rebuild.
  const supplyChartOption = useMemo(() => d && supplyOption(d.supply), [d]);

  return (
    <section className="pulse">
      <div className="pulse-head">
        <div className="eyebrow">Market Pulse</div>
        <h2 className="pulse-title">The SF rental market at a glance</h2>
      </div>

      <div className="grid">
        <Card
          title="What's normal for your size"
          sub="price percentiles · p10–p90 band, p25·median·p75 marks · SF-wide"
          span={8}
        >
          <AsyncState
            isLoading={market.isLoading}
            isError={market.isError}
            isEmpty={!d?.by_beds.length}
            skeleton="chart"
            skeletonProps={{ height: 360 }}
          >
            {d && <RentLadder buckets={d.by_beds} />}
          </AsyncState>
        </Card>

        <Card title="Supply flow" sub="new vs delisted · last 14 days · SF-wide" span={4}>
          <AsyncState
            isLoading={market.isLoading}
            isError={market.isError}
            isEmpty={!d?.supply.some((p) => p.new_count || p.delisted_count)}
            emptyMessage={`${SINCE_LAUNCH} — new vs. delisted volume fills in day by day. Check back soon.`}
            skeleton="chart"
            skeletonProps={{ height: 300 }}
          >
            {supplyChartOption && (
              <Chart
                option={supplyChartOption}
                height={300}
                ariaLabel="Supply flow: new vs delisted listings, last 14 days"
              />
            )}
          </AsyncState>
        </Card>
      </div>

      <AsyncState
        isLoading={market.isLoading}
        isError={market.isError}
        isEmpty={!d}
        skeleton="block"
        skeletonProps={{ height: 158 }}
      >
        {d && (
          <>
            <DealsFlags amenities={d.amenities} reposted={d.reposted_share} />

            <Coverage coverage={d.coverage} />
          </>
        )}
      </AsyncState>

      <div className="grid">
        <Card
          title="Amenity premiums"
          sub="median price · with vs without, beds-standardized · SF-wide"
          span={12}
        >
          <AsyncState
            isLoading={market.isLoading}
            isError={market.isError}
            isEmpty={!d}
            skeleton="chart"
          >
            {d && <AmenityPremiums amenities={d.amenities} />}
          </AsyncState>
        </Card>
      </div>
    </section>
  );
}

// Rent ladder: one row per size, all sharing a p10–p90 domain so the bands are
// directly comparable. Median sits above its tick; p10/p90 anchor the ends.
function RentLadder({ buckets }: { buckets: MarketBedsBucket[] }) {
  const scale = ladderScale(buckets);
  return (
    <div className="ladder">
      {buckets.map((b) => {
        const [l10, l25, l50, l75, l90] = [b.p10, b.p25, b.median, b.p75, b.p90].map(
          scale.pos,
        );
        // Drop the p90 label when its band hugs the median (< ~8% of domain) —
        // otherwise it overlaps the median value on the narrowest sizes.
        const showHi = l90 - l50 >= 8;
        return (
          <div className="ladder-row" key={b.beds}>
            <div className="ladder-size">{sizeLabel(b)}</div>
            <div className="ladder-track">
              <div className="lt-band" style={{ left: `${l10}%`, right: `${100 - l90}%` }} />
              <div className="lt-iqr" style={{ left: `${l25}%`, right: `${100 - l75}%` }} />
              <div className="lt-tick" style={{ left: `${l50}%` }} />
              <div className="lt-median mono" style={{ left: `${l50}%` }}>
                {fmtUsd(b.median)}
              </div>
              <div className="lt-end lo mono" style={{ left: `${l10}%` }}>
                {fmtUsdK(b.p10)}
              </div>
              {showHi && (
                <div className="lt-end hi mono" style={{ right: `${100 - l90}%` }}>
                  {fmtUsdK(b.p90)}
                </div>
              )}
            </div>
            <div className="ladder-count mono">{fmtInt(b.count)}</div>
          </div>
        );
      })}
    </div>
  );
}

// Deals & flags — open metric tiles (strip language, not boxed cards).
function DealsFlags({
  amenities,
  reposted,
}: {
  amenities: MarketAmenity[];
  reposted: number;
}) {
  const pets = shareOf(amenities, 'pets_any');
  const furnished = shareOf(amenities, 'furnished');
  return (
    <div className="pulse-strip">
      <Tile label="Reposted" value={fmtPct(reposted)} sub="relisted units" />
      <Tile
        label="Pets OK"
        value={pets == null ? '—' : fmtPct(pets)}
        sub="of listings"
      />
      <Tile
        label="Furnished"
        value={furnished == null ? '—' : fmtPct(furnished)}
        sub="of listings"
      />
    </div>
  );
}

function Tile({ label, value, sub }: { label: string; value: string; sub: string }) {
  return (
    <div className="pulse-tile">
      <div className="metric-label">{label}</div>
      <div className="metric-value">{value}</div>
      <div className="metric-sub">{sub}</div>
    </div>
  );
}

// Disclosure coverage line — honest about churned-in fields still accruing.
function Coverage({ coverage }: { coverage: MarketCoverage }) {
  const fields: [string, number][] = [
    ['laundry', coverage.laundry],
    ['parking', coverage.parking],
    ['housing type', coverage.housing_type],
  ];
  const accruing = fields.some(([, v]) => v < COVERAGE_FLOOR);
  return (
    <div className="pulse-coverage">
      <span className="eyebrow">Disclosure</span>
      {fields.map(([name, v]) => (
        <span key={name} className="cov-item">
          {name} <span className="mono">{fmtPct(v)}</span>
        </span>
      ))}
      <span className="cov-note">
        {accruing
          ? `${SINCE_LAUNCH.toLowerCase()} — coverage grows as inventory churns`
          : `over ${fmtInt(coverage.active_total)} active listings`}
      </span>
    </div>
  );
}

// Amenity premiums — diverging signed bars off a shared center axis. A header
// row spells out the axis (−max · 0 · +max) and column meanings so the bars
// read as dollars, not just relative lengths; keys below the coverage floor
// are hidden rather than shown as noise.
function AmenityPremiums({ amenities }: { amenities: MarketAmenity[] }) {
  const rows = visiblePremiums(amenities);
  if (!rows.length) {
    return (
      <div className="state">
        {SINCE_LAUNCH} — premiums fill in as amenity coverage grows
      </div>
    );
  }
  const maxAbs = premiumScale(rows);
  return (
    <div className="premiums">
      <div className="prem-row prem-head">
        <div className="prem-label" aria-hidden="true" />
        <div className="prem-scale">
          <span className="neg">−{fmtUsd(maxAbs)}</span>
          <span className="prem-scale-zero">$0</span>
          <span className="pos">+{fmtUsd(maxAbs)}</span>
        </div>
        <div className="prem-val">Δ vs. base</div>
        <div className="prem-share">share</div>
      </div>
      {rows.map((r) => {
        const w = (Math.abs(r.delta) / maxAbs) * 50;
        const pos = r.delta >= 0;
        const sign = pos ? 'pos' : 'neg';
        return (
          <div className="prem-row" key={r.key}>
            <div className="prem-label">{r.label}</div>
            <div className="prem-track">
              <div className="prem-axis" />
              <div
                className={`prem-bar ${sign}`}
                style={pos ? { left: '50%', width: `${w}%` } : { right: '50%', width: `${w}%` }}
              />
            </div>
            <div className={`prem-val mono ${sign}`}>{fmtSignedUsd(r.delta)}</div>
            <div className="prem-share mono">{fmtPct(r.share)}</div>
          </div>
        );
      })}
    </div>
  );
}
