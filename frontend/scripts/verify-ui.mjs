// UI verification harness. Assumes a Vite dev server is already running in mock
// mode (VITE_MOCK=1). Screenshots Dashboard + Listings into verification/,
// asserts ECharts canvases rendered at non-zero size, and fails on any
// console/page error. Usage: node scripts/verify-ui.mjs [baseUrl]

import { chromium } from 'playwright';
import { mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';

const BASE = process.argv[2] || 'http://localhost:5173';
const OUT = resolve(dirname(fileURLToPath(import.meta.url)), '..', 'verification');
mkdirSync(OUT, { recursive: true });

const errors = [];

async function launch() {
  try {
    return await chromium.launch();
  } catch {
    // fallback to system Chrome if bundled Chromium is unavailable.
    return await chromium.launch({ channel: 'chrome' });
  }
}

async function canvasSizes(page) {
  return page.$$eval('canvas', (cs) =>
    cs.map((c) => ({ w: c.width, h: c.height })),
  );
}

async function run() {
  const browser = await launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });

  page.on('console', (m) => {
    if (m.type() === 'error') errors.push(`console: ${m.text()}`);
  });
  page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));

  // Dashboard
  await page.goto(`${BASE}/`, { waitUntil: 'networkidle' });
  await page.waitForSelector('canvas', { timeout: 15000 });
  await page.waitForTimeout(1200); // let ECharts finish drawing
  const dashCanvas = await canvasSizes(page);
  await page.screenshot({ path: `${OUT}/dashboard.png`, fullPage: true });

  const tableRows = await page.$$eval('table tbody tr', (r) => r.length);
  const canvasCount = dashCanvas.filter((c) => c.w > 0 && c.h > 0).length;

  // Listings
  await page.goto(`${BASE}/listings`, { waitUntil: 'networkidle' });
  await page.waitForSelector('table tbody tr', { timeout: 15000 });
  await page.waitForTimeout(400);
  const listRows = await page.$$eval('table tbody tr', (r) => r.length);
  await page.screenshot({ path: `${OUT}/listings.png`, fullPage: true });

  await browser.close();

  const assertions = [
    [canvasCount >= 5, `expected >=5 rendered chart canvases, got ${canvasCount}`],
    [tableRows > 0, `dashboard comparison table empty (${tableRows} rows)`],
    [listRows > 0, `listings table empty (${listRows} rows)`],
    [errors.length === 0, `console/page errors:\n  ${errors.join('\n  ')}`],
  ];

  console.log(`Dashboard: ${canvasCount} charts, ${tableRows} comparison rows`);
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
