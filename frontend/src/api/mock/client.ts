// Mock ApiClient — implements the same interface as httpClient with generated
// data so the whole UI runs standalone (VITE_MOCK=1). Small latency simulated.

import type {
  ApiClient,
  BudgetFilter,
  BudgetNeighborhood,
  BudgetResponse,
  DistributionResponse,
  GeoFilter,
  GeoListing,
  HoodCollection,
  InventoryResponse,
  LastRun,
  Listing,
  ListingsFilter,
  MarketResponse,
  Neighborhood,
  NeighborhoodStat,
  NeighborhoodStatsResponse,
  Paginated,
  PriceCutsResponse,
  ScamRateResponse,
  StatsFilter,
  TrendPoint,
  TrendsResponse,
  VelocityResponse,
} from '../types';
import {
  BEDS,
  BED_MULT,
  NEIGHBORHOODS,
  isoDay,
  medianRent,
  rng,
  windowDays,
} from './data';

const delay = <T>(v: T, ms = 120): Promise<T> =>
  new Promise((r) => setTimeout(() => r(v), ms));

function trendSeries(hoodId: number, beds: number, days: number): TrendPoint[] {
  const rand = rng(hoodId * 1000 + beds * 97 + days);
  const pts: TrendPoint[] = [];
  // weekly buckets to keep charts readable across long windows.
  const step = days > 120 ? 7 : days > 45 ? 3 : 1;
  for (let d = days; d >= 0; d -= step) {
    const median = medianRent(hoodId, beds, d);
    const spread = median * (0.14 + rand() * 0.05);
    pts.push({
      day: isoDay(d),
      p25: Math.round(median - spread * (0.9 + rand() * 0.3)),
      median,
      p75: Math.round(median + spread * (0.9 + rand() * 0.3)),
      n: Math.round(6 + rand() * 30),
    });
  }
  return pts;
}

export const mockClient: ApiClient = {
  async trends(f: StatsFilter): Promise<TrendsResponse> {
    const days = windowDays(f.window);
    const hoodIds = f.hood ? [f.hood] : NEIGHBORHOODS.map((n) => n.id);
    const bedList = f.beds !== undefined ? [f.beds] : BEDS;
    // aggregate across hoods when "all" selected → one series per bed.
    const series = bedList.map((beds) => {
      const base = trendSeries(hoodIds[0], beds, days);
      if (hoodIds.length === 1) return { beds, points: base };
      const points = base.map((p, i) => {
        let p25 = 0;
        let median = 0;
        let p75 = 0;
        let n = 0;
        for (const h of hoodIds) {
          const s = trendSeries(h, beds, days)[i];
          p25 += s.p25;
          median += s.median;
          p75 += s.p75;
          n += s.n;
        }
        const k = hoodIds.length;
        return {
          day: p.day,
          p25: Math.round(p25 / k),
          median: Math.round(median / k),
          p75: Math.round(p75 / k),
          n,
        };
      });
      return { beds, points };
    });
    return delay({ series });
  },

  async neighborhoodStats(): Promise<NeighborhoodStatsResponse> {
    const stats: NeighborhoodStat[] = NEIGHBORHOODS.map((n) => {
      const rand = rng(n.id * 31);
      const median = medianRent(n.id, 1, 0);
      const ppsf = +(median / (720 + rand() * 260)).toFixed(2);
      return {
        neighborhood_id: n.id,
        name: n.name,
        median_rent: median,
        median_ppsf: ppsf,
        inventory: Math.round(8 + rand() * 60),
        wow_change: +((rand() - 0.5) * 0.08).toFixed(4),
      };
    });
    return delay(stats);
  },

  async velocity(f: StatsFilter): Promise<VelocityResponse> {
    const rand = rng((f.hood ?? 0) * 7 + (f.beds ?? 9) * 13 + 5);
    const labels = ['0-7d', '8-14d', '15-30d', '31-60d', '61-90d', '90d+'];
    const weights = [0.28, 0.24, 0.22, 0.14, 0.08, 0.04];
    const total = 220 + Math.round(rand() * 140);
    const distribution = labels.map((label, i) => ({
      label,
      count: Math.round(total * weights[i] * (0.85 + rand() * 0.3)),
    }));
    return delay({ median_dom: 16 + Math.round(rand() * 10), distribution });
  },

  async distribution(f: StatsFilter): Promise<DistributionResponse> {
    const rand = rng((f.hood ?? 0) * 11 + (f.beds ?? 1) * 17 + 3);
    const center = medianRent(f.hood ?? 1, f.beds ?? 1, 0);
    const width = center * 0.18;
    const nBuckets = 12;
    const lo = Math.max(500, center - width * 4);
    const buckets = [];
    for (let i = 0; i < nBuckets; i++) {
      const min = Math.round(lo + i * width);
      const max = Math.round(lo + (i + 1) * width);
      // bell-ish around center.
      const dist = Math.abs(i - nBuckets / 2) / (nBuckets / 2);
      const count = Math.round((1 - dist) * (60 + rand() * 40));
      buckets.push({ min, max, count: Math.max(0, count) });
    }
    return delay({ buckets });
  },

  async inventory(
    f: Pick<StatsFilter, 'hood' | 'beds'>,
  ): Promise<InventoryResponse> {
    const rand = rng((f.hood ?? 0) * 19 + 2);
    const counts = Object.keys(BED_MULT)
      .map((b) => {
        const beds = Number(b);
        const scale = f.hood ? 1 : NEIGHBORHOODS.length;
        const per = [40, 55, 45, 22, 8][beds] ?? 10;
        return {
          beds,
          count: Math.round((per * scale * (0.7 + rand() * 0.6)) / 8),
        };
      })
      .filter((c) => f.beds === undefined || c.beds === f.beds);
    // true median of active listing prices under the hood/beds filter.
    const active = buildListings().filter(
      (l) =>
        l.price != null &&
        (l.days_on_market ?? 0) <= 90 &&
        (f.hood === undefined || hoodId(l.neighborhood) === f.hood) &&
        (f.beds === undefined || l.beds === f.beds),
    );
    return delay({ counts, median_rent: median(active.map((l) => l.price)) });
  },

  async market(): Promise<MarketResponse> {
    return delay(computeMarket());
  },

  async budget(f: BudgetFilter): Promise<BudgetResponse> {
    // Active market = the standing listing set (dom <= 90), optionally one bed.
    const universe = buildListings().filter(
      (l) =>
        (l.days_on_market ?? 0) <= 90 &&
        l.price != null &&
        (f.beds === undefined || l.beds === f.beds),
    );
    const under = (l: Listing) => (l.price ?? Infinity) <= f.max_price;
    const affordableRows = universe.filter(under);

    const byHood = new Map<number, { affordable: number; total: number }>();
    for (const l of universe) {
      const id = hoodId(l.neighborhood);
      if (id == null) continue;
      const e = byHood.get(id) ?? { affordable: 0, total: 0 };
      e.total++;
      if (under(l)) e.affordable++;
      byHood.set(id, e);
    }
    // Well-sampled markets rank ahead of thin ones, then by share, then count
    // (mirrors queries.budget / BUDGET_MIN_SAMPLE).
    const MIN_SAMPLE = 5;
    const neighborhoods: BudgetNeighborhood[] = [...byHood.entries()]
      .map(([id, e]) => ({
        neighborhood_id: id,
        name: NEIGHBORHOODS.find((n) => n.id === id)!.name,
        affordable: e.affordable,
        total: e.total,
        pct: e.total ? +(e.affordable / e.total).toFixed(4) : 0,
      }))
      .sort(
        (a, b) =>
          Number(b.total >= MIN_SAMPLE) - Number(a.total >= MIN_SAMPLE) ||
          b.pct - a.pct ||
          b.affordable - a.affordable ||
          a.name.localeCompare(b.name),
      );

    const bedsMap = new Map<number, number>();
    for (const l of affordableRows)
      if (l.beds != null) bedsMap.set(l.beds, (bedsMap.get(l.beds) ?? 0) + 1);
    const beds_mix = [...bedsMap.entries()]
      .map(([beds, count]) => ({ beds, count }))
      .sort((a, b) => a.beds - b.beds);

    const total = universe.length;
    const affordable = affordableRows.length;
    return delay({
      max_price: f.max_price,
      beds: f.beds ?? null,
      total_active: total,
      affordable,
      affordable_pct: total ? +(affordable / total).toFixed(4) : 0,
      neighborhoods,
      beds_mix,
      median_sqft_affordable: median(affordableRows.map((l) => l.sqft)),
      median_sqft_overall: median(universe.map((l) => l.sqft)),
    });
  },

  async priceCuts(f: Pick<StatsFilter, 'window'>): Promise<PriceCutsResponse> {
    const days = windowDays(f.window);
    const rand = rng(days + 41);
    const step = days > 120 ? 7 : 3;
    const events = [];
    for (let d = days; d >= 0; d -= step) {
      events.push({
        day: isoDay(d),
        reposts: Math.round(2 + rand() * 8),
        price_cuts: Math.round(1 + rand() * 6),
      });
    }
    return delay({ events, avg_cut_pct: +(4 + rand() * 3).toFixed(1) });
  },

  async scamRate(f: Pick<StatsFilter, 'window'>): Promise<ScamRateResponse> {
    const days = windowDays(f.window);
    const rand = rng(days + 71);
    const step = days > 120 ? 7 : 3;
    const points = [];
    let sumRate = 0;
    let k = 0;
    for (let d = days; d >= 0; d -= step) {
      const accepted = Math.round(80 + rand() * 120);
      const rejected_rule = Math.round(4 + rand() * 14);
      const rejected_llm = Math.round(2 + rand() * 8);
      const rejected = rejected_rule + rejected_llm;
      const scam_rate = +(rejected / (rejected + accepted)).toFixed(4);
      sumRate += scam_rate;
      k++;
      points.push({
        day: isoDay(d),
        rejected_rule,
        rejected_llm,
        accepted,
        scam_rate,
      });
    }
    return delay({ points, overall_rate: +(sumRate / k).toFixed(4) });
  },

  async listings(f: ListingsFilter): Promise<Paginated<Listing>> {
    const all = buildListings();
    let rows = all.filter((l) => {
      if (f.hood && hoodId(l.neighborhood) !== f.hood) return false;
      if (f.beds !== undefined && l.beds !== f.beds) return false;
      if (f.min_price && (l.price ?? 0) < f.min_price) return false;
      if (f.max_price && (l.price ?? Infinity) > f.max_price) return false;
      if (f.min_sqft && (l.sqft ?? 0) < f.min_sqft) return false;
      if (f.active && l.days_on_market !== null && l.days_on_market > 90)
        return false;
      if (f.min_dom != null && (l.days_on_market ?? -1) < f.min_dom)
        return false;
      if (f.reposted && l.repost_count < 2) return false;
      if (f.has_concession && l.concessions.length === 0) return false;
      if (f.has_price_cut && l.price_cut == null) return false;
      if (f.value === 'good' && !(l.vs_market != null && l.vs_market <= -0.1))
        return false;
      const am = l.amenities;
      if (f.pets === 'cat' && !am.pets_cat) return false;
      if (f.pets === 'dog' && !am.pets_dog) return false;
      if (f.pets === 'any' && !(am.pets_cat || am.pets_dog)) return false;
      if (f.laundry_in_unit && am.laundry !== 'in_unit') return false;
      if (f.parking && !['garage', 'off_street', 'carport'].includes(am.parking ?? ''))
        return false;
      if (f.housing_type && am.housing_type !== f.housing_type) return false;
      return true;
    });
    rows = sortListings(rows, f.sort);
    const page = f.page ?? 1;
    const pageSize = 25;
    const start = (page - 1) * pageSize;
    return delay({
      data: rows.slice(start, start + pageSize),
      page,
      total: rows.length,
    });
  },

  async listingsGeo(f: GeoFilter): Promise<GeoListing[]> {
    const rows = buildGeoListings().filter((l) => {
      if (f.beds !== undefined && l.beds !== f.beds) return false;
      if (f.min_price && (l.price ?? 0) < f.min_price) return false;
      if (f.max_price && (l.price ?? Infinity) > f.max_price) return false;
      return true;
    });
    return delay(rows);
  },

  async neighborhoodsGeo(): Promise<HoodCollection> {
    // Neighborhoods laid out on a grid over the SF bbox — enough to exercise the
    // choropleth + hover in mock mode (real polygons come from PostGIS).
    const cols = 4;
    const rowsN = Math.ceil(NEIGHBORHOODS.length / cols);
    const cw = (SF.lngMax - SF.lngMin) / cols;
    const ch = (SF.latMax - SF.latMin) / rowsN;
    const features = NEIGHBORHOODS.map((n, i) => {
      const cx = i % cols;
      const cy = Math.floor(i / cols);
      const x0 = SF.lngMin + cx * cw;
      const y0 = SF.latMin + cy * ch;
      const x1 = x0 + cw;
      const y1 = y0 + ch;
      const rand = rng(n.id * 31);
      return {
        type: 'Feature' as const,
        id: n.id,
        geometry: {
          type: 'Polygon' as const,
          coordinates: [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]],
        },
        properties: {
          id: n.id,
          name: n.name,
          median_rent: medianRent(n.id, 1, 0),
          inventory: Math.round(8 + rand() * 60),
        },
      };
    });
    return delay({ type: 'FeatureCollection', features });
  },

  async lastRun(): Promise<LastRun> {
    const now = new Date('2026-07-01T14:30:00Z');
    const started = new Date(now.getTime() - 7 * 60 * 1000);
    return delay({
      id: 4821,
      started_at: started.toISOString(),
      finished_at: new Date(now.getTime() - 4 * 60 * 1000).toISOString(),
      status: 'ok',
      pages_fetched: 6,
      new_count: 142,
      delisted_count: 61,
      rejected_rule: 11,
      rejected_llm: 5,
      parse_errors: 2,
      error: null,
    });
  },

  async neighborhoods(): Promise<Neighborhood[]> {
    return delay(NEIGHBORHOODS);
  },
};

function hoodId(name: string | null): number | null {
  const n = NEIGHBORHOODS.find((h) => h.name === name);
  return n ? n.id : null;
}

function median(vals: (number | null)[]): number | null {
  const xs = vals.filter((v): v is number => v != null).sort((a, b) => a - b);
  if (!xs.length) return null;
  const m = Math.floor(xs.length / 2);
  return Math.round(xs.length % 2 ? xs[m] : (xs[m - 1] + xs[m]) / 2);
}

// percentile_cont over a pre-sorted ascending array (linear interpolation).
function pctl(sorted: number[], q: number): number {
  if (!sorted.length) return 0;
  const idx = (sorted.length - 1) * q;
  const lo = Math.floor(idx);
  const hi = Math.ceil(idx);
  return Math.round(sorted[lo] + (sorted[hi] - sorted[lo]) * (idx - lo));
}

// Realistic market payload derived from the mock listing set — shares/coverage
// are honest counts; amenity price gaps carry a fixed realistic premium so the
// premium viz reads clearly in mock mode. Beds bucket collapses 3+.
function computeMarket(): MarketResponse {
  const active = buildListings().filter((l) => l.price != null && l.beds != null);
  const price = (l: Listing) => l.price as number;

  const byBucket = new Map<number, number[]>();
  for (const l of active) {
    const b = Math.min(l.beds as number, 3);
    (byBucket.get(b) ?? byBucket.set(b, []).get(b)!).push(price(l));
  }
  const by_beds = [...byBucket.entries()]
    .sort((a, b) => a[0] - b[0])
    .map(([b, prices]) => {
      const s = prices.sort((x, y) => x - y);
      return {
        beds: b,
        label: b === 3 ? '3+' : String(b),
        count: s.length,
        p10: pctl(s, 0.1),
        p25: pctl(s, 0.25),
        median: pctl(s, 0.5),
        p75: pctl(s, 0.75),
        p90: pctl(s, 0.9),
      };
    });

  // 14-day supply — short-history shape: older days sparse, recent days busier.
  const rand = rng(20260701);
  const supply = [];
  for (let d = 13; d >= 0; d--) {
    const recency = (13 - d) / 13;
    supply.push({
      day: isoDay(d),
      new_count: Math.round((6 + recency * 22) * (0.7 + rand() * 0.6)),
      delisted_count: Math.round((3 + recency * 12) * (0.7 + rand() * 0.6)),
    });
  }

  const withCut = active.filter((l) => l.price_cut != null);
  const cuts = {
    share_with_cut: +(withCut.length / active.length).toFixed(4),
    median_cut_pct: withCut.length
      ? +(median(withCut.map((l) => Math.round(l.price_cut!.pct * 1e4)))! / 1e4).toFixed(4)
      : null,
  };

  const has: Record<string, (l: Listing) => boolean> = {
    pets_any: (l) => l.amenities.pets_cat || l.amenities.pets_dog,
    cat: (l) => l.amenities.pets_cat,
    dog: (l) => l.amenities.pets_dog,
    laundry_in_unit: (l) => l.amenities.laundry === 'in_unit',
    parking: (l) => ['garage', 'off_street', 'carport'].includes(l.amenities.parking ?? ''),
    furnished: (l) => l.amenities.furnished,
    no_smoking: (l) => l.amenities.no_smoking,
  };
  const premium: Record<string, number> = {
    pets_any: -70, cat: -60, dog: -50,
    laundry_in_unit: 240, parking: 190, furnished: 520, no_smoking: 60,
  };
  const amenities = Object.keys(has).map((key) => {
    const medWithout = median(active.filter((l) => !has[key](l)).map(price));
    return {
      key,
      share: +(active.filter(has[key]).length / active.length).toFixed(4),
      median_price: medWithout == null ? null : medWithout + premium[key],
      median_price_without: medWithout,
    };
  });

  const disc = (f: (l: Listing) => boolean) =>
    +(active.filter(f).length / active.length).toFixed(4);
  return {
    by_beds,
    supply,
    cuts,
    amenities,
    reposted_share: +(active.filter((l) => l.repost_count >= 2).length / active.length).toFixed(4),
    coverage: {
      active_total: active.length,
      laundry: disc((l) => l.amenities.laundry != null),
      parking: disc((l) => l.amenities.parking != null),
      housing_type: disc((l) => l.amenities.housing_type != null),
    },
  };
}

function sortListings(rows: Listing[], sort?: string): Listing[] {
  if (!sort) return rows;
  const desc = sort.startsWith('-');
  const key = desc ? sort.slice(1) : sort;
  const val = (l: Listing): number => {
    switch (key) {
      case 'price':
        return l.price ?? 0;
      case 'beds':
        return l.beds ?? 0;
      case 'sqft':
        return l.sqft ?? 0;
      case 'dom':
        return l.days_on_market ?? 0;
      case 'posted':
        return l.posted_at ? Date.parse(l.posted_at) : 0;
      case 'vs_market':
        return l.vs_market ?? Infinity; // nulls last
      case 'price_cut':
        return l.price_cut?.pct ?? Infinity; // nulls last (biggest drop = most negative)
      default:
        return 0;
    }
  };
  return [...rows].sort((a, b) => (desc ? val(b) - val(a) : val(a) - val(b)));
}

// SF bounding box for scattering mock coordinates.
const SF = { latMin: 37.71, latMax: 37.81, lngMin: -122.51, lngMax: -122.38 };

let geoCache: GeoListing[] | null = null;
function buildGeoListings(): GeoListing[] {
  if (geoCache) return geoCache;
  const rand = rng(4242);
  geoCache = buildListings().map((l) => ({
    cl_post_id: l.cl_post_id,
    lat: +(SF.latMin + rand() * (SF.latMax - SF.latMin)).toFixed(6),
    lng: +(SF.lngMin + rand() * (SF.lngMax - SF.lngMin)).toFixed(6),
    price: l.price,
    beds: l.beds,
    title: l.title,
    url: l.url,
  }));
  return geoCache;
}

let cache: Listing[] | null = null;
function buildListings(): Listing[] {
  if (cache) return cache;
  const rand = rng(9001);
  const titles = [
    'Sunny remodeled flat with hardwood floors',
    'Bright top-floor unit near transit',
    'Spacious apartment, in-unit laundry',
    'Charming Victorian with bay windows',
    'Modern condo, parking included',
    'Cozy studio steps from the park',
    'Renovated kitchen, pet friendly',
    'Light-filled corner unit, great views',
  ];
  const CONCESSIONS = ['month_free', 'no_deposit', 'reduced_deposit', 'dollars_off'];
  const rows: Listing[] = [];
  for (let i = 0; i < 380; i++) {
    const hood = NEIGHBORHOODS[Math.floor(rand() * NEIGHBORHOODS.length)];
    const beds = BEDS[Math.floor(rand() * BEDS.length)];
    const median = medianRent(hood.id, beds, 0);
    const price = Math.round(median * (0.85 + rand() * 0.35));
    const sqft = Math.round((350 + beds * 220) * (0.85 + rand() * 0.4));
    const dom = Math.round(rand() * 120);
    const postedDaysAgo = dom + Math.round(rand() * 5);
    // ~20% carry a concession — a realistic soft-market share.
    const concessions =
      rand() < 0.2 ? [CONCESSIONS[Math.floor(rand() * CONCESSIONS.length)]] : [];
    // ~18% have a recent price drop (motivated landlord); 2–10% off.
    const drop = rand() < 0.18 ? Math.round(price * (0.02 + rand() * 0.08)) : 0;
    const price_cut = drop
      ? {
          amount: -drop,
          pct: +(-drop / price).toFixed(4),
          since: isoDay(Math.round(rand() * (dom + 1))) + 'T12:00:00Z',
        }
      : null;
    const first_seen = isoDay(postedDaysAgo) + 'T12:30:00Z';
    // ~74% disclose pets (matches prod coverage); laundry/parking/housing_type
    // populate on ~55% (churned-in fields, so partial coverage in mock too).
    const pick = <T,>(opts: T[]): T | null =>
      rand() < 0.55 ? opts[Math.floor(rand() * opts.length)] : null;
    const amenities = {
      pets_cat: rand() < 0.74,
      pets_dog: rand() < 0.68,
      furnished: rand() < 0.1,
      no_smoking: rand() < 0.7,
      laundry: pick(['in_unit', 'hookups', 'on_site', 'none']),
      parking: pick(['garage', 'off_street', 'carport', 'street', 'none']),
      housing_type: pick([
        'apartment',
        'condo',
        'house',
        'townhouse',
        'flat',
      ]),
    };
    rows.push({
      cl_post_id: 7700000000 + i,
      title: titles[Math.floor(rand() * titles.length)],
      price,
      beds,
      baths: beds === 0 ? 1 : Math.max(1, Math.round(beds * 0.7)),
      sqft,
      neighborhood: hood.name,
      posted_at: isoDay(postedDaysAgo) + 'T12:00:00Z',
      first_seen,
      days_on_market: dom,
      url: `https://sfbay.craigslist.org/sfc/apa/d/listing/${7700000000 + i}.html`,
      concessions,
      vs_market: null,
      comp_count: null,
      price_cut,
      repost_count: 1,
      group_first_seen: first_seen,
      amenities,
    });
  }
  // Repost chains: ~8% of rows cluster into a group of 2-3 relists (problem unit
  // / bait pricing) so the REPOSTED badge + chip have data in mock mode. Each
  // member carries the group size and the group's earliest first_seen.
  for (let i = 0; i + 1 < rows.length; ) {
    if (rand() < 0.08) {
      const size = rand() < 0.4 ? 3 : 2;
      const members = rows.slice(i, Math.min(i + size, rows.length));
      const gfs = members.reduce(
        (a, b) => (a < b.first_seen ? a : b.first_seen),
        members[0].first_seen,
      );
      for (const m of members) {
        m.repost_count = members.length;
        m.group_first_seen = gfs;
      }
      i += members.length;
    } else {
      i += 1;
    }
  }
  // Fair-price gauge: price vs the median of same hood×beds comps (>= 4 rows),
  // mirroring the backend. Thin buckets stay null.
  const COMP_MIN = 4;
  const buckets = new Map<string, Listing[]>();
  for (const l of rows) {
    if (l.neighborhood == null || l.beds == null || l.price == null) continue;
    const key = `${l.neighborhood}|${l.beds}`;
    (buckets.get(key) ?? buckets.set(key, []).get(key)!).push(l);
  }
  for (const group of buckets.values()) {
    if (group.length < COMP_MIN) continue;
    const med = median(group.map((l) => l.price))!;
    for (const l of group) {
      l.vs_market = +((l.price! - med) / med).toFixed(4);
      l.comp_count = group.length;
    }
  }
  cache = rows;
  return rows;
}
