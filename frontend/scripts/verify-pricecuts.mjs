// Price-cut feed verification: drives the Listings page (real API via the Vite
// proxy) to capture the new "Δ PRICE" column + "Price drops" chip, and the
// Dashboard to capture the "Price cuts & reposts" panel. On a fresh prod DB the
// column is all em-dashes and the panel shows its intentional empty state —
// both are valid and asserted here.
// Usage: node scripts/verify-pricecuts.mjs [baseUrl]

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
  'feature-pricecuts',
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

// --- Listings: Δ PRICE column + Price drops chip --------------------------
await page.goto(`${BASE}/listings`, { waitUntil: 'networkidle' });
await page.waitForSelector('table tbody tr', { timeout: 15000 });

const cutHeader = await page.locator('th', { hasText: 'Δ PRICE' }).count();

// Δ PRICE is the last column; read each row's cell text + class.
const cells = await page.$$eval('table tbody tr', (rows) =>
  rows.map((r) => {
    const td = r.querySelector('td:last-child');
    return { text: td.textContent.trim(), cls: td.className };
  }),
);
await page.screenshot({ path: `${OUT}/listings-price-column.png`, fullPage: true });

// Activate the "Price drops" chip (may empty the table on a fresh DB — fine).
await page.locator('.filter-chip', { hasText: 'Price drops' }).click();
await page.waitForTimeout(600);
await page.screenshot({ path: `${OUT}/listings-price-drops-chip.png`, fullPage: true });

// --- Dashboard: Price cuts & reposts panel --------------------------------
await page.goto(`${BASE}/`, { waitUntil: 'networkidle' });
await page.waitForSelector('.card', { timeout: 15000 });
const panel = page.locator('.card', { hasText: 'Price cuts & reposts' });
await panel.waitFor({ timeout: 15000 });
await panel.scrollIntoViewIfNeeded();
await page.waitForTimeout(600);
await page.screenshot({ path: `${OUT}/dashboard-price-cuts-panel.png`, fullPage: true });
const panelCount = await panel.count();

await browser.close();

const cuts = cells.filter((c) => c.cls.includes('price-cut'));
const dashes = cells.filter((c) => c.text === '—');
console.log('Δ PRICE header present:', cutHeader > 0);
console.log('Δ PRICE cells:', JSON.stringify(cells.map((c) => c.text).slice(0, 12)));
console.log(`cells=${cells.length} pine-cuts=${cuts.length} nulls(—)=${dashes.length}`);
console.log('Dashboard panel present:', panelCount > 0);
console.log(`Errors: ${errors.length}`, errors.join('\n'));

const checks = [
  [cutHeader > 0, 'Δ PRICE header not rendered'],
  [cells.length > 0, 'no listing rows rendered'],
  [panelCount > 0, 'Price cuts & reposts panel not rendered'],
  [errors.length === 0, `console/page errors: ${errors.join(' | ')}`],
];
const failed = checks.filter(([ok]) => !ok);
if (failed.length) {
  console.error('VERIFY FAILED:');
  for (const [, m] of failed) console.error('  -', m);
  process.exit(1);
}
console.log('VERIFY OK — screenshots in verification/feature-pricecuts/');
