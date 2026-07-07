// Top scam patterns caught — a live ranked list of content-free rejection
// reasons ("what the gate has caught"). Deliberately evergreen: unlike the
// trend/negotiation panels, this panel has substance on day one, filling the
// young-tracker's empty-panel gap with something useful rather than
// "accruing…".

import { useScamReasons } from '../api/queries';
import { AsyncState, Card } from './ui';
import { fmtInt } from '../utils/format';
import { SINCE_LAUNCH } from '../utils/copy';

// reason_code is a short snake_case category (e.g. "below_market_scam"),
// never listing text (DESIGN §6) — humanize it, don't relabel it.
const humanize = (code: string): string => {
  const s = code.replace(/_/g, ' ');
  return s.charAt(0).toUpperCase() + s.slice(1);
};

export function ScamPatterns() {
  const { data, isLoading, isError } = useScamReasons();
  const reasons = data?.reasons ?? [];
  const max = Math.max(...reasons.map((r) => r.count), 1);

  return (
    <Card
      title="Top scam patterns caught"
      sub={`${SINCE_LAUNCH.toLowerCase()} · reason codes only`}
      span={6}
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
  );
}
