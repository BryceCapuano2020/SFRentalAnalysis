// Map-view verification against the REAL API. Loads /map, waits for CARTO tiles
// + listing dots, opens a listing popup, confirms the choropleth is on, and
// screenshots into verification/feature-map/. Read the PNGs to confirm tiles
// rendered (not blank), dots are visible, and the popup is themed.
// Usage: node scripts/verify-map.mjs [baseUrl]

import { chromium } from 'playwright';
import { mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';

const BASE = process.argv[2] || 'http://localhost:5173';
const OUT = resolve(
  dirname(fileURLToPath(import.meta.url)),
  '..',
  'verification',
  'feature-map',
);
mkdirSync(OUT, { recursive: true });

const errors = [];
let tileOk = 0;
let tileFail = 0;

async function launch() {
  try {
    return await chromium.launch();
  } catch {
    return await chromium.launch({ channel: 'chrome' });
  }
}

async function run() {
  const browser = await launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  page.on('console', (m) => m.type() === 'error' && errors.push(`console: ${m.text()}`));
  page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
  page.on('response', (r) => {
    if (r.url().includes('basemaps.cartocdn.com')) {
      r.status() === 200 ? tileOk++ : tileFail++;
    }
  });

  await page.goto(`${BASE}/map`, { waitUntil: 'networkidle' });
  await page.waitForSelector('.maplibregl-canvas', { timeout: 15000 });
  await page.waitForFunction(() => !!window.__map && window.__map.loaded(), { timeout: 15000 });
  await page.waitForTimeout(2500); // let raster tiles + dots paint

  const count = (await page.$eval('.map-count', (el) => el.textContent)) || '';
  const hasLegend = !!(await page.$('.map-legend'));

  // Open a popup on a real listing dot via the map's own projection.
  const box = await page.$eval('.map-canvas', (el) => {
    const r = el.getBoundingClientRect();
    return { x: r.x, y: r.y };
  });
  const pt = await page.evaluate(() => {
    const m = window.__map;
    const feats = m.queryRenderedFeatures({ layers: ['listing-dots'] });
    if (!feats.length) return null;
    const c = feats[Math.floor(feats.length / 2)].geometry.coordinates;
    const p = m.project(c);
    return { x: p.x, y: p.y };
  });
  let popupOpen = false;
  if (pt) {
    await page.mouse.click(box.x + pt.x, box.y + pt.y);
    popupOpen = !!(await page.waitForSelector('.maplibregl-popup', { timeout: 4000 }).catch(() => null));
  }
  await page.waitForTimeout(500);

  await page.screenshot({ path: `${OUT}/map.png`, fullPage: true });
  const panel = await page.$('.map-panel');
  if (panel) await panel.screenshot({ path: `${OUT}/map-panel.png` });

  await browser.close();

  console.log(`Base: ${BASE}`);
  console.log(`CARTO tiles: ${tileOk} ok, ${tileFail} failed`);
  console.log(`Count overlay: "${count.trim()}"`);
  console.log(`Choropleth legend: ${hasLegend}`);
  console.log(`Popup opened: ${popupOpen}`);
  console.log(`Errors: ${errors.length}`);

  const assertions = [
    [tileOk > 0, `expected CARTO tiles to load, got ${tileOk} ok / ${tileFail} failed`],
    [/[1-9]/.test(count), `expected >0 listings in count overlay, got "${count.trim()}"`],
    [hasLegend, 'expected choropleth legend visible'],
    [popupOpen, 'expected a listing popup to open on dot click'],
    [errors.length === 0, `console/page errors:\n  ${errors.join('\n  ')}`],
  ];
  const failed = assertions.filter(([ok]) => !ok);
  if (failed.length) {
    console.error('\nVERIFY FAILED:');
    for (const [, msg] of failed) console.error(`  - ${msg}`);
    process.exit(1);
  }
  console.log('\nVERIFY OK — screenshots in verification/feature-map/');
}

run().catch((e) => {
  console.error(e);
  process.exit(1);
});
