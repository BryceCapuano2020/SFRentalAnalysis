// UI stress harness. Drives a running Vite/nginx server against the real API and
// exercises the dashboard + listings under adversarial input: the full filter
// matrix, rapid interaction (TanStack race conditions), listings edge cases,
// URL deep-links/history, an induced API outage + recovery, extreme viewports,
// and a soak loop. Tallies every console error, page error and failed request
// (attributed to a phase) and screenshots key states into verification/.
//
// Usage: node scripts/stress-ui.mjs [baseUrl]
//   baseUrl        default http://localhost:5173
//   STRESS_NO_OUTAGE=1   skip the docker stop/start outage scenario
//   COMPOSE_API=<name>   docker compose service to bounce (default: api)

import { chromium } from 'playwright';
import { execSync } from 'node:child_process';
import { mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';

const BASE = process.argv[2] || 'http://localhost:5173';
const OUT = resolve(dirname(fileURLToPath(import.meta.url)), '..', 'verification');
mkdirSync(OUT, { recursive: true });
const API = process.env.COMPOSE_API || 'api';
const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');

const WINDOWS = ['30d', '90d', '180d', '365d'];
const BEDS = [undefined, 0, 1, 2, 3, 4];

// error tallies -----------------------------------------------------------
let phase = 'init';
let outage = false; // when true, network failures are expected, not bugs
const bugs = []; // {phase, kind, detail}
const outageNoise = [];

function record(kind, detail) {
  (outage ? outageNoise : bugs).push({ phase, kind, detail });
}

function wire(page) {
  page.on('console', (m) => {
    if (m.type() === 'error') record('console', m.text());
  });
  page.on('pageerror', (e) => record('pageerror', e.message));
  page.on('requestfailed', (r) => {
    const err = r.failure()?.errorText || '';
    // ERR_ABORTED = a superseded request cancelled by navigation or TanStack's
    // AbortSignal on unmount — correct behaviour, not breakage.
    if (err.includes('ERR_ABORTED')) return;
    // during an induced outage, failed API calls are the expected path.
    if (outage && r.url().includes('/api/')) return;
    record('requestfailed', `${r.method()} ${r.url()} — ${err}`);
  });
  page.on('response', (r) => {
    if (r.status() >= 500) record('http5xx', `${r.status()} ${r.url()}`);
  });
}

const shot = (page, name) =>
  page.screenshot({ path: `${OUT}/stress-${name}.png`, fullPage: true });

async function launch() {
  try {
    return await chromium.launch();
  } catch {
    return await chromium.launch({ channel: 'chrome' });
  }
}

// wait for charts or a graceful state box, never hang forever.
async function settleDashboard(page) {
  await page
    .waitForSelector('canvas, .state', { timeout: 10000 })
    .catch(() => {});
  await page.waitForTimeout(150);
}

// scenarios ---------------------------------------------------------------

async function filterMatrix(page, hoods) {
  phase = 'filter-matrix';
  let n = 0;
  // Dashboard filters live in the URL, so deep-link each combo directly.
  // Full sweep of every hood × beds × window is ~1000 loads; sample thoroughly:
  // every hood (fixed beds/window), every beds×window (all hoods), + spot combos.
  const combos = [];
  for (const h of hoods) combos.push({ hood: h.id });
  for (const b of BEDS)
    for (const w of WINDOWS) combos.push({ beds: b, window: w });
  // spot-check full combos across a few hoods
  for (const h of hoods.slice(0, 4))
    for (const b of [0, 2]) combos.push({ hood: h.id, beds: b, window: '365d' });

  for (const c of combos) {
    const qs = new URLSearchParams();
    if (c.hood != null) qs.set('hood', String(c.hood));
    if (c.beds != null) qs.set('beds', String(c.beds));
    if (c.window) qs.set('window', c.window);
    await page.goto(`${BASE}/?${qs}`, { waitUntil: 'domcontentloaded' });
    await settleDashboard(page);
    const ok = await page.$('canvas, .state');
    if (!ok) record('assert', `no chart/state for ${qs.toString()}`);
    n++;
    if (n === 1) await shot(page, 'matrix-first');
  }
  // capture an empty-ish combo (studio in a small hood, tight window)
  await page.goto(`${BASE}/?hood=${hoods[0].id}&beds=4&window=30d`, {
    waitUntil: 'domcontentloaded',
  });
  await settleDashboard(page);
  await shot(page, 'matrix-sparse');
  return n;
}

async function rapidInteraction(page, hoods) {
  phase = 'rapid-dashboard';
  await page.goto(`${BASE}/`, { waitUntil: 'domcontentloaded' });
  await settleDashboard(page);
  // hammer window buttons + hood select faster than queries can settle
  for (let i = 0; i < 14; i++) {
    const w = WINDOWS[i % WINDOWS.length];
    await page.click(`.segmented button:has-text("${w}")`).catch(() => {});
    await page
      .selectOption('#f-hood', String(hoods[i % hoods.length].id))
      .catch(() => {});
    await page.waitForTimeout(30);
  }
  await page.waitForTimeout(1500); // let the dust settle
  await settleDashboard(page);
  await shot(page, 'rapid-dashboard');

  phase = 'rapid-listings';
  await page.goto(`${BASE}/listings`, { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('th.sortable', { timeout: 10000 });
  for (let i = 0; i < 16; i++) {
    const cols = await page.$$('th.sortable'); // re-query: table re-renders per fetch
    if (cols.length) await cols[i % cols.length].click().catch(() => {});
    await page.click('.pagination button:has-text("Next")').catch(() => {});
    await page.waitForTimeout(25);
  }
  await page.waitForTimeout(1200);
  await shot(page, 'rapid-listings');
}

async function listingsEdge(page, hoods) {
  phase = 'listings-edge';
  await page.goto(`${BASE}/listings`, { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('table tbody tr, .state', { timeout: 10000 });

  // sort every sortable column both directions
  const headers = await page.$$('th.sortable');
  for (const h of headers) {
    await h.click();
    await page.waitForTimeout(120);
    await h.click(); // toggle direction
    await page.waitForTimeout(120);
  }

  // jump to the last page, then confirm Next is disabled (boundary). The table
  // unmounts while a page loads, so settle the network between clicks and wait
  // for the pagination to re-appear rather than racing the reload.
  await page.waitForLoadState('networkidle');
  const nextBtn = page.locator('.pagination button', { hasText: 'Next' });
  for (let i = 0; i < 400; i++) {
    await page.waitForSelector('.pagination', { timeout: 8000 }).catch(() => {});
    if ((await nextBtn.count()) === 0 || (await nextBtn.isDisabled())) break;
    await nextBtn.click();
    await page.waitForLoadState('networkidle');
  }
  await page.waitForTimeout(200);
  const nextDisabled = await page
    .$eval('.pagination button:has-text("Next")', (b) => b.disabled)
    .catch(() => true);
  if (!nextDisabled) record('assert', 'Next not disabled on last page');
  await shot(page, 'listings-lastpage');

  // price filters: min>max (zero rows), zero, huge
  const setPrice = async (min, max) => {
    await page.fill('#l-min', min);
    await page.fill('#l-max', max);
    await page.waitForTimeout(400);
  };
  await setPrice('9000', '1000'); // min > max → empty
  const emptyBox = await page.$('.state');
  const rowsWhenInverted = await page.$$eval('table tbody tr', (r) => r.length);
  if (!emptyBox && rowsWhenInverted > 0)
    record('assert', 'min>max returned rows without empty state');
  await shot(page, 'listings-min-gt-max');

  await setPrice('0', '0'); // zero band
  await setPrice('1', '99999999999'); // huge max
  await page.waitForTimeout(300);
  await setPrice('', ''); // clear
}

async function urlState(page, hoods) {
  phase = 'url-state';
  const deep = `${BASE}/?hood=${hoods[2].id}&beds=1&window=180d`;
  await page.goto(deep, { waitUntil: 'domcontentloaded' });
  await settleDashboard(page);
  // assert the deep-linked filter is reflected in the controls
  const hoodVal = await page.$eval('#f-hood', (s) => s.value);
  if (hoodVal !== String(hoods[2].id))
    record('assert', `deep-link hood not applied (got ${hoodVal})`);
  await shot(page, 'url-deeplink');

  await page.reload({ waitUntil: 'domcontentloaded' }); // hard refresh mid-state
  await settleDashboard(page);
  // the select only reflects the URL once its <option>s have loaded.
  await page
    .waitForFunction(
      (v) => document.querySelector('#f-hood')?.value === v,
      String(hoods[2].id),
      { timeout: 8000 },
    )
    .catch(() => {});
  const afterReload = await page.$eval('#f-hood', (s) => s.value);
  if (afterReload !== String(hoods[2].id))
    record('assert', 'filter lost across hard refresh');

  // build history then walk it
  await page.goto(`${BASE}/?window=30d`, { waitUntil: 'domcontentloaded' });
  await settleDashboard(page);
  await page.goto(`${BASE}/?window=365d`, { waitUntil: 'domcontentloaded' });
  await settleDashboard(page);
  await page.goBack({ waitUntil: 'domcontentloaded' });
  await settleDashboard(page);
  await page.goForward({ waitUntil: 'domcontentloaded' });
  await settleDashboard(page);
}

async function outageScenario(page) {
  phase = 'outage';
  await page.goto(`${BASE}/`, { waitUntil: 'domcontentloaded' });
  await settleDashboard(page);
  await shot(page, 'outage-healthy');

  outage = true;
  execSync(`docker compose stop ${API}`, { cwd: ROOT, stdio: 'ignore' });
  // navigate + trigger refetches while the API is down
  await page.goto(`${BASE}/?window=30d`, { waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(2500);
  await page.goto(`${BASE}/listings`, { waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(2500);
  const white = await page.evaluate(
    () => !document.querySelector('.app') || document.body.innerText.trim() === '',
  );
  if (white) record('assert', 'white screen / no chrome during outage');
  const errBox = await page.$('.state.err');
  await shot(page, 'outage-down');

  execSync(`docker compose start ${API}`, { cwd: ROOT, stdio: 'ignore' });
  // wait for API health before declaring recovery
  for (let i = 0; i < 30; i++) {
    try {
      const r = await page.request.get(`${BASE}/api/meta/last-run`);
      if (r.ok()) break;
    } catch {}
    await page.waitForTimeout(1000);
  }
  outage = false;
  phase = 'recovery';
  await page.goto(`${BASE}/`, { waitUntil: 'domcontentloaded' });
  await settleDashboard(page);
  await page.waitForTimeout(1500);
  const canvases = await page.$$eval('canvas', (cs) =>
    cs.filter((c) => c.width > 0 && c.height > 0).length,
  );
  if (canvases < 3) record('assert', `only ${canvases} charts after recovery`);
  await shot(page, 'outage-recovered');
  return { errBoxShown: !!errBox, canvases };
}

async function viewports(page) {
  for (const [name, w, h] of [
    ['narrow', 800, 1200],
    ['wide', 2560, 1400],
  ]) {
    phase = `viewport-${name}`;
    await page.setViewportSize({ width: w, height: h });
    await page.goto(`${BASE}/`, { waitUntil: 'domcontentloaded' });
    await settleDashboard(page);
    await page.waitForTimeout(600);
    // horizontal overflow check
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    if (overflow > 4) record('assert', `h-overflow ${overflow}px at ${name}`);
    await shot(page, `viewport-${name}`);
    await page.goto(`${BASE}/listings`, { waitUntil: 'domcontentloaded' });
    await page.waitForSelector('table, .state', { timeout: 10000 });
    await page.waitForTimeout(400);
    await shot(page, `viewport-${name}-listings`);
  }
  await page.setViewportSize({ width: 1440, height: 1000 });
}

async function soak(page, hoods) {
  phase = 'soak';
  let peakInstances = 0;
  for (let i = 0; i < 50; i++) {
    const h = hoods[i % hoods.length].id;
    const b = BEDS[i % BEDS.length];
    const w = WINDOWS[i % WINDOWS.length];
    const qs = new URLSearchParams({ hood: String(h), window: w });
    if (b != null) qs.set('beds', String(b));
    const path = i % 3 === 0 ? '/listings' : `/?${qs}`;
    await page.goto(`${BASE}${path}`, { waitUntil: 'domcontentloaded' });
    await page.waitForTimeout(120);
    if (i % 10 === 0) {
      const inst = await page.evaluate(() => {
        const ec = window.echarts;
        // count live canvases as a proxy for chart-instance growth
        return document.querySelectorAll('canvas').length;
      });
      peakInstances = Math.max(peakInstances, inst);
    }
  }
  // final heap via CDP if available
  let heapMB = null;
  try {
    const client = await page.context().newCDPSession(page);
    const { usage } = await client
      .send('Runtime.getHeapUsage')
      .catch(() => ({ usage: null }));
    if (usage) heapMB = Math.round(usage / 1e6);
  } catch {}
  await shot(page, 'soak-final');
  return { peakInstances, heapMB };
}

// runner ------------------------------------------------------------------

async function run() {
  const browser = await launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  wire(page);

  // neighborhoods for the sweeps
  const res = await page.request.get(`${BASE}/api/meta/neighborhoods`);
  const hoods = await res.json();
  console.log(`Neighborhoods: ${hoods.length}`);

  const matrixN = await filterMatrix(page, hoods);
  console.log(`Filter matrix: ${matrixN} combos`);
  await rapidInteraction(page, hoods);
  console.log('Rapid interaction: done');
  await listingsEdge(page, hoods);
  console.log('Listings edge cases: done');
  await urlState(page, hoods);
  console.log('URL state: done');
  await viewports(page);
  console.log('Viewports: done');
  const soakStats = await soak(page, hoods);
  console.log(`Soak: peak canvases ${soakStats.peakInstances}, heap ${soakStats.heapMB ?? '?'}MB`);

  let outageStats = { skipped: true };
  if (process.env.STRESS_NO_OUTAGE !== '1') {
    outageStats = await outageScenario(page);
    console.log(
      `Outage: errBox=${outageStats.errBoxShown}, recovered charts=${outageStats.canvases}`,
    );
  }

  await browser.close();

  console.log('\n=== SUMMARY ===');
  console.log(`Real bugs: ${bugs.length}`);
  for (const b of bugs) console.log(`  [${b.phase}] ${b.kind}: ${b.detail}`);
  console.log(`Outage-expected noise: ${outageNoise.length}`);
  if (bugs.length) {
    console.error('\nSTRESS FAILED');
    process.exit(1);
  }
  console.log('\nSTRESS OK — screenshots in verification/');
}

run().catch((e) => {
  console.error(e);
  process.exit(1);
});
