// UI verification harness. Drives a running Vite/nginx server (mock OR real API)
// and screenshots Dashboard + Listings into verification/. Two modes:
//   default        seeded/populated — asserts charts + tables rendered with rows.
//   VERIFY_EMPTY=1 empty DB — asserts the app renders graceful "no data" states
//                  (no crashes, no console errors) before any scrape/seed.
// Usage: [VERIFY_EMPTY=1] node scripts/verify-ui.mjs [baseUrl]

import { chromium } from 'playwright';
import { mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';

const BASE = process.argv[2] || 'http://localhost:5173';
const EMPTY = process.env.VERIFY_EMPTY === '1';
const SUFFIX = EMPTY ? '-empty' : '';
const OUT = resolve(dirname(fileURLToPath(import.meta.url)), '..', 'verification');
mkdirSync(OUT, { recursive: true });

const errors = [];

async function launch() {
  try {
    return await chromium.launch();
  } catch {
    return await chromium.launch({ channel: 'chrome' });
  }
}

async function canvasSizes(page) {
  return page.$$eval('canvas', (cs) => cs.map((c) => ({ w: c.width, h: c.height })));
}

async function run() {
  const browser = await launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });

  page.on('console', (m) => {
    if (m.type() === 'error') errors.push(`console: ${m.text()}`);
  });
  page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));

  // --- Dashboard ---
  await page.goto(`${BASE}/`, { waitUntil: 'networkidle' });
  await page.waitForSelector('canvas', { timeout: 15000 });
  await page.waitForTimeout(1200); // let ECharts finish drawing
  const dashCanvas = await canvasSizes(page);
  const canvasCount = dashCanvas.filter((c) => c.w > 0 && c.h > 0).length;
  const tableRows = await page.$$eval('table tbody tr', (r) => r.length);
  const freshness = (await page.$eval('.updated', (el) => el.textContent)) || '';
  await page.screenshot({ path: `${OUT}/dashboard${SUFFIX}.png`, fullPage: true });

  // --- Listings ---
  await page.goto(`${BASE}/listings`, { waitUntil: 'networkidle' });
  if (EMPTY) {
    await page.waitForSelector('.state', { timeout: 15000 }); // "No data…" gate
  } else {
    await page.waitForSelector('table tbody tr', { timeout: 15000 });
  }
  await page.waitForTimeout(400);
  const listRows = await page.$$eval('table tbody tr', (r) => r.length);
  const emptyState = await page.$('.state');
  await page.screenshot({ path: `${OUT}/listings${SUFFIX}.png`, fullPage: true });

  await browser.close();

  const assertions = EMPTY
    ? [
        [freshness.includes('No scrape runs yet'),
          `expected "No scrape runs yet" freshness, got "${freshness.trim()}"`],
        [!!emptyState, 'expected a graceful empty-state on listings'],
        [errors.length === 0, `console/page errors:\n  ${errors.join('\n  ')}`],
      ]
    : [
        [canvasCount >= 5, `expected >=5 rendered chart canvases, got ${canvasCount}`],
        [tableRows > 0, `dashboard comparison table empty (${tableRows} rows)`],
        [listRows > 0, `listings table empty (${listRows} rows)`],
        [errors.length === 0, `console/page errors:\n  ${errors.join('\n  ')}`],
      ];

  console.log(`Mode: ${EMPTY ? 'EMPTY' : 'SEEDED'}  (${BASE})`);
  console.log(`Dashboard: ${canvasCount} charts, ${tableRows} comparison rows`);
  console.log(`Freshness: "${freshness.trim()}"`);
  console.log(`Listings: ${listRows} rows`);
  console.log(`Errors: ${errors.length}`);

  const failed = assertions.filter(([ok]) => !ok);
  if (failed.length) {
    console.error('\nVERIFY FAILED:');
    for (const [, msg] of failed) console.error(`  - ${msg}`);
    process.exit(1);
  }
  console.log('\nVERIFY OK — screenshots in verification/');
}

run().catch((e) => {
  console.error(e);
  process.exit(1);
});
