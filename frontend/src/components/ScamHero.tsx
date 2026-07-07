// Scam-rate hero — the dashboard's headline value prop and the reason the
// product exists. The sentence is static copy so a slow/failed fetch never
// blanks the first thing a visitor reads; only the percentage is an async
// token (inline skeleton while loading, "—" on error/no data).

import { Skeleton } from './Skeleton';

export function ScamHero({
  scamPct,
  isLoading,
  escapeOneInN,
}: {
  scamPct: string | null; // null while loading or on error/no data
  isLoading: boolean;
  escapeOneInN: number | null;
}) {
  return (
    <div className="scam-hero">
      <h2 className="scam-hero-lead">
        {isLoading ? (
          <Skeleton
            className="scam-hero-figure-skel"
            width={64}
            height={26}
            radius={4}
          />
        ) : (
          <span className="scam-hero-figure">{scamPct ?? '—'}</span>
        )}{' '}
        of new Craigslist SF listings are scams — we filter them out before
        they reach you.
      </h2>
      <p className="scam-hero-caveat">
        {escapeOneInN != null
          ? `Honest disclosure: about 1 in ${escapeOneInN} listings we pass still gets flagged later — always verify in person, never wire money.`
          : 'Always verify in person, never wire money.'}
      </p>
    </div>
  );
}
