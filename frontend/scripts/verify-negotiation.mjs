// Negotiation Climate verification. Drives the Dashboard (live API via Vite
// proxy) to capture the honest sparse state, filter propagation, and 360px
// layout. Usage: node scripts/verify-negotiation.mjs [baseUrl]

import { chromium } from 'playwright';
import { mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';

const BASE = process.argv[2] || 'http://localhost:5184';
const OUT = resolve(
  dirname(fileURLToPath(import.meta.url)),
  '..',
  '..',
  'verification',
  'feat-negotiation',
);
mkdirSync(OUT, { recursive: true });

const errors = [];
async function launch() {
  try {
    return await chromium.launch();
  } catch {
    return await chromium.launch({ channel: 'chrome' });
  }
}
const browser = await launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 1200 } });
page.on('console', (m) => m.type() === 'error' && errors.push(`console: ${m.text()}`));
page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));

const section = () =>
  page.locator('section.neg', { hasText: 'Negotiation Climate' });

// --- live sparse state ------------------------------------------------------
await page.goto(`${BASE}/`, { waitUntil: 'networkidle' });
await section().scrollIntoViewIfNeeded();
await page.waitForTimeout(600);
await section().screenshot({ path: `${OUT}/live-section.png` });

const leverage = await page.locator('.lev-bar .lev-seg').count();
const cutEmpty = await page.locator('.cut-empty').count();
const barsRendered = await page
  .locator('section.neg canvas, section.neg .neg-fill')
  .count();
console.log(
  `live: leverage segments=${leverage} cutEmpty=${cutEmpty} bars=${barsRendered}`,
);

// --- filter propagation (beds=1) -------------------------------------------
await page.goto(`${BASE}/?beds=1`, { waitUntil: 'networkidle' });
await section().scrollIntoViewIfNeeded();
await page.waitForTimeout(600);
await section().screenshot({ path: `${OUT}/live-beds1.png` });

// --- 360px mobile -----------------------------------------------------------
await page.setViewportSize({ width: 360, height: 1400 });
await page.goto(`${BASE}/`, { waitUntil: 'networkidle' });
await section().scrollIntoViewIfNeeded();
await page.waitForTimeout(600);
await section().screenshot({ path: `${OUT}/live-360.png` });

await browser.close();
if (errors.length) {
  console.error('ERRORS:\n' + errors.join('\n'));
  process.exit(1);
}
console.log('verify-negotiation: no console/page errors');
