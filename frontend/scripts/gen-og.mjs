// Generates the branded social-share image at public/og.png (1200x630).
// Renders an inline HTML/CSS card matching the app's design system (deep-green
// primary, Archivo-style wordmark) via headless Chromium — no external fetches.
// Usage: node scripts/gen-og.mjs
// Re-run whenever the brand name/tagline/colors change.

import { chromium } from 'playwright';
import { mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';

const OUT_DIR = resolve(dirname(fileURLToPath(import.meta.url)), '..', 'public');
const OUT_FILE = resolve(OUT_DIR, 'og.png');
const WIDTH = 1200;
const HEIGHT = 630;

// Brand tokens mirrored from src/index.css (kept static — no CSS import to
// avoid coupling a one-off generator script to the app's build pipeline).
const html = `
<!doctype html>
<html>
<head>
<meta charset="UTF-8" />
<style>
  * { margin: 0; padding: 0; box-sizing: border-box; }
  html, body {
    width: ${WIDTH}px;
    height: ${HEIGHT}px;
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif;
  }
  .card {
    width: ${WIDTH}px;
    height: ${HEIGHT}px;
    position: relative;
    background: linear-gradient(135deg, #0f4736 0%, #17604a 100%);
    display: flex;
    flex-direction: column;
    justify-content: center;
    padding: 0 96px;
    overflow: hidden;
  }
  .eyebrow {
    font-size: 15px;
    font-weight: 600;
    letter-spacing: 0.12em;
    text-transform: uppercase;
    color: #cfe3da;
    margin-bottom: 22px;
  }
  .bars {
    display: inline-flex;
    align-items: flex-end;
    gap: 6px;
    margin-right: 14px;
    vertical-align: baseline;
  }
  .bars span {
    display: block;
    width: 12px;
    background: #ffffff;
    border-radius: 2px;
  }
  .bars span:nth-child(1) { height: 24px; }
  .bars span:nth-child(2) { height: 40px; }
  .bars span:nth-child(3) { height: 58px; }
  h1 {
    display: flex;
    align-items: flex-end;
    font-size: 72px;
    font-weight: 800;
    letter-spacing: -0.02em;
    color: #ffffff;
    line-height: 1;
  }
  p {
    margin-top: 26px;
    max-width: 760px;
    font-size: 26px;
    font-weight: 500;
    line-height: 1.5;
    color: #cfe3da;
  }
  .footline {
    position: absolute;
    left: 96px;
    bottom: 44px;
    font-size: 15px;
    font-weight: 600;
    letter-spacing: 0.04em;
    color: rgba(255, 255, 255, 0.55);
  }
</style>
</head>
<body>
  <div class="card">
    <div class="eyebrow">San Francisco &middot; Craigslist Rental Data</div>
    <h1><span class="bars"><span></span><span></span><span></span></span>SF Rental Analytics</h1>
    <p>Medians, price cuts, days on market, and neighborhood trends across the SF rental market.</p>
    <div class="footline">sfrentals &middot; updated continuously</div>
  </div>
</body>
</html>
`;

async function main() {
  mkdirSync(OUT_DIR, { recursive: true });
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: WIDTH, height: HEIGHT } });
  await page.setContent(html);
  await page.screenshot({ path: OUT_FILE });
  await browser.close();
  console.log(`Wrote ${OUT_FILE}`);
}

main();
