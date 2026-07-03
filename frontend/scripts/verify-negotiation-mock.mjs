// Mock full-data state — VITE_MOCK=1 carries real cuts, so the cut watch panels
// (first-cut stat, depth histogram, leaderboard) render. Usage:
// node scripts/verify-negotiation-mock.mjs [baseUrl]

import { chromium } from 'playwright';
import { mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';

const BASE = process.argv[2] || 'http://localhost:5185';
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
const page = await browser.newPage({ viewport: { width: 1440, height: 1400 } });
page.on('console', (m) => m.type() === 'error' && errors.push(`console: ${m.text()}`));
page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));

await page.goto(`${BASE}/`, { waitUntil: 'networkidle' });
const section = page.locator('section.neg', { hasText: 'Negotiation Climate' });
await section.scrollIntoViewIfNeeded();
await page.waitForSelector('.cut-table tbody tr', { timeout: 15000 });
await page.waitForTimeout(600);
await section.screenshot({ path: `${OUT}/mock-section.png` });

const rows = await page.locator('.cut-table tbody tr').count();
const firstLink = await page
  .locator('.cut-table tbody tr:first-child a.link-title')
  .getAttribute('href');
console.log(`mock: leaderboard rows=${rows} firstLink=${firstLink}`);

await browser.close();
if (errors.length) {
  console.error('ERRORS:\n' + errors.join('\n'));
  process.exit(1);
}
console.log('verify-negotiation-mock: no console/page errors');
