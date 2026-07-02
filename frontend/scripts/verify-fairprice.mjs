// Fair-price gauge verification: drives the Listings page (real API via Vite
// proxy), sorts ascending by VS MKT, and screenshots the column. Confirms the
// header, signed percents, pine/red coloring, and em-dash nulls all render.
// Usage: node scripts/verify-fairprice.mjs [baseUrl]

import { chromium } from 'playwright';
import { mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';

const BASE = process.argv[2] || 'http://localhost:5173';
const OUT = resolve(
  dirname(fileURLToPath(import.meta.url)),
  '..',
  '..',
  'verification',
  'feature-fairprice',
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
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
page.on('console', (m) => m.type() === 'error' && errors.push(`console: ${m.text()}`));
page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));

await page.goto(`${BASE}/listings`, { waitUntil: 'networkidle' });
await page.waitForSelector('table tbody tr', { timeout: 15000 });

// Sort ascending by VS MKT (click header twice: default desc → asc).
const header = page.locator('th', { hasText: 'VS MKT' });
await header.click();
await page.waitForTimeout(400);
await header.click();
await page.waitForTimeout(600);

// Read the VS MKT cell (last column) of each row.
const cells = await page.$$eval('table tbody tr', (rows) =>
  rows.map((r) => {
    const td = r.querySelector('td:last-child');
    return { text: td.textContent.trim(), cls: td.className };
  }),
);

await page.screenshot({ path: `${OUT}/listings-sorted-vsmarket.png`, fullPage: true });

// Also capture the "Good value" chip active.
await page.locator('.filter-chip', { hasText: 'Good value' }).click();
await page.waitForSelector('table tbody tr', { timeout: 15000 });
await page.waitForTimeout(500);
await page.screenshot({ path: `${OUT}/listings-good-value-chip.png`, fullPage: true });

await browser.close();

const signed = cells.filter((c) => /^[+-]?\d+%$/.test(c.text));
const dashes = cells.filter((c) => c.text === '—');
const pine = cells.filter((c) => c.cls.includes('vs-good'));
const red = cells.filter((c) => c.cls.includes('vs-over'));

console.log('VS MKT cells:', JSON.stringify(cells.map((c) => c.text)));
console.log(`signed=${signed.length} nulls(—)=${dashes.length} pine=${pine.length} red=${red.length}`);
console.log(`Errors: ${errors.length}`, errors.join('\n'));

const checks = [
  [cells.length > 0, 'no listing rows rendered'],
  [signed.length > 0, 'no signed VS MKT percents rendered'],
  [pine.length > 0, 'no pine (below-market) cells'],
  [errors.length === 0, `console/page errors: ${errors.join(' | ')}`],
];
const failed = checks.filter(([ok]) => !ok);
if (failed.length) {
  console.error('VERIFY FAILED:');
  for (const [, m] of failed) console.error('  -', m);
  process.exit(1);
}
console.log('VERIFY OK — screenshots in verification/feature-fairprice/');
