
import type {
  ApiClient,
  BudgetFilter,
  BudgetNeighborhood,
  BudgetResponse,
  DelistedListing,
  DetailListing,
  GateAccuracyResponse,
  GeoFilter,
  GeoListing,
  HoodCollection,
  InventoryResponse,
  LastRun,
  Listing,
  ListingDetail,
  ListingsFilter,
  MarketResponse,
  Neighborhood,
  NeighborhoodStat,
  NeighborhoodStatsResponse,
  Paginated,
  RentByBedsResponse,
  RepostsResponse,
  ScamRateResponse,
  ScamReasonsResponse,
  StatsFilter,
  TrendPoint,
  TrendsResponse,
  VelocityResponse,
} from '../types';
import {
  AS_OF,
  BEDS,
  DAY_MS,
  HOOD_SHAPES,
  NEIGHBORHOODS,
  MIN_HOOD_ACTIVE,
  ROWS,
  SNAPSHOT,
  weightedMedian,
  isoDay,
  matchesBeds,
  median,
  pctl,
  rng,
  windowDays,
} from './data';

const delay = <T>(v: T, ms = 120): Promise<T> =>
  new Promise((r) => setTimeout(() => r(v), ms));

// Demo toggle for the freshness/degraded UI: ?mockRun=degraded|stale exercises
// LastUpdated's non-happy paths in the public build (no backend to fake it
// against). Default stays a healthy 'ok' run.
type MockRunState = 'ok' | 'degraded' | 'stale';
function mockRunState(): MockRunState {
  const v = window.location.search
    ? new URLSearchParams(window.location.search).get('mockRun')
    : null;
  return v === 'degraded' || v === 'stale' ? v : 'ok';
}

const bucket = (b: number) => Math.min(b, 5);
const mixMedian = (rows: Listing[]) =>
  weightedMedian(rows.map((l) => ({ price: l.price!, beds: l.beds! })));

const TREND_WINDOW_DAYS = 14;

const unitsSince = (days: number): DetailListing[] =>
  ALL.filter((l) => Date.parse(l.first_seen) >= AS_OF.getTime() - days * DAY_MS);

function onMarketAround(dayAgo: number, hood: number | undefined, beds: number): number[] {
  const end = AS_OF.getTime() - dayAgo * DAY_MS;
  const start = end - TREND_WINDOW_DAYS * DAY_MS;
  return ALL.filter(
    (l) =>
      (hood === undefined || hoodId(l.neighborhood) === hood) &&
      bucket(l.beds!) === beds &&
      Date.parse(l.first_seen) <= end &&
      (l.delisted_at === null || Date.parse(l.delisted_at) >= start),
  )
    .map((l) => l.price!)
    .sort((a, b) => a - b);
}

const MIN_TREND_SAMPLE = 5;
const TOP_REASONS = 8;
const DATA_HYGIENE_CODES = ['implausible_price', 'below_price_floor'];
const SCAM_REJECTIONS = SNAPSHOT.rejected.filter((r) => !DATA_HYGIENE_CODES.includes(r.code));

function trendSeries(hood: number | undefined, beds: number, days: number): TrendPoint[] {
  const step = days > 120 ? 7 : days > 45 ? 3 : 1;
  const pts: TrendPoint[] = [];
  for (let d = days; d >= 0; d -= step) {
    const prices = onMarketAround(d, hood, beds);
    if (prices.length < MIN_TREND_SAMPLE) continue;
    pts.push({
      day: isoDay(d),
      p25: pctl(prices, 0.25),
      median: pctl(prices, 0.5),
      p75: pctl(prices, 0.75),
      n: prices.length,
    });
  }
  return pts;
}

export const mockClient: ApiClient = {
  async trends(f: StatsFilter): Promise<TrendsResponse> {
    const days = windowDays(f.window);
    const min = f.beds_min ?? 0;
    const max = f.beds_max ?? 5;
    const series = BEDS.filter((b) => b >= min && b <= max)
      .map((beds) => ({ beds, points: trendSeries(f.hood, beds, days) }))
      .filter((s) => s.points.length > 0);
    return delay({ series });
  },

  async neighborhoodStats(): Promise<NeighborhoodStatsResponse> {
    const WOW_MIN_SAMPLE = 3;
    const newIn = (hood: number, fromDay: number, toDay: number) =>
      ALL.filter((r) => {
        const age = (AS_OF.getTime() - Date.parse(r.first_seen)) / DAY_MS;
        return hoodId(r.neighborhood) === hood && age >= fromDay && age < toDay;
      });
    const stats: NeighborhoodStat[] = NEIGHBORHOODS.flatMap((n) => {
      const rows = buildListings().filter((l) => hoodId(l.neighborhood) === n.id);
      if (rows.length < MIN_HOOD_ACTIVE) return [];
      const units = unitsSince(windowDays()).filter((l) => hoodId(l.neighborhood) === n.id);
      const ppsf = median(
        units.filter((l) => l.sqft).map((l) => Math.round((l.price! / l.sqft!) * 100)),
      );
      const thisWeek = newIn(n.id, 0, 7);
      const lastWeek = newIn(n.id, 7, 14);
      const thin = thisWeek.length < WOW_MIN_SAMPLE || lastWeek.length < WOW_MIN_SAMPLE;
      const a = median(thisWeek.map((l) => l.price));
      const b = median(lastWeek.map((l) => l.price));
      return [
        {
          neighborhood_id: n.id,
          name: n.name,
          median_rent: mixMedian(units),
          median_ppsf: ppsf == null ? null : ppsf / 100,
          inventory: rows.length,
          wow_change: thin || !a || !b ? null : +((a - b) / b).toFixed(4),
          n_this_week: thisWeek.length,
          n_last_week: lastWeek.length,
        },
      ];
    });
    return delay(stats);
  },

  async velocity(f: StatsFilter): Promise<VelocityResponse> {
    const gone = buildDelisted().filter(
      (l) =>
        (f.hood === undefined || hoodId(l.neighborhood) === f.hood) &&
        matchesBeds(l.beds, f.beds_min, f.beds_max),
    );
    const edges = [3, 7, 14, 30, 60];
    const labels = ['0-3d', '4-7d', '8-14d', '15-30d', '31-60d', '60d+'];
    const counts = labels.map(() => 0);
    for (const l of gone) {
      const dom = l.days_on_market ?? 0;
      const i = edges.findIndex((e) => dom <= e);
      counts[i === -1 ? edges.length : i]++;
    }
    return delay({
      median_dom: median(gone.map((l) => l.days_on_market)),
      distribution: labels.map((label, i) => ({ label, count: counts[i] })),
      n: gone.length,
    });
  },

  async rentByBeds(f: StatsFilter): Promise<RentByBedsResponse> {
    const units = unitsSince(windowDays(f.window)).filter(
      (l) => f.hood === undefined || hoodId(l.neighborhood) === f.hood,
    );
    const rows = BEDS.flatMap((beds) => {
      const prices = units
        .filter((l) => bucket(l.beds!) === beds)
        .map((l) => l.price!)
        .sort((a, b) => a - b);
      if (!prices.length) return [];
      return [
        {
          beds,
          label: beds >= 5 ? '5+' : String(beds),
          median: pctl(prices, 0.5),
          p25: pctl(prices, 0.25),
          p75: pctl(prices, 0.75),
          count: prices.length,
        },
      ];
    });
    return delay({ rows, n: rows.reduce((s, r) => s + r.count, 0) });
  },

  async inventory(
    f: Pick<StatsFilter, 'hood' | 'beds_min' | 'beds_max'>,
  ): Promise<InventoryResponse> {
    const inHood = buildListings().filter(
      (l) => f.hood === undefined || hoodId(l.neighborhood) === f.hood,
    );
    const counts = BEDS.filter(
      (b) =>
        (f.beds_min === undefined || b >= f.beds_min) &&
        (f.beds_max === undefined || b <= f.beds_max),
    ).map((beds) => ({ beds, count: inHood.filter((l) => bucket(l.beds!) === beds).length }));
    const scoped = unitsSince(windowDays()).filter(
      (l) =>
        (f.hood === undefined || hoodId(l.neighborhood) === f.hood) &&
        matchesBeds(l.beds, f.beds_min, f.beds_max),
    );
    return delay({ counts, median_rent: mixMedian(scoped) });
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
        matchesBeds(l.beds, f.beds_min, f.beds_max),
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
    for (const l of affordableRows) {
      if (l.beds == null) continue;
      const b = Math.min(l.beds, 5); // collapse to the "5+" bucket
      bedsMap.set(b, (bedsMap.get(b) ?? 0) + 1);
    }
    const beds_mix = [...bedsMap.entries()]
      .map(([beds, count]) => ({ beds, count }))
      .sort((a, b) => a.beds - b.beds);

    const total = universe.length;
    const affordable = affordableRows.length;
    return delay({
      max_price: f.max_price,
      beds_min: f.beds_min ?? null,
      beds_max: f.beds_max ?? null,
      total_active: total,
      affordable,
      affordable_pct: total ? +(affordable / total).toFixed(4) : 0,
      neighborhoods,
      beds_mix,
      median_sqft_affordable: median(affordableRows.map((l) => l.sqft)),
      median_sqft_overall: median(universe.map((l) => l.sqft)),
    });
  },

  async reposts(f: Pick<StatsFilter, 'window'>): Promise<RepostsResponse> {
    const days = windowDays(f.window);
    const perDay = new Map<string, number>();
    for (const l of ALL) {
      const day = l.first_seen.slice(0, 10);
      if (l.repost_count > 1) perDay.set(day, (perDay.get(day) ?? 0) + 1);
    }
    const events = [];
    for (let d = days; d >= 0; d--) {
      const day = isoDay(d);
      if (perDay.has(day)) events.push({ day, reposts: perDay.get(day)! });
    }
    return delay({ events });
  },

  async scamRate(f: Pick<StatsFilter, 'window'>): Promise<ScamRateResponse> {
    const days = windowDays(f.window);
    const accepted = countBy(ALL.map((l) => l.first_seen.slice(0, 10)));
    const points = [];
    let totalRejected = 0;
    let totalAccepted = 0;
    for (let d = days; d >= 0; d--) {
      const day = isoDay(d);
      const retro = SCAM_REJECTIONS.filter((r) => r.day === day && r.stage === 'retro').reduce((t, r) => t + r.n, 0);
      const acc = (accepted.get(day) ?? 0) + retro;
      const rejected_llm = SCAM_REJECTIONS
        .filter((r) => r.day === day && r.stage === 'llm')
        .reduce((s, r) => s + r.n, 0);
      const rejected_rule = SCAM_REJECTIONS
        .filter((r) => r.day === day && r.stage !== 'llm')
        .reduce((s, r) => s + r.n, 0);
      const rejected = rejected_rule + rejected_llm;
      if (!acc && !rejected) continue;
      totalRejected += rejected;
      totalAccepted += acc;
      points.push({
        day,
        rejected_rule,
        rejected_llm,
        accepted: acc,
        scam_rate: +(rejected / (rejected + acc)).toFixed(4),
      });
    }
    return delay({
      points,
      overall_rate: +(totalRejected / ((totalRejected + totalAccepted) || 1)).toFixed(4),
    });
  },

  async scamReasons(): Promise<ScamReasonsResponse> {
    const byCode = new Map<string, number>();
    for (const r of SCAM_REJECTIONS) byCode.set(r.code, (byCode.get(r.code) ?? 0) + r.n);
    const reasons = [...byCode.entries()]
      .map(([reason_code, count]) => ({ reason_code, count }))
      .sort((a, b) => b.count - a.count)
      .slice(0, TOP_REASONS);
    return delay({ reasons });
  },

  async gateAccuracy(): Promise<GateAccuracyResponse> {
    const { acceptedTotal, hiddenTotal, exonerated } = SNAPSHOT;
    return delay({
      days: 30,
      m1_escape_rate: +(hiddenTotal / acceptedTotal).toFixed(4),
      m1_flagged_after_accept: hiddenTotal,
      m1_accepted: acceptedTotal,
      m2_wrongful_hide_rate: +(exonerated / hiddenTotal).toFixed(4),
      m2_proven_legit: exonerated,
      m2_hidden_non_flagged: hiddenTotal,
    });
  },

  async listings(f: ListingsFilter): Promise<Paginated<Listing>> {
    const all = buildListings();
    let rows: Listing[] = all.filter((l) => {
      if (f.hood && hoodId(l.neighborhood) !== f.hood) return false;
      if (!matchesBeds(l.beds, f.beds_min, f.beds_max)) return false;
      if (f.min_price && (l.price ?? 0) < f.min_price) return false;
      if (f.max_price && (l.price ?? Infinity) > f.max_price) return false;
      if (f.min_sqft && (l.sqft ?? 0) < f.min_sqft) return false;
      if (f.min_dom != null && (l.days_on_market ?? -1) < f.min_dom)
        return false;
      if (f.reposted && l.repost_count < 2) return false;
      if (f.has_concession && l.concessions.length === 0) return false;
      if (f.has_price_cut && l.price_cut == null) return false;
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
      if (!matchesBeds(l.beds, f.beds_min, f.beds_max)) return false;
      if (f.min_price && (l.price ?? 0) < f.min_price) return false;
      if (f.max_price && (l.price ?? Infinity) > f.max_price) return false;
      return true;
    });
    return delay(rows);
  },

  async neighborhoodsGeo(): Promise<HoodCollection> {
    const stats = await mockClient.neighborhoodStats();
    const byId = new Map(stats.map((st) => [st.neighborhood_id, st]));
    const features = HOOD_SHAPES.features.map((f) => ({
      type: 'Feature' as const,
      id: f.properties.id,
      geometry: f.geometry,
      properties: {
        id: f.properties.id,
        name: f.properties.name,
        median_rent: byId.get(f.properties.id)?.median_rent ?? null,
        inventory: byId.get(f.properties.id)?.inventory ?? 0,
      },
    }));
    return delay({ type: 'FeatureCollection', features });
  },

  async lastRun(): Promise<LastRun> {
    const state = mockRunState();
    const intervalHours = 2;
    const now = new Date(AS_OF.getTime() + 150 * 60 * 1000);
    const finished =
      state === 'stale'
        ? new Date(now.getTime() - (intervalHours * 2 + 1) * 60 * 60 * 1000)
        : new Date(now.getTime() - 4 * 60 * 1000);
    const started = new Date(finished.getTime() - 7 * 60 * 1000);
    const run = SNAPSHOT.run;
    return delay({
      id: 1,
      started_at: started.toISOString(),
      finished_at: finished.toISOString(),
      status: state === 'degraded' ? 'degraded' : 'ok',
      pages_fetched: run.pages_fetched,
      new_count: run.new_count,
      delisted_count: run.delisted_count,
      rejected_rule: run.rejected_rule,
      rejected_regate: run.rejected_regate,
      rejected_llm: run.rejected_llm,
      parse_errors: run.parse_errors,
      llm_failopen: 0,
      error: null,
      scrape_interval_hours: intervalHours,
      stale: state === 'stale',
      matviews_refreshed: state === 'degraded' ? false : true,
      snapshot_stale: state === 'degraded',
    });
  },

  async listingDetail(id: number): Promise<ListingDetail> {
    const detail = buildDetail(id);
    if (!detail) throw new Error(`GET /listings/${id} failed: 404 Not Found`);
    return delay(detail);
  },

  async neighborhoods(): Promise<Neighborhood[]> {
    return delay(NEIGHBORHOODS);
  },
};

function hoodId(name: string | null): number | null {
  const n = NEIGHBORHOODS.find((h) => h.name === name);
  return n ? n.id : null;
}

function computeMarket(): MarketResponse {
  const active = buildListings().filter((l) => l.price != null && l.beds != null);
  const price = (l: Listing) => l.price as number;

  const byBucket = new Map<number, number[]>();
  for (const l of active) {
    const b = Math.min(l.beds as number, 5);
    (byBucket.get(b) ?? byBucket.set(b, []).get(b)!).push(price(l));
  }
  const by_beds = [...byBucket.entries()]
    .sort((a, b) => a[0] - b[0])
    .map(([b, prices]) => {
      const s = prices.sort((x, y) => x - y);
      return {
        beds: b,
        label: b === 5 ? '5+' : String(b),
        count: s.length,
        p10: pctl(s, 0.1),
        p25: pctl(s, 0.25),
        median: pctl(s, 0.5),
        p75: pctl(s, 0.75),
        p90: pctl(s, 0.9),
      };
    });

  const supply = [];
  for (let d = 13; d >= 0; d--) {
    const day = isoDay(d);
    supply.push({
      day,
      new_count: ALL.filter((l) => l.first_seen.startsWith(day)).length,
      delisted_count: ALL.filter((l) => l.delisted_at?.startsWith(day)).length,
    });
  }

  const has: Record<string, (l: Listing) => boolean> = {
    pets_any: (l) => l.amenities.pets_cat || l.amenities.pets_dog,
    cat: (l) => l.amenities.pets_cat,
    dog: (l) => l.amenities.pets_dog,
    laundry_in_unit: (l) => l.amenities.laundry === 'in_unit',
    parking: (l) => ['garage', 'off_street', 'carport'].includes(l.amenities.parking ?? ''),
    furnished: (l) => l.amenities.furnished,
    no_smoking: (l) => l.amenities.no_smoking,
  };
  const amenities = Object.keys(has).map((key) => {
    const withFlag = active.filter(has[key]);
    return {
      key,
      share: +(withFlag.length / active.length).toFixed(4),
      median_price: median(withFlag.map(price)),
      median_price_without: median(active.filter((l) => !has[key](l)).map(price)),
    };
  });

  const disc = (f: (l: Listing) => boolean) =>
    +(active.filter(f).length / active.length).toFixed(4);
  return {
    by_beds,
    supply,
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

const countBy = (keys: string[]) => {
  const m = new Map<string, number>();
  for (const k of keys) m.set(k, (m.get(k) ?? 0) + 1);
  return m;
};

type Ring = number[][];
const insideRing = (x: number, y: number, ring: Ring): boolean => {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [xi, yi] = ring[i];
    const [xj, yj] = ring[j];
    if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
};

function pointInHood(hood: number, rand: () => number): [number, number] {
  const shape = HOOD_SHAPES.features.find((f) => f.properties.id === hood)!;
  const rings = shape.geometry.coordinates.map((p) => p[0]);
  const all = rings.flat();
  const xs = all.map((c) => c[0]);
  const ys = all.map((c) => c[1]);
  const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  for (let i = 0; i < 200; i++) {
    const x = x0 + rand() * (x1 - x0);
    const y = y0 + rand() * (y1 - y0);
    if (rings.some((r) => insideRing(x, y, r))) return [x, y];
  }
  return [(x0 + x1) / 2, (y0 + y1) / 2];
}

let geoCache: GeoListing[] | null = null;
function buildGeoListings(): GeoListing[] {
  if (geoCache) return geoCache;
  const rand = rng(4242);
  geoCache = buildListings().map((l) => {
    const [lng, lat] = pointInHood(hoodId(l.neighborhood)!, rand);
    return {
      cl_post_id: l.cl_post_id,
      lat: +lat.toFixed(6),
      lng: +lng.toFixed(6),
      price: l.price,
      beds: l.beds,
    };
  });
  return geoCache;
}

const hoodName = new Map(NEIGHBORHOODS.map((n) => [n.id, n.name]));
const bedsLabel = (b: number) => (b === 0 ? 'Studio' : b >= 5 ? '5+ BR' : `${b} BR`);
const withTime = (iso: string) => iso.replace('Z', ':00Z');

function buildAll(): DetailListing[] {
  const asOf = AS_OF.getTime();
  const rows: DetailListing[] = [];
  for (const r of ROWS) {
    if (!hoodName.has(r.h)) continue;
    const end = r.gone ? Date.parse(r.gone) : asOf;
    const dom = Math.max(0, Math.round((end - Date.parse(r.post)) / DAY_MS));
    if (dom > 90) continue;
    const cutPct = r.p < r.p0 ? +((r.p - r.p0) / r.p0).toFixed(4) : null;
    const first_seen = withTime(r.seen);
    rows.push({
      cl_post_id: r.id,
      title: `${bedsLabel(r.b)} in ${hoodName.get(r.h)}`,
      price: r.p,
      beds: r.b,
      baths: r.ba,
      sqft: r.sq,
      neighborhood: hoodName.get(r.h)!,
      posted_at: withTime(r.post),
      first_seen,
      days_on_market: dom,
      url: '',
      concessions: r.con,
      vs_market: null,
      comp_count: null,
      price_cut:
        cutPct != null
          ? { amount: r.p - r.p0, pct: cutPct, since: withTime(r.cut!) }
          : null,
      repost_count: r.rep,
      group_first_seen: r.rep0 ? withTime(r.rep0) : first_seen,
      amenities: {
        pets_cat: r.cat,
        pets_dog: r.dog,
        furnished: false,
        no_smoking: r.ns,
        laundry: r.lau,
        parking: r.par,
        housing_type: r.ht,
      },
      delisted_at: r.gone ? withTime(r.gone) : null,
      final_price: r.gone ? r.p : null,
      total_cut_pct: r.gone ? cutPct : null,
    });
  }
  const comps = addComps(rows);
  return comps;
}

function addComps(rows: DetailListing[]): DetailListing[] {
  // Fair-price gauge: price vs the median of same hood×beds comps (>= 4 rows),
  // mirroring the backend. V1 comp fallback ladder: a thin hood×beds bucket
  // falls back to the citywide-by-beds tier (>= 8 rows, comps.
  // citywide_beds_median_cte's mock counterpart) instead of going straight to
  // null — flagged via vs_market_citywide so the UI labels it as a wider read.
  // Only a bucket thin even citywide stays null.
  const COMP_MIN = 4;
  const CITYWIDE_MIN = 8;
  const buckets = new Map<string, DetailListing[]>();
  const cityBuckets = new Map<number, DetailListing[]>();
  for (const l of rows) {
    if (l.beds == null || l.price == null) continue;
    (cityBuckets.get(l.beds) ?? cityBuckets.set(l.beds, []).get(l.beds)!).push(l);
    if (l.neighborhood == null) continue;
    const key = `${l.neighborhood}|${l.beds}`;
    (buckets.get(key) ?? buckets.set(key, []).get(key)!).push(l);
  }
  const cityMedians = new Map<number, { median: number; n: number }>();
  for (const [beds, group] of cityBuckets) {
    if (group.length < CITYWIDE_MIN) continue;
    cityMedians.set(beds, { median: median(group.map((l) => l.price))!, n: group.length });
  }
  for (const group of buckets.values()) {
    if (group.length < COMP_MIN) continue;
    const med = median(group.map((l) => l.price))!;
    for (const l of group) {
      l.vs_market = +((l.price! - med) / med).toFixed(4);
      l.comp_count = group.length;
    }
  }
  for (const l of rows) {
    if (l.vs_market != null || l.beds == null || l.price == null) continue;
    const city = cityMedians.get(l.beds);
    if (!city) continue;
    l.vs_market = +((l.price! - city.median) / city.median).toFixed(4);
    l.comp_count = city.n;
    l.vs_market_citywide = true;
  }
  return rows;
}

const ALL = buildAll();

function buildListings(): DetailListing[] {
  return ALL.filter((l) => l.delisted_at === null);
}


// --- per-listing detail generator (mock parity with GET /listings/{id}) -----
// Derives a full ListingDetail from an existing mock row so the detail page runs
// standalone. Deterministic (row fields are seeded), honest about thin data:
// comps stay null when the row's bucket is too small.

function buildDetail(id: number): ListingDetail | null {
  const l = buildListings().find((r) => r.cl_post_id === id);
  if (!l) return null;
  // Same id must render delisted here iff it's in the Gone archive — buildDelisted
  // is the single source of truth for delisted status (no independent coin flip).
  const delisted = buildDelisted().find((r) => r.cl_post_id === id) ?? null;

  const first = l.group_first_seen;
  const dom = l.days_on_market ?? daysSinceIso(first);

  // Comps: reuse the row's hood×beds (or citywide-fallback) bucket —
  // comp_count/vs_market/vs_market_citywide already set by buildListings.
  const compN = l.comp_count ?? 0;
  const isCitywide = l.vs_market_citywide === true;
  const hasComps = l.price != null && l.vs_market != null;
  const median = hasComps ? Math.round(l.price! / (1 + l.vs_market!)) : null;
  const comps: ListingDetail['comps'] = {
    n: compN,
    median,
    // No IQR/percentile at the citywide tier — mirrors the backend's
    // median-only citywide_beds_median_cte fallback (V1 comp ladder).
    p25: hasComps && !isCitywide ? Math.round(median! * 0.9) : null,
    p75: hasComps && !isCitywide ? Math.round(median! * 1.12) : null,
    // percentile ≈ position within the bucket implied by vs_market.
    percentile:
      hasComps && !isCitywide
        ? +Math.min(1, Math.max(0, 0.5 + l.vs_market! * 2.5)).toFixed(2)
        : null,
    is_citywide: isCitywide,
  };

  // Repost group: synthesize members spanning the group's life when reposted.
  const repost_group =
    l.repost_count >= 2 ? buildGroup(l, delisted?.delisted_at ?? null) : null;

  const lifecycle: ListingDetail['lifecycle'] = {
    posted_at: l.posted_at,
    first_seen: l.first_seen,
    last_seen: delisted?.delisted_at ?? l.first_seen,
    delisted_at: delisted?.delisted_at ?? null,
    days_on_market: dom,
    status: delisted ? 'delisted' : 'active',
  };

  const post_mortem: ListingDetail['post_mortem'] = delisted
    ? {
        final_price: delisted.final_price,
        initial_price:
          delisted.total_cut_pct != null && delisted.final_price != null
            ? Math.round(delisted.final_price / (1 + delisted.total_cut_pct))
            : delisted.final_price,
        total_cut_pct: delisted.total_cut_pct,
        days_tracked: dom,
      }
    : null;

  // Timeline: a single flat point unless the row carries a cut, in which case
  // synthesize initial→final so the multi-point chart branch is exercisable.
  const price_timeline =
    l.price_cut != null && l.price != null
      ? [
          { price: l.price - l.price_cut.amount, observed_at: l.first_seen }, // amount is negative
          { price: l.price, observed_at: l.price_cut.since },
        ]
      : [{ price: l.price ?? 0, observed_at: l.first_seen }];

  return {
    listing: l,
    price_timeline,
    comps,
    repost_group,
    lifecycle,
    post_mortem,
  };
}

// selfDelistedAt: the viewed listing's own delisted_at (null = still active) —
// keeps the chain's "this listing" row consistent with the page's own status.
function buildGroup(
  l: DetailListing,
  selfDelistedAt: string | null,
): ListingDetail['repost_group'] {
  const size = l.repost_count;
  const startDays = daysSinceIso(l.group_first_seen);
  const members = Array.from({ length: size }, (_, i) => {
    const isSelf = i === size - 1; // newest relist = the one we're viewing
    const seenDaysAgo = Math.round((startDays * (size - 1 - i)) / size);
    return {
      cl_post_id: isSelf ? l.cl_post_id : l.cl_post_id - (i + 1),
      title: isSelf ? l.title : `${l.title} (relist ${i + 1})`,
      price: l.price,
      first_seen: isoDay(seenDaysAgo) + 'T12:00:00Z',
      delisted_at: isSelf
        ? selfDelistedAt
        : isoDay(Math.max(0, seenDaysAgo - 3)) + 'T12:00:00Z',
      is_self: isSelf,
    };
  });
  return {
    group_id: `mock-${l.cl_post_id}`,
    total_listings: size,
    group_first_seen: l.group_first_seen,
    members,
  };
}

function daysSinceIso(iso: string): number {
  const now = AS_OF.getTime();
  return Math.max(0, Math.round((now - new Date(iso).getTime()) / 86400000));
}

// --- Gone: recently-delisted archive feed ----------------------------------
// Mirror the backend visibility contract: status defaults to 'active' (live
// rows only, served by the inner handler above), 'delisted' browses the
// archive, 'all' merges both. Wrapped rather than editing the object literal
// above so this stays a pure append.

function buildDelisted(): DelistedListing[] {
  return ALL.filter((l) => l.delisted_at !== null)
    .map((l) => l as DelistedListing)
    .sort((a, b) => b.delisted_at.localeCompare(a.delisted_at));
}

const activeListings = mockClient.listings;
mockClient.listings = async (f) => {
  const status = f.status ?? 'active';
  if (status === 'active') return activeListings(f);
  // 'delisted' → archive only; 'all' → archive merged with the active universe.
  const universe =
    status === 'all' ? [...buildDelisted(), ...buildListings()] : buildDelisted();
  const rows = universe.filter((l) => {
    if (f.hood && hoodId(l.neighborhood) !== f.hood) return false;
    if (!matchesBeds(l.beds, f.beds_min, f.beds_max)) return false;
    if (f.min_price && (l.price ?? 0) < f.min_price) return false;
    if (f.max_price && (l.price ?? Infinity) > f.max_price) return false;
    return true;
  });
  const page = f.page ?? 1;
  const start = (page - 1) * 25;
  return delay({ data: rows.slice(start, start + 25), page, total: rows.length });
};
// --- negotiation climate (mock) --------------------------------------------
// Standalone endpoint (not on ApiClient); useNegotiation dispatches on USE_MOCK.
// Derived from the mock listing set so hood/beds filters propagate and BOTH the
// sparse and full-data states are reachable.
import type { NegotiationFilter, NegotiationResponse } from '../types';

export function mockNegotiation(
  f: NegotiationFilter,
): Promise<NegotiationResponse> {
  const active = buildDelisted().filter(
    (l) =>
      (f.hood === undefined || hoodId(l.neighborhood) === f.hood) &&
      matchesBeds(l.beds, f.beds_min, f.beds_max),
  );

  // Time-to-delist proxy: days_on_market medians by beds and by hood.
  const bedsMap = new Map<number, number[]>();
  const hoodMap = new Map<number, number[]>();
  for (const l of active) {
    const dom = l.days_on_market ?? 0;
    if (l.beds != null) {
      const b = Math.min(l.beds, 5); // collapse to the "5+" bucket
      (bedsMap.get(b) ?? bedsMap.set(b, []).get(b)!).push(dom);
    }
    const id = hoodId(l.neighborhood);
    if (id != null) (hoodMap.get(id) ?? hoodMap.set(id, []).get(id)!).push(dom);
  }
  const by_beds = [...bedsMap.entries()]
    .sort((a, b) => a[0] - b[0])
    .map(([beds, ds]) => ({ beds, median_days: median(ds) ?? 0, n: ds.length }));
  const by_hood = [...hoodMap.entries()]
    .map(([id, ds]) => ({
      neighborhood_id: id,
      name: NEIGHBORHOODS.find((n) => n.id === id)!.name,
      median_days: median(ds) ?? 0,
      n: ds.length,
    }))
    .sort((a, b) => b.n - a.n);

  return delay({ time_to_delist: { by_beds, by_hood } });
}
