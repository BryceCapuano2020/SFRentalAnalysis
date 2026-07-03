// Gone-feed verification: drives /gone against the real API (Vite proxy).
// Confirms delisted_at desc ordering, /listing/:id links, hood filter + URL
// sync, the summary strip, and a clean 360px mobile render.
// Usage: node scripts/verify-gone.mjs [baseUrl]

import { chromium } from 'playwright';
import { mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';

const BASE = process.argv[2] || 'http://localhost:5183';
const OUT = resolve(
  dirname(fileURLToPath(import.meta.url)),
  '..',
  '..',
  'verification',
  'feat-gone',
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

await page.goto(`${BASE}/gone`, { waitUntil: 'networkidle' });
await page.waitForSelector('table tbody tr', { timeout: 15000 });

// Column 1 = DELISTED date; assert descending order.
const dates = await page.$$eval('table tbody tr td:first-child', (tds) =>
  tds.map((t) => t.textContent.trim()),
);
const sortedDesc = dates.every((d, i) => i === 0 || dates[i - 1] >= d);

// Title links must point at /listing/:id (no dead Craigslist links).
const hrefs = await page.$$eval('table tbody tr a.link-title', (as) =>
  as.map((a) => a.getAttribute('href')),
);
const allDetail = hrefs.length > 0 && hrefs.every((h) => /^\/listing\/\d+$/.test(h));

const total = await page.locator('.pagination .total').textContent();
const hasSummary = (await page.locator('.metrics-strip .metric').count()) === 3;

await page.screenshot({ path: `${OUT}/gone-desktop.png`, fullPage: true });

// Filter by a neighborhood → URL should carry ?hood=, rows should refetch.
const hoodSel = page.locator('#g-hood');
await hoodSel.selectOption({ index: 1 });
await page.waitForTimeout(700);
const urlAfterHood = page.url();
const hoodSynced = /[?&]hood=\d+/.test(urlAfterHood);
await page.waitForSelector('table tbody tr', { timeout: 15000 });
await page.screenshot({ path: `${OUT}/gone-hood-filter.png`, fullPage: true });

// Deep-link restore: reload with the filtered URL keeps the selection.
await page.goto(urlAfterHood, { waitUntil: 'networkidle' });
const hoodRestored = (await hoodSel.inputValue()) !== '';

// 360px mobile.
await page.setViewportSize({ width: 360, height: 780 });
await page.goto(`${BASE}/gone`, { waitUntil: 'networkidle' });
await page.waitForSelector('table tbody tr', { timeout: 15000 });
await page.screenshot({ path: `${OUT}/gone-mobile-360.png`, fullPage: true });

await browser.close();

console.log('rows:', dates.length, '| desc:', sortedDesc);
console.log('detail links:', hrefs.length, 'all /listing/:id:', allDetail);
console.log('total label:', JSON.stringify(total), '| summary strip:', hasSummary);
console.log('hood URL synced:', hoodSynced, '| restored on reload:', hoodRestored);
console.log(`Errors: ${errors.length}`, errors.join('\n'));

const checks = [
  [dates.length > 0, 'no delisted rows rendered'],
  [sortedDesc, 'rows not sorted delisted_at desc'],
  [allDetail, 'title links do not all point at /listing/:id'],
  [hasSummary, 'summary strip did not render 3 metrics'],
  [hoodSynced, 'hood filter did not sync to the URL'],
  [hoodRestored, 'hood selection not restored from the URL'],
  [errors.length === 0, `console/page errors: ${errors.join(' | ')}`],
];
const failed = checks.filter(([ok]) => !ok);
if (failed.length) {
  console.error('VERIFY FAILED:');
  for (const [, m] of failed) console.error('  -', m);
  process.exit(1);
}
console.log('VERIFY OK — screenshots in verification/feat-gone/');
