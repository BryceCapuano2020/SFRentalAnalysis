// Interactive map: active listings as pine dots + neighborhood median-rent
// choropleth. Filters (beds + price) live in the URL, matching the rest of the
// app. Basemap: CARTO light raster (free, OSM+CARTO attribution).

import { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import maplibregl from 'maplibre-gl';
import type {
  GeoJSONSource,
  MapLayerMouseEvent,
  StyleSpecification,
} from 'maplibre-gl';
import 'maplibre-gl/dist/maplibre-gl.css';
import type { FeatureCollection } from 'geojson';
import { USE_MOCK } from '../api';
import { useListingsGeo, useNeighborhoodsGeo } from '../api/queries';
import { useDebouncedValue } from '../hooks/useDebouncedValue';
import { BedroomRangeFilter } from '../components/BedroomRangeFilter';
import { useUrlState } from '../state/useUrlState';
import { bedsLabel, fmtUsd } from '../utils/format';
import { listingsToGeoJSON, rentScale } from '../utils/geo';
import { BlockSkeleton } from '../components/Skeleton';
import type { GeoFilter } from '../api/types';

const SF_CENTER: [number, number] = [-122.444, 37.759];
const EMPTY_FC: FeatureCollection = { type: 'FeatureCollection', features: [] };

// CARTO light raster — fits the paper theme; free with OSM+CARTO attribution.
// No `glyphs` endpoint: that's only needed for symbol-layer text, and text
// labels would require a third-party (or self-hosted) font server. Cluster
// density is conveyed by circle size/color instead (see `clusters` layer).
const CARTO_BASEMAP: StyleSpecification = {
  version: 8,
  sources: {
    carto: {
      type: 'raster',
      tiles: ['https://basemaps.cartocdn.com/light_all/{z}/{x}/{y}.png'],
      tileSize: 256,
      attribution:
        '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors © <a href="https://carto.com/attributions">CARTO</a>',
    },
  },
  layers: [{ id: 'carto', type: 'raster', source: 'carto' }],
};

const PLAIN_BASEMAP: StyleSpecification = {
  version: 8,
  sources: {},
  layers: [{ id: 'paper', type: 'background', paint: { 'background-color': '#eef1ee' } }],
};
const BASEMAP = USE_MOCK ? PLAIN_BASEMAP : CARTO_BASEMAP;

const NO_DATA = 'rgba(23,96,74,0.05)';
const escapeHtml = (s: string) =>
  s.replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]!));

interface Hover {
  name: string;
  median: number | null;
  x: number;
  y: number;
}

// Exact cluster count on hover — no `text-field`/symbol layer (and thus no
// glyphs endpoint) needed; the circle's size/color step already conveys
// relative density at a glance.
interface ClusterHover {
  count: number;
  x: number;
  y: number;
}

// Raw map URL params — bmin/bmax (bedroom range) + min_price/max_price kept as
// strings 1:1 with the query keys; `filter` below derives the typed GeoFilter
// used for fetching.
interface MapUrlFilters {
  bmin: string;
  bmax: string;
  min_price: string;
  max_price: string;
}

function parseMapUrlFilters(p: URLSearchParams): MapUrlFilters {
  return {
    bmin: p.get('bmin') ?? '',
    bmax: p.get('bmax') ?? '',
    min_price: p.get('min_price') ?? '',
    max_price: p.get('max_price') ?? '',
  };
}

function serializeMapUrlFilters(
  patch: Partial<MapUrlFilters>,
  _current: MapUrlFilters,
  base: URLSearchParams,
): URLSearchParams {
  const p = new URLSearchParams(base);
  for (const [k, v] of Object.entries(patch)) {
    if (v) p.set(k, v);
    else p.delete(k);
  }
  return p;
}

export function MapView() {
  const navigate = useNavigate();
  const [urlFilters, setUrlFilter] = useUrlState(parseMapUrlFilters, serializeMapUrlFilters);
  const bminRaw = urlFilters.bmin;
  const bmaxRaw = urlFilters.bmax;
  const minPrice = urlFilters.min_price;
  const maxPrice = urlFilters.max_price;
  const filter: GeoFilter = useMemo(
    () => ({
      beds_min: /^\d+$/.test(bminRaw) ? Number(bminRaw) : undefined,
      beds_max: /^\d+$/.test(bmaxRaw) ? Number(bmaxRaw) : undefined,
      min_price: minPrice ? Number(minPrice) : undefined,
      max_price: maxPrice ? Number(maxPrice) : undefined,
    }),
    [bminRaw, bmaxRaw, minPrice, maxPrice],
  );
  const setParam = (k: keyof MapUrlFilters, v: string) => setUrlFilter({ [k]: v });
  const setBeds = (r: { bedsMin?: number; bedsMax?: number }) =>
    setUrlFilter({
      bmin: r.bedsMin != null ? String(r.bedsMin) : '',
      bmax: r.bedsMax != null ? String(r.bedsMax) : '',
    });

  // Price inputs: draft state keeps the input responsive per keystroke; only
  // the debounced value pushes to the URL (and re-queries). Resync the draft
  // when the URL changes externally (filter reset, back/forward nav).
  const [minDraft, setMinDraft] = useState(minPrice);
  const [maxDraft, setMaxDraft] = useState(maxPrice);
  useEffect(() => setMinDraft(minPrice), [minPrice]);
  useEffect(() => setMaxDraft(maxPrice), [maxPrice]);
  const debouncedMin = useDebouncedValue(minDraft, 300);
  const debouncedMax = useDebouncedValue(maxDraft, 300);
  useEffect(() => {
    if (debouncedMin !== minPrice) setParam('min_price', debouncedMin);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debouncedMin]);
  useEffect(() => {
    if (debouncedMax !== maxPrice) setParam('max_price', debouncedMax);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debouncedMax]);

  const { data: listings, isLoading, isError } = useListingsGeo(filter);
  const { data: hoods } = useNeighborhoodsGeo();
  const scale = useMemo(() => rentScale(hoods), [hoods]);
  // Same choropleth data, as a keyboard/screen-reader/touch-reachable table —
  // the fill color ramp has no non-mouse equivalent otherwise. Alphabetical
  // so it's scannable without the map's spatial layout.
  const hoodRows = useMemo(
    () =>
      hoods
        ? [...hoods.features].sort((a, b) =>
            a.properties.name.localeCompare(b.properties.name),
          )
        : [],
    [hoods],
  );

  // Read inside the once-registered map click handler below without going stale.
  const filterRef = useRef(filter);
  filterRef.current = filter;

  const [showChoropleth, setShowChoropleth] = useState(true);
  const [hover, setHover] = useState<Hover | null>(null);
  const [clusterHover, setClusterHover] = useState<ClusterHover | null>(null);
  const [ready, setReady] = useState(false);

  const mapEl = useRef<HTMLDivElement>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const popupRef = useRef<maplibregl.Popup | null>(null);

  // Init the map once; add empty sources/layers + interactions on load.
  useEffect(() => {
    if (!mapEl.current) return;
    const map = new maplibregl.Map({
      container: mapEl.current,
      style: BASEMAP,
      center: SF_CENTER,
      zoom: 11.4,
      maxZoom: 18, // CARTO raster tops out ~z18-19; beyond renders a grey void.
      renderWorldCopies: false, // no triple SF across repeated world copies at min zoom.
      // Default attributionControl always docks bottom-right, colliding with
      // .map-legend there. Disable it and re-add at top-left (the only free
      // corner) — OSM/CARTO attribution must stay visible per their terms.
      attributionControl: false,
    });
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right');
    map.addControl(new maplibregl.AttributionControl({ compact: true }), 'top-left');

    // Swallow benign aborted-tile fetches (status 0 / AbortError) from rapid
    // pan-zoom; surface everything else.
    map.on('error', (e) => {
      const err = e.error as (Error & { status?: number }) | undefined;
      if (err && (err.name === 'AbortError' || err.status === 0)) return;
      console.error(err ?? e);
    });

    map.on('load', () => {
      map.addSource('hoods', { type: 'geojson', data: EMPTY_FC });
      map.addLayer({
        id: 'hood-fill',
        type: 'fill',
        source: 'hoods',
        paint: { 'fill-color': NO_DATA, 'fill-opacity': 0.72 },
      });
      map.addLayer({
        id: 'hood-line',
        type: 'line',
        source: 'hoods',
        paint: { 'line-color': '#17604a', 'line-width': 0.6, 'line-opacity': 0.45 },
      });

      // Clustered so inventory growth doesn't degrade into thousands of
      // overlapping circles: MapLibre buckets points client-side (supercluster
      // under the hood) below clusterMaxZoom; `unclustered-point` picks up
      // whatever's left at the current zoom.
      map.addSource('listings', {
        type: 'geojson',
        data: EMPTY_FC,
        cluster: true,
        clusterRadius: 50,
        clusterMaxZoom: 14,
      });
      map.addLayer({
        id: 'clusters',
        type: 'circle',
        source: 'listings',
        filter: ['has', 'point_count'],
        paint: {
          'circle-radius': ['step', ['get', 'point_count'], 14, 10, 18, 50, 24],
          'circle-color': ['step', ['get', 'point_count'], '#5f9c86', 10, '#17604a', 50, '#0f4736'],
          'circle-opacity': 0.85,
          'circle-stroke-color': '#ffffff',
          'circle-stroke-width': 1,
        },
      });
      map.addLayer({
        id: 'unclustered-point',
        type: 'circle',
        source: 'listings',
        filter: ['!', ['has', 'point_count']],
        paint: {
          'circle-radius': [
            'interpolate', ['linear'], ['coalesce', ['get', 'price'], 3000],
            1500, 3, 8000, 8,
          ],
          'circle-color': '#17604a',
          'circle-opacity': 0.85,
          'circle-stroke-color': '#ffffff',
          'circle-stroke-width': 1,
        },
      });

      // Clicking a cluster zooms/expands it; clicking an individual point
      // keeps the existing detail popup.
      map.on('click', 'clusters', async (e: MapLayerMouseEvent) => {
        const f = e.features?.[0];
        if (!f || f.geometry.type !== 'Point') return;
        const clusterId = (f.properties as Record<string, unknown>).cluster_id as number;
        const source = map.getSource('listings') as GeoJSONSource;
        const zoom = await source.getClusterExpansionZoom(clusterId);
        map.easeTo({ center: f.geometry.coordinates as [number, number], zoom });
      });

      map.on('click', 'unclustered-point', (e: MapLayerMouseEvent) => {
        const f = e.features?.[0];
        if (!f || f.geometry.type !== 'Point') return;
        const p = f.properties as Record<string, unknown>;
        popupRef.current?.remove();
        popupRef.current = new maplibregl.Popup({ offset: 12, maxWidth: '260px' })
          .setLngLat(f.geometry.coordinates as [number, number])
          .setHTML(popupHTML(p))
          .addTo(map);
        // Popup content is raw HTML (not React), so the internal link needs a
        // manual click handler to route via the SPA instead of a full reload.
        popupRef.current
          .getElement()
          .querySelector('.mp-title')
          ?.addEventListener('click', (ev) => {
            ev.preventDefault();
            navigate(`/listing/${p.cl_post_id}`);
          });
      });
      const setCursor = (c: string) => () => (map.getCanvas().style.cursor = c);
      map.on('mouseenter', 'clusters', setCursor('pointer'));
      map.on('mouseleave', 'clusters', setCursor(''));
      map.on('mouseenter', 'unclustered-point', setCursor('pointer'));
      map.on('mouseleave', 'unclustered-point', setCursor(''));

      // A dot/cluster sits on top of its hood — MapLibre fires handlers for
      // every layer under the cursor, so click/hover both need this same
      // precedence check to let the point/cluster win over the hood below it.
      const hasPointFeature = (point: maplibregl.Point) =>
        map.queryRenderedFeatures(point, { layers: ['clusters', 'unclustered-point'] }).length > 0;

      // No symbol layer/glyphs for an on-map count label — surface the exact
      // point_count via the same hover-tip affordance the hood choropleth
      // uses below, keyed on the layer's own `point_count` property.
      map.on('mousemove', 'clusters', (e: MapLayerMouseEvent) => {
        const p = e.features?.[0]?.properties as Record<string, unknown> | undefined;
        if (!p) return;
        setClusterHover({ count: Number(p.point_count ?? 0), x: e.point.x, y: e.point.y });
      });
      map.on('mouseleave', 'clusters', () => setClusterHover(null));

      map.on('mousemove', 'hood-fill', (e: MapLayerMouseEvent) => {
        // Let the cluster/point tooltip win instead of stacking both.
        if (hasPointFeature(e.point)) {
          setHover(null);
          return;
        }
        const p = e.features?.[0]?.properties as Record<string, unknown> | undefined;
        if (!p) return;
        const median = p.median_rent;
        setHover({
          name: String(p.name),
          median: median == null ? null : Number(median),
          x: e.point.x,
          y: e.point.y,
        });
      });
      map.on('mouseenter', 'hood-fill', setCursor('pointer'));
      map.on('mouseleave', 'hood-fill', () => {
        setHover(null);
        map.getCanvas().style.cursor = '';
      });

      // Zoom/pan (scroll-wheel zoom, cluster-expand easeTo, drag) moves the
      // map under a stationary cursor with no mousemove to re-sync the
      // tooltip position — clear it rather than leave it pinned to stale data.
      const clearHovers = () => {
        setHover(null);
        setClusterHover(null);
      };
      map.on('zoomstart', clearHovers);
      map.on('movestart', clearHovers);

      // Drill through to Listings pre-filtered by this neighborhood (+ beds
      // and price, if the map's filters are set). Listings reads price as
      // `min`/`max` (state/listingsFilters.ts), not the map's own
      // `min_price`/`max_price` URL keys — match its convention, not ours.
      map.on('click', 'hood-fill', (e: MapLayerMouseEvent) => {
        const p = e.features?.[0]?.properties as Record<string, unknown> | undefined;
        if (!p) return;
        // A dot sits on top of its hood — MapLibre fires both handlers on
        // click, so bail here and let the dot's popup take precedence.
        if (hasPointFeature(e.point)) return;
        navigate(`/listings?${hoodDrillthroughParams(Number(p.id), filterRef.current)}`);
      });

      setReady(true);
    });

    mapRef.current = map;
    // Dev-only handle for UI verification (stripped from production builds).
    if (import.meta.env.DEV) (window as unknown as { __map?: maplibregl.Map }).__map = map;
    return () => {
      map.remove();
      mapRef.current = null;
      if (import.meta.env.DEV) (window as unknown as { __map: maplibregl.Map | null }).__map = null;
      setReady(false);
    };
    // `navigate` (react-router) is a stable reference — safe to add without
    // re-running this (expensive, map-init) effect on every render.
  }, [navigate]);

  // Push listing markers whenever the filtered data changes.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    (map.getSource('listings') as GeoJSONSource | undefined)?.setData(
      listingsToGeoJSON(listings ?? []),
    );
  }, [listings, ready]);

  // Push polygons + recompute the rent color ramp (light → dark pine).
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready || !hoods) return;
    (map.getSource('hoods') as GeoJSONSource | undefined)?.setData(hoods);
    if (!scale) return;
    map.setPaintProperty(
      'hood-fill',
      'fill-color',
      scale.max === scale.min
        ? '#5f9c86'
        : [
            'case', ['==', ['get', 'median_rent'], null], NO_DATA,
            ['interpolate', ['linear'], ['get', 'median_rent'],
              scale.min, '#cfe3da', scale.max, '#0f4736'],
          ],
    );
  }, [hoods, scale, ready]);

  // Toggle the choropleth layers.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    const v = showChoropleth ? 'visible' : 'none';
    map.setLayoutProperty('hood-fill', 'visibility', v);
    map.setLayoutProperty('hood-line', 'visibility', v);
    if (!showChoropleth) setHover(null);
  }, [showChoropleth, ready]);

  return (
    <div>
      <h1 className="page-title">Map</h1>

      <div className="filterbar">
        <BedroomRangeFilter
          idPrefix="m-beds"
          value={{ bedsMin: filter.beds_min, bedsMax: filter.beds_max }}
          onChange={setBeds}
        />
        <div className="field">
          <label htmlFor="m-min">Min price</label>
          <input
            id="m-min"
            type="number"
            placeholder="0"
            value={minDraft}
            onChange={(e) => setMinDraft(e.target.value)}
          />
        </div>
        <div className="field">
          <label htmlFor="m-max">Max price</label>
          <input
            id="m-max"
            type="number"
            placeholder="Any"
            value={maxDraft}
            onChange={(e) => setMaxDraft(e.target.value)}
          />
        </div>
        <button
          className={`segmented map-toggle${showChoropleth ? ' on' : ''}`}
          onClick={() => setShowChoropleth((s) => !s)}
          aria-pressed={showChoropleth}
        >
          Choropleth
        </button>
      </div>

      <div className="map-panel">
        <div ref={mapEl} className="map-canvas" />

        {isLoading && (
          <div className="map-overlay-skel">
            <BlockSkeleton height="100%" />
          </div>
        )}
        {isError && <div className="map-overlay err">Failed to load listings</div>}
        {!isLoading && !isError && listings?.length === 0 && (
          <div className="map-overlay">No listings match these filters</div>
        )}

        {!isLoading && !isError && (
          <div className="map-count mono">{listings?.length ?? 0} listings</div>
        )}

        {showChoropleth && scale && (
          // pointer-events:none lets clicks reach the attribution button beneath it.
          <div className="map-legend" style={{ pointerEvents: 'none' }}>
            <div className="ml-title eyebrow">Median rent</div>
            <div className="ml-bar" />
            <div className="ml-scale mono">
              <span>{fmtUsd(scale.min)}</span>
              <span>{fmtUsd(scale.max)}</span>
            </div>
          </div>
        )}

        {hover && (
          <div className="map-tip" style={{ left: hover.x + 14, top: hover.y + 14 }}>
            <div className="mt-name">{hover.name}</div>
            <div className="mt-median mono">
              {hover.median == null ? 'No data' : `${fmtUsd(hover.median)}/mo`}
            </div>
          </div>
        )}

        {clusterHover && (
          <div
            className="map-tip"
            style={{ left: clusterHover.x + 14, top: clusterHover.y + 14 }}
          >
            <div className="mt-name">{clusterHover.count} listings</div>
          </div>
        )}
      </div>

      {hoodRows.length > 0 && (
        // Non-mouse path to the choropleth's data: the fill color ramp has no
        // touch or keyboard equivalent, so the same neighborhood → median
        // figures are always reachable here as a real table.
        <details className="hood-table-fallback">
          <summary className="eyebrow">Neighborhood median rents (table)</summary>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th scope="col">Neighborhood</th>
                  <th scope="col" className="num">
                    Median rent
                  </th>
                </tr>
              </thead>
              <tbody>
                {hoodRows.map((f) => (
                  <tr key={f.properties.id}>
                    <td>{f.properties.name}</td>
                    <td className="num mono">
                      {f.properties.median_rent == null
                        ? 'Too few comps'
                        : `${fmtUsd(f.properties.median_rent)}/mo`}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}
    </div>
  );
}

// Hood-click drill-through querystring: carries beds + price (mirrors
// Budget.tsx's hoodBarEvents) using the Listings page's own param keys
// (`min`/`max`, not the map's `min_price`/`max_price`) — exported as a pure
// function so the param mapping is unit-testable without a live map.
export function hoodDrillthroughParams(hoodId: number, filter: GeoFilter): string {
  const qs = new URLSearchParams({ hood: String(hoodId) });
  if (filter.beds_min !== undefined) qs.set('bmin', String(filter.beds_min));
  if (filter.beds_max !== undefined) qs.set('bmax', String(filter.beds_max));
  if (filter.min_price !== undefined) qs.set('min', String(filter.min_price));
  if (filter.max_price !== undefined) qs.set('max', String(filter.max_price));
  return qs.toString();
}

// Neutral 'Listing #<id>' link to our own detail page — no CL title/url (see
// GeoListing / Listings.tsx rowLabel: bulk feeds must not republish CL titles).
function popupHTML(p: Record<string, unknown>): string {
  const price = p.price == null ? '—' : fmtUsd(Number(p.price));
  const beds = bedsLabel(p.beds == null ? null : Number(p.beds));
  const id = escapeHtml(String(p.cl_post_id ?? ''));
  return `<div class="map-popup">
    <div class="mp-top"><span class="mp-price mono">${price}</span><span class="mp-beds">${beds}</span></div>
    <a class="mp-title" href="/listing/${id}">Listing #${id}</a>
  </div>`;
}
