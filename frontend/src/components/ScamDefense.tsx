// Scam self-defense — static renter guidance plus a live ranked list of
// content-free rejection reasons ("what the gate has caught"). Deliberately
// evergreen: unlike the trend/negotiation panels, this section has substance
// on day one, filling the young-tracker's empty-panel gap with something
// useful rather than "accruing…".

import { useScamReasons } from '../api/queries';
import { AsyncState, Card } from './ui';
import { fmtInt } from '../utils/format';
import { SINCE_LAUNCH } from '../utils/copy';

const TIPS: { title: string; body: string }[] = [
  {
    title: 'Never wire money or pay a deposit sight-unseen',
    body: 'No legitimate landlord asks for Zelle, wire transfer, or gift cards before you’ve toured the unit and met them in person.',
  },
  {
    title: 'Verify in person before any payment',
    body: 'Tour the actual unit and confirm the person holding the keys matches the name on the lease.',
  },
  {
    title: 'Treat a below-market price as a red flag, not a deal',
    body: 'A price well under comparable nearby units is the single strongest scam signal on Craigslist — it’s the top reason our own gate rejects a listing.',
  },
  {
    title: 'Reverse-image search the photos',
    body: 'Many scam listings reuse real photos lifted from other listings or real-estate sites.',
  },
  {
    title: 'Confirm who actually controls the unit',
    body: 'Ask for ID plus a lease or proof of ownership, and cross-check the address independently.',
  },
];

// reason_code is a short snake_case category (e.g. "below_market_scam"),
// never listing text (DESIGN §6) — humanize it, don't relabel it.
const humanize = (code: string): string => {
  const s = code.replace(/_/g, ' ');
  return s.charAt(0).toUpperCase() + s.slice(1);
};

export function ScamDefense() {
  const { data, isLoading, isError } = useScamReasons();
  const reasons = data?.reasons ?? [];
  const max = Math.max(...reasons.map((r) => r.count), 1);

  return (
    <section className="section">
      <div className="section-head">
        <div className="eyebrow">Stay safe</div>
        <h2 className="section-title">Scam self-defense</h2>
      </div>

      <div className="grid">
        <Card
          title="Before you wire a dollar"
          sub="the checks that catch nearly every scam"
          span={8}
        >
          <ul className="defense-list">
            {TIPS.map((t) => (
              <li key={t.title}>
                <strong>{t.title}.</strong> {t.body}
              </li>
            ))}
          </ul>
        </Card>

        <Card
          title="Top scam patterns caught"
          sub={`${SINCE_LAUNCH.toLowerCase()} · reason codes only`}
          span={4}
        >
          <AsyncState
            isLoading={isLoading}
            isError={isError}
            isEmpty={!reasons.length}
            emptyMessage={`${SINCE_LAUNCH} — every rejection reason lands here as the gate runs. Check back soon.`}
            skeleton="block"
            skeletonProps={{ height: 180 }}
          >
            <div className="neg-bars">
              {reasons.map((r) => (
                <div className="neg-row" key={r.reason_code}>
                  <div className="neg-name" title={r.reason_code}>
                    {humanize(r.reason_code)}
                  </div>
                  <div className="neg-track">
                    <div
                      className="neg-fill"
                      style={{ width: `${(r.count / max) * 100}%` }}
                    />
                  </div>
                  <div className="neg-meta mono">{fmtInt(r.count)}</div>
                </div>
              ))}
            </div>
          </AsyncState>
        </Card>
      </div>
    </section>
  );
}
