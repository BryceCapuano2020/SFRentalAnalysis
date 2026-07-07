// Shared cold-start copy. The tracker is only days old, so several
// history-dependent panels (trends, WoW, time-to-delist, cut watch) are
// legitimately empty at launch. One anchor phrase keeps that framing
// consistent — confident and honest, never a bare "no data".
export const SINCE_LAUNCH = 'Tracking since launch';

// Days-on-market/time-to-delist understatement caveat. State this in full
// once per page, at the metric's first appearance — use DOM_CAVEAT_SHORT for
// any later repeat on the same page. Repeating the full paragraph everywhere
// reads as anxiety rather than rigor and trains users to skim past all
// caveats, including the load-bearing scam one. Methodology's "Time on
// market" section is the canonical, fullest explanation.
export const DOM_CAVEAT =
  "Only counts listings that have already delisted — still-active ones " +
  "aren't included, understating typical time-to-rent. Scraping gaps can " +
  "also stretch a listing's apparent days on market.";

export const DOM_CAVEAT_SHORT =
  'Same days-on-market caveat as above — see Methodology for the full explanation.';
