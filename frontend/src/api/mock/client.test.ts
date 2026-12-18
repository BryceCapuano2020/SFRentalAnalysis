import { afterEach, describe, expect, it } from 'vitest';
import { mockClient, mockNegotiation } from './client';
import { NEIGHBORHOODS, SNAPSHOT } from './data';

const busiestHood = NEIGHBORHOODS.map((n) => n.id).sort(
  (a, b) =>
    SNAPSHOT.rows.filter((r) => r.h === b).length - SNAPSHOT.rows.filter((r) => r.h === a).length,
)[0];

describe('mockClient.listings', () => {
  it('paginates with a 25-row page and stable total', async () => {
    const p1 = await mockClient.listings({ page: 1 });
    expect(p1.data.length).toBe(25);
    expect(p1.total).toBeGreaterThan(25);
    expect(p1.page).toBe(1);
  });

  it('filters by price range', async () => {
    const res = await mockClient.listings({ min_price: 4000, max_price: 5000 });
    expect(res.data.every((l) => (l.price ?? 0) >= 4000 && (l.price ?? 0) <= 5000)).toBe(true);
  });

  it('an exact 3..3 range matches only 3BR and hidden buckets have no rows', async () => {
    const exact = await mockClient.listings({ beds_min: 3, beds_max: 3, status: 'all' });
    expect(exact.total).toBeGreaterThan(0);
    expect(exact.data.every((l) => l.beds === 3)).toBe(true);
    const top = await mockClient.listings({ beds_min: 4, status: 'all' });
    expect(top.total).toBe(0);
  });

  it('filters listings by a beds range (min..max, inclusive)', async () => {
    const res = await mockClient.listings({ beds_min: 1, beds_max: 2, status: 'all' });
    expect(res.total).toBeGreaterThan(0);
    expect(res.data.every((l) => (l.beds ?? -1) >= 1 && (l.beds ?? -1) <= 2)).toBe(true);
  });

  it('filters stale listings by min_dom', async () => {
    const res = await mockClient.listings({ min_dom: 30 });
    expect(res.total).toBeGreaterThan(0);
    expect(res.data.every((l) => (l.days_on_market ?? 0) >= 30)).toBe(true);
  });

  it('filters reposted listings to repost groups of >= 2', async () => {
    const res = await mockClient.listings({ reposted: true });
    expect(res.total).toBeGreaterThan(0);
    expect(res.data.every((l) => l.repost_count >= 2)).toBe(true);
  });

  it('sorts by price ascending', async () => {
    const res = await mockClient.listings({ sort: 'price', page: 1 });
    const prices = res.data.map((l) => l.price ?? 0);
    expect([...prices].sort((a, b) => a - b)).toEqual(prices);
  });

  it('filters to pets-ok listings (pets=any)', async () => {
    const res = await mockClient.listings({ pets: 'any' });
    expect(res.total).toBeGreaterThan(0);
    expect(
      res.data.every((l) => l.amenities.pets_cat || l.amenities.pets_dog),
    ).toBe(true);
  });

  it('filters to in-unit laundry', async () => {
    const res = await mockClient.listings({ laundry_in_unit: true });
    expect(res.total).toBeGreaterThan(0);
    expect(res.data.every((l) => l.amenities.laundry === 'in_unit')).toBe(true);
  });

  it('filters to dedicated parking', async () => {
    const res = await mockClient.listings({ parking: true });
    expect(res.total).toBeGreaterThan(0);
    expect(
      res.data.every((l) =>
        ['garage', 'off_street', 'carport'].includes(l.amenities.parking ?? ''),
      ),
    ).toBe(true);
  });

  it('filters by housing type', async () => {
    const res = await mockClient.listings({ housing_type: 'apartment' });
    expect(res.total).toBeGreaterThan(0);
    expect(res.data.every((l) => l.amenities.housing_type === 'apartment')).toBe(true);
  });
});

describe('mockClient.trends', () => {
  it('returns one series per bed when beds unfiltered', async () => {
    const res = await mockClient.trends({ window: '30d' });
    expect(res.series.length).toBeGreaterThan(1);
    for (const s of res.series) {
      expect(s.points.length).toBeGreaterThan(0);
      for (const p of s.points) expect(p.p75).toBeGreaterThanOrEqual(p.p25);
    }
  });

  it('returns a single series for a one-bucket range', async () => {
    const res = await mockClient.trends({ beds_min: 1, beds_max: 1, window: '90d' });
    expect(res.series.length).toBe(1);
    expect(res.series[0].beds).toBe(1);
  });

  it('returns one series per bucket inside a multi-bucket range', async () => {
    const res = await mockClient.trends({ beds_min: 1, beds_max: 3, window: '90d' });
    expect(res.series.map((s) => s.beds)).toEqual([1, 2, 3]);
  });
});

describe('mockClient.market', () => {
  it('returns a populated, well-formed market payload', async () => {
    const m = await mockClient.market();
    expect(m.by_beds.length).toBeGreaterThan(0);
    for (const b of m.by_beds) {
      expect(b.p10).toBeLessThanOrEqual(b.median);
      expect(b.median).toBeLessThanOrEqual(b.p90);
    }
    expect(m.supply.length).toBe(14);
    expect(m.reposted_share).toBeGreaterThanOrEqual(0);
    expect(m.coverage.active_total).toBeGreaterThan(0);
    // amenity premiums carry a with/without gap for the premium viz.
    const laundry = m.amenities.find((a) => a.key === 'laundry_in_unit');
    expect(laundry?.median_price).toBeGreaterThan(0);
    expect(laundry?.median_price_without).toBeGreaterThan(0);
  });

  it('collapses 5 and 6 BR listings into one "5+" bucket', async () => {
    const m = await mockClient.market();
    const bucketed = m.by_beds.filter((b) => b.beds === 5);
    expect(bucketed.length).toBeLessThanOrEqual(1);
    for (const b of bucketed) expect(b.label).toBe('5+');
    // no separate bucket for raw beds > 5 (e.g. 6) leaks through.
    expect(m.by_beds.some((b) => b.beds > 5)).toBe(false);
  });
});

describe('mockClient.inventory', () => {
  it('returns all bed counts and a median rent when beds unfiltered', async () => {
    const res = await mockClient.inventory({ hood: busiestHood });
    expect(res.counts.length).toBeGreaterThan(1);
    expect(res.median_rent).toBeGreaterThan(0);
  });

  it('narrows counts to the selected beds range and keeps a scoped median', async () => {
    const res = await mockClient.inventory({ hood: busiestHood, beds_min: 1, beds_max: 1 });
    expect(res.counts.every((c) => c.beds === 1)).toBe(true);
    expect(res.median_rent == null || res.median_rent > 0).toBe(true);
  });
});

describe('mockClient.budget', () => {
  it('collapses beds_mix into a "5+" bucket, never a raw beds > 5', async () => {
    const res = await mockClient.budget({ max_price: 6000 });
    expect(res.beds_mix.some((b) => b.beds > 5)).toBe(false);
    expect(res.beds_mix.filter((b) => b.beds === 5).length).toBeLessThanOrEqual(1);
  });
});

describe('mockNegotiation', () => {
  it('collapses time_to_delist.by_beds into a "5+" bucket', async () => {
    const res = await mockNegotiation({});
    expect(res.time_to_delist.by_beds.some((b) => b.beds > 5)).toBe(false);
    expect(
      res.time_to_delist.by_beds.filter((b) => b.beds === 5).length,
    ).toBeLessThanOrEqual(1);
  });
});

describe('mockClient.scamRate', () => {
  it('computes a plausible overall rate', async () => {
    const res = await mockClient.scamRate({ window: '90d' });
    expect(res.overall_rate).toBeGreaterThan(0);
    expect(res.overall_rate).toBeLessThan(1);
  });
});

describe('mockClient.scamReasons', () => {
  it('returns a non-empty, count-descending ranked list', async () => {
    const res = await mockClient.scamReasons();
    expect(res.reasons.length).toBeGreaterThan(0);
    const counts = res.reasons.map((r) => r.count);
    expect(counts).toEqual([...counts].sort((a, b) => b - a));
  });
});

describe('mockClient.listingDetail', () => {
  it('rejects an unknown id (simulated 404)', async () => {
    await expect(mockClient.listingDetail(99999999)).rejects.toThrow(/404/);
  });

  it('returns a coherent detail for a real row', async () => {
    const { data } = await mockClient.listings({ page: 1 });
    const id = data[0].cl_post_id;
    const d = await mockClient.listingDetail(id);
    expect(d.listing.cl_post_id).toBe(id);
    expect(d.price_timeline.length).toBeGreaterThanOrEqual(1);
  });

  it('keeps comps honest: stats null when the bucket is thin', async () => {
    const { data } = await mockClient.listings({ page: 1 });
    for (const row of data) {
      const d = await mockClient.listingDetail(row.cl_post_id);
      if (d.comps.n < 4) expect(d.comps.median).toBeNull();
      else expect(d.comps.median).toBeGreaterThan(0);
    }
  });

  it('synthesizes a multi-point timeline for a listing with a price cut', async () => {
    const { data } = await mockClient.listings({ has_price_cut: true, page: 1 });
    const row = data.find((r) => r.price_cut != null)!;
    const d = await mockClient.listingDetail(row.cl_post_id);
    expect(d.price_timeline.length).toBeGreaterThanOrEqual(2);
    // Points are consistent with the cut: initial ask above the (lower) final ask.
    const prices = d.price_timeline.map((p) => p.price);
    expect(prices[0]).toBeGreaterThan(prices[prices.length - 1]);
    expect(prices[prices.length - 1]).toBe(row.price);
  });

  it('surfaces a repost group for a reposted listing', async () => {
    const { data } = await mockClient.listings({ reposted: true, page: 1 });
    const d = await mockClient.listingDetail(data[0].cl_post_id);
    expect(d.repost_group).not.toBeNull();
    expect(d.repost_group!.members.some((m) => m.is_self)).toBe(true);
  });
});

// V1 comp fallback ladder (mock parity): a thin hood×beds bucket should fall
// back to the citywide-by-beds tier (>= 8 rows) rather than staying null —
// exercised in VITE_MOCK=1 mode since the seeded 380-row set makes most
// per-hood buckets (~3-4 rows on average) too thin to clear the 4-comp floor.
async function findCitywideRow() {
  for (let page = 1; page <= 20; page++) {
    const { data } = await mockClient.listings({ page });
    const hit = data.find((l) => l.vs_market_citywide === true);
    if (hit) return hit;
  }
  return undefined;
}

describe('mockClient citywide comp fallback', () => {
  it('flags a thin-hood row as a citywide read, with n/median but no IQR', async () => {
    const row = await findCitywideRow();
    expect(row).toBeDefined();
    expect(row!.vs_market).not.toBeNull();
    expect(row!.comp_count).toBeGreaterThanOrEqual(8);

    const d = await mockClient.listingDetail(row!.cl_post_id);
    expect(d.comps.is_citywide).toBe(true);
    expect(d.comps.n).toBe(row!.comp_count);
    expect(d.comps.median).toBeGreaterThan(0);
    expect(d.comps.p25).toBeNull();
    expect(d.comps.p75).toBeNull();
    expect(d.comps.percentile).toBeNull();
  });

  it('never citywide-flags a listing whose hood×beds bucket already cleared the floor', async () => {
    const { data: page1 } = await mockClient.listings({ page: 1 });
    for (const row of page1) {
      if (row.vs_market_citywide) continue;
      if (row.vs_market == null) continue;
      const d = await mockClient.listingDetail(row.cl_post_id);
      expect(d.comps.is_citywide).toBeFalsy();
    }
  });
});

describe('mockClient.listings visibility (status)', () => {
  it('default (no status) is default-deny: excludes delisted rows', async () => {
    const res = await mockClient.listings({ page: 1 });
    expect(res.data.length).toBeGreaterThan(0);
    expect(res.data.every((l) => l.delisted_at === null)).toBe(true);
  });

  it('status=delisted serves the archive: delisted_at desc, 25-row pages', async () => {
    const res = await mockClient.listings({ status: 'delisted', page: 1 });
    expect(res.data.length).toBe(25);
    expect(res.total).toBeGreaterThan(25);
    const rows = res.data as { delisted_at: string; final_price: number | null }[];
    expect(rows.every((r) => typeof r.delisted_at === 'string')).toBe(true);
    for (let i = 1; i < rows.length; i++)
      expect(rows[i - 1].delisted_at >= rows[i].delisted_at).toBe(true);
  });

  it('status=all includes delisted rows (escape hatch)', async () => {
    const res = await mockClient.listings({ status: 'all', page: 1 });
    expect(res.data.some((l) => l.delisted_at !== null)).toBe(true);
  });

  it('honors hood/beds-range filters within the archive', async () => {
    const res = await mockClient.listings({ status: 'delisted', beds_min: 1, beds_max: 1 });
    expect(res.total).toBeGreaterThan(0);
    expect(res.data.every((l) => l.beds === 1)).toBe(true);
  });
});

describe('mockClient.lastRun', () => {
  afterEach(() => {
    window.history.pushState({}, '', '/');
  });

  it('defaults to a healthy, non-stale run', async () => {
    const run = (await mockClient.lastRun())!;
    expect(run.status).toBe('ok');
    expect(run.stale).toBe(false);
    expect(run.snapshot_stale).toBe(false);
    expect(run.matviews_refreshed).toBe(true);
    expect(run.rejected_regate).toBe(SNAPSHOT.run.rejected_regate);
  });

  it('?mockRun=degraded exercises the snapshot-stale banner path', async () => {
    window.history.pushState({}, '', '?mockRun=degraded');
    const run = (await mockClient.lastRun())!;
    expect(run.status).toBe('degraded');
    expect(run.snapshot_stale).toBe(true);
    expect(run.matviews_refreshed).toBe(false);
  });

  it('?mockRun=stale exercises the dead-scraper banner path', async () => {
    const ok = (await mockClient.lastRun())!;
    window.history.pushState({}, '', '?mockRun=stale');
    const stale = (await mockClient.lastRun())!;
    expect(stale.stale).toBe(true);
    const gapHours =
      (new Date(ok.finished_at!).getTime() - new Date(stale.finished_at!).getTime()) /
      3.6e6;
    expect(gapHours).toBeGreaterThan(stale.scrape_interval_hours! * 2);
  });
});

describe('snapshot realism', () => {
  it('citywide median rent rises with every bedroom bucket', async () => {
    const all = await mockClient.rentByBeds({});
    const rows = all.rows.filter((r) => r.count >= 10);
    expect(rows.length).toBeGreaterThanOrEqual(4);
    for (let i = 1; i < rows.length; i++) expect(rows[i].median).toBeGreaterThan(rows[i - 1].median);
  });

  it('trend bands are ordered and every day-on-market stays within 0..90', async () => {
    const { series } = await mockClient.trends({ window: '30d' });
    for (const s of series)
      for (const p of s.points) {
        expect(p.p25).toBeLessThanOrEqual(p.median);
        expect(p.median).toBeLessThanOrEqual(p.p75);
      }
    const gone = await mockClient.listings({ status: 'delisted', page: 1 });
    const active = await mockClient.listings({ page: 1 });
    for (const l of [...gone.data, ...active.data]) {
      expect(l.days_on_market).toBeGreaterThanOrEqual(0);
      expect(l.days_on_market).toBeLessThanOrEqual(90);
    }
  });

  it('keeps no listing url or title text from the source', async () => {
    const { data } = await mockClient.listings({ page: 1 });
    const d = await mockClient.listingDetail(data[0].cl_post_id);
    expect(d.listing.url).toBe('');
    expect(d.listing.title).toMatch(/^(Studio|\d\+? BR) in /);
  });
});

describe('rent medians use every unit in the window', () => {
  it('rent by size counts delisted units as well as active ones', async () => {
    const { rows } = await mockClient.rentByBeds({});
    const inv = await mockClient.inventory({});
    const active = inv.counts.reduce((t, c) => t + c.count, 0);
    expect(rows.reduce((t, r) => t + r.count, 0)).toBeGreaterThan(active);
  });
});
