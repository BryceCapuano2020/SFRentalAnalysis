## Browser / UI verification (you have this capability)

A passing `npm run build` only proves the frontend compiles — it does NOT prove pages render or that Vega charts actually draw. You CAN verify the running UI in a real browser, so do it whenever a UI change matters:

- **How:** drive headless Chrome via Playwright. Playwright + a Chromium build are installed permanently in this environment. A reusable harness lives at `scripts/verify-ui.mjs` — it boots nothing itself; start the Go server and Vite dev server first, then run it.
- **Typical flow:** start backend (`AUTH_TOKEN=testtoken DATABASE=/tmp/dataviz-verify.db go run ./cmd/server`), seed+publish the example story, start `cd frontend && npm run dev`, then `node scripts/verify-ui.mjs`. It screenshots home / story / review into `verification/*.png`, asserts charts rendered (svg/canvas with non-zero size), and tallies console/page errors.
- **Always look at the screenshots yourself** (Read the PNGs) — don't just trust assertions. Confirm charts show real plotted data, sourcing is visible, and nothing is blank/broken.
- If a system Chrome is needed instead of the bundled Chromium, it's at `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome` (Playwright `channel: 'chrome'`).