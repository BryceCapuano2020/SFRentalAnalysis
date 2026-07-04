# UI / UX verification playbook

You can drive the **running** frontend in a real browser and see what actually renders.
A green `npm run build`/`vitest` only proves it compiles — not that pages paint, ECharts
draws, MapLibre tiles load, or that interaction is smooth. Verify the live UI whenever a UI
change matters, and **always look at the screenshots yourself** (`Read` the PNGs) — don't
trust assertions alone.

Playwright + a bundled Chromium are installed permanently in `frontend/node_modules`.
Run all harnesses **from `frontend/`** so `playwright` resolves.

---

## The app under test

React 18 + Vite SPA · TanStack Query · react-router · **ECharts** (`echarts-for-react`) ·
**MapLibre GL**. Backend is FastAPI (read-only analytics) over Postgres/PostGIS.

Routes (all under `Layout`, which renders nav/header/footer eagerly; only routed content
suspends): `/` Dashboard · `/budget` · `/listings` · `/listing/:id` · `/gone` · `/map` ·
`/methodology` · `*` branded 404.

---

## How to run it (pick the lightest mode that exercises what you're testing)

### Mock mode — preferred for component / UX / animation work
Fully isolated, deterministic, **no DB, no backend, no Docker**. The mock client
(`src/api/mock/`) serves every page — including map, negotiation panels and methodology —
with stable seeded data (~380 listings, 26 neighborhood rows, 9 dashboard charts).

```bash
cd frontend
VITE_MOCK=1 npx vite --port <PORT> --strictPort
```

- **Every parallel agent MUST use a unique `<PORT>`.** `5173` is usually taken by a live
  dev server; pick `5175`+. `--strictPort` fails fast instead of silently drifting.
- Kill your server when done: `lsof -tiTCP:<PORT> -sTCP:LISTEN | xargs kill`.
- Never build production with `VITE_MOCK=1` — `vite.config.ts` hard-fails it.

### Live stack — for real-API / resilience / outage work only
```bash
make up            # full stack in Docker → http://localhost:8080
# or: make api & make web   → Vite :5173 proxying /api → :8000
```
The live `api`/`web`/`db` containers may already be up. The stress harness **bounces the
`api` container** (`docker compose restart api`) — so anything hitting the live stack must
run **alone**; never in parallel with other live-stack agents. Mock-mode agents are
unaffected (they never touch the backend), so they can run alongside it.

---

## Reuse the existing harnesses before writing new ones

All in `frontend/scripts/`, run from `frontend/`. They screenshot into `verification/`
(gitignored) and tally console/page/request errors.

| Harness | What it does |
|---|---|
| `verify-ui.mjs` | Dashboard+Listings smoke; asserts ≥5 chart canvases + table rows. `VERIFY_EMPTY=1` asserts graceful empty-DB states. `make verify-ui [EMPTY=1]` |
| `stress-ui.mjs` | Adversarial: full filter matrix, rapid interaction (TanStack races), listings edge cases, URL/history deep-links, **induced API outage + recovery**, extreme viewports, soak. `make stress-ui [STRESS_NO_OUTAGE=1]` |
| `verify-map.mjs` | MapLibre draw + interaction |
| `verify-gone.mjs` | Delisted/"Gone" view |
| `verify-negotiation.mjs` / `verify-negotiation-mock.mjs` | Negotiation climate panels |
| `verify-fairprice.mjs` / `verify-pricecuts.mjs` | Detail-page fair-price + price-cut widgets |

Read a harness before extending it — copy its launch/wiring boilerplate rather than
re-inventing it.

---

## Driving Playwright (boilerplate that already works here)

```js
import { chromium } from 'playwright';
async function launch() {                     // bundled Chromium, fall back to system Chrome
  try { return await chromium.launch(); }
  catch { return await chromium.launch({ channel: 'chrome' }); }
}
const browser = await launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });

const errors = [];
page.on('console', (m) => { if (m.type() === 'error') errors.push(`console: ${m.text()}`); });
page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
page.on('requestfailed', (r) => {
  const err = r.failure()?.errorText || '';
  if (err.includes('ERR_ABORTED')) return;    // superseded fetch cancelled on nav/unmount — not a bug
  errors.push(`requestfailed: ${r.method()} ${r.url()} — ${err}`);
});

await page.goto(`${BASE}/`, { waitUntil: 'networkidle' });
await page.waitForSelector('canvas', { timeout: 15000 });
await page.waitForTimeout(1200);              // let ECharts finish its draw animation
await page.screenshot({ path: 'verification/x.png', fullPage: true });
```

Selectors/markers you can rely on: `.updated` (freshness chip), `.state` (empty/error gate),
`table tbody tr` (rows), `.maplibregl-canvas` (map), `MOCK DATA` badge, top-nav `<a>` links.

---

## What "jittery" means — the failure classes to hunt

The recent improvement wave added skeleton loaders, route-level code-splitting/Suspense,
error boundaries, filter persistence + drill-through, and reduced-motion handling. That's
exactly where jank hides. Look for:

1. **Layout shift (CLS)** — content jumping when a skeleton swaps to real data, when a
   KPI/chart resolves, or when late data reflows the page. Skeletons must reserve the
   final element's box.
2. **Suspense / route-transition flashes** — the `Loading…` fallback or a skeleton
   flickering on fast navigations; blank frames between route chunks; scroll position
   jumping on nav.
3. **ECharts churn** — charts re-initializing or fully redrawing on every filter/state
   change instead of updating; resize loops; `notMerge` misuse; animation replaying on
   unrelated re-renders. Watch for repeated canvas repaints.
4. **`ResizeObserver loop completed with undelivered notifications`** — console noise from
   chart/map resize feedback loops. Treat as a real finding.
5. **MapLibre jank** — resize/repaint stutter, marker/source churn on filter change,
   popup reposition jitter, tiles reloading unnecessarily.
6. **Filter / URL thrash** — every keystroke pushing history (back button needs 10 presses
   to escape), debounce missing, focus lost from the input mid-type, scroll jumping to top
   on filter apply.
7. **Reduced-motion violations** — shimmer/animations still running under
   `prefers-reduced-motion: reduce`.
8. **Hover/focus jitter** — InfoTip/tooltip flicker or reflow on hover; focus ring missing
   or mispositioned; sortable-header re-sort visual jump.
9. **Breakpoint reflow** — the ≤640px table→card switch and other responsive changes
   snapping/overlapping; text clipping; horizontal scroll on the body.

---

## Measuring jitter (don't stop at a screenshot)

```js
// Cumulative Layout Shift accumulated during a load or interaction.
await page.evaluate(() => { window.__cls = 0; new PerformanceObserver((l) => {
  for (const e of l.getEntries()) if (!e.hadRecentInput) window.__cls += e.value;
}).observe({ type: 'layout-shift', buffered: true }); });
// … perform the interaction …
const cls = await page.evaluate(() => window.__cls);   // >0.1 is bad, >0.25 is poor

// Reduced-motion: a whole context can emulate it — assert animations are actually off.
const rm = await browser.newContext({ reducedMotion: 'reduce' });

// History spam: does typing/filtering flood the back stack?
const before = await page.evaluate(() => history.length);
// … type in a filter …
const after = await page.evaluate(() => history.length);   // should not jump per keystroke

// Focus retention: element still focused after a filtered re-render?
const kept = await page.evaluate(() => document.activeElement?.tagName);

// Interaction jank: record video/trace for a rapid-click or sort-spam sequence and watch it.
// newContext({ recordVideo: { dir: 'verification/video' } })
```

Sweep viewports: **320, 375, 640, 768, 1024, 1440, 2560**. Assert the body never scrolls
horizontally (`document.scrollingElement.scrollWidth <= innerWidth`).

---

## Golden rules

- **Look at every screenshot yourself.** Assertions catch crashes; your eyes catch jank,
  clipping, misalignment, and "this feels off."
- **Tally every console/page/request error**, then separate expected noise (`ERR_ABORTED`,
  outage-window `/api/` failures) from real bugs.
- **Rank findings by severity** with a concrete repro (route, viewport, exact steps) and a
  screenshot path. Distinguish "broken" from "clunky."
- **Clean up**: kill your dev server; never commit `verification/`, `*.png`, or temp scripts.
