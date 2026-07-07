// Freshness + run-health indicator. Polls /meta/last-run via useLastRun and
// shows "updated N min ago" plus a status chip (DESIGN.md §9).

import { useLastRun } from '../api/queries';
import { relativeTime } from '../utils/format';
import type { RunStatus } from '../api/types';

// Public-facing freshness wording — visitors don't need scraper-ops jargon,
// just "is the data current". Internal RunStatus keys drive the chip color
// (see .chip.<status> below); only the label copy changes here.
const LABEL: Record<RunStatus, string> = {
  ok: 'Live',
  running: 'Updating',
  degraded: 'Partial update',
  blocked: 'Data delayed',
  error: 'Data delayed',
};

// Shared between the ok/error render paths below so the wording can't drift.
const STALE_TITLE =
  'Last scrape run is more than 2x the usual interval old — data may be stale';
const SNAPSHOT_STALE_TITLE =
  "The scrape completed, but refreshing the dashboard's aggregated stats afterward failed — neighborhood snapshot and trend charts may show the previous cycle's numbers";
// Plain-language accessible name for the re-gate chip — the visible "N
// re-gated" label and its title stay terse/technical, but touch users (no
// hover) need the explanation reachable without scraper-ops jargon.
const regateAriaLabel = (n: number) =>
  `${n} listing${n === 1 ? '' : 's'} re-checked and re-classified since last run`;

export function LastUpdated() {
  const { data, isLoading, isError } = useLastRun();
  if (isLoading) {
    return <div className="updated">Checking freshness…</div>;
  }
  // API unreachable — distinct from "no runs yet". Keep the last stamp if we
  // have one so stale data still reads as stale, not falsely healthy.
  if (isError) {
    return (
      <div className="updated">
        {data && (
          <span>
            Updated <strong>{relativeTime(data.finished_at ?? data.started_at)}</strong>
          </span>
        )}
        {data?.stale && (
          <span
            className="chip"
            style={{ color: 'var(--neg)' }}
            title={STALE_TITLE}
            aria-label={STALE_TITLE}
          >
            <span className="dot" style={{ background: 'var(--neg)' }} />
            Stale
          </span>
        )}
        {data?.snapshot_stale && (
          <span
            className="chip"
            style={{ color: 'var(--warn)' }}
            title={SNAPSHOT_STALE_TITLE}
            aria-label={SNAPSHOT_STALE_TITLE}
          >
            <span className="dot" style={{ background: 'var(--warn)' }} />
            Showing last good snapshot
          </span>
        )}
        {data && data.rejected_regate > 0 && (
          <span
            className="chip"
            style={{ color: 'var(--warn)' }}
            title="Periodic re-gate sweep hid listings that previously passed the scam gate but no longer meet it"
            aria-label={regateAriaLabel(data.rejected_regate)}
          >
            <span className="dot" style={{ background: 'var(--warn)' }} />
            {data.rejected_regate} re-gated
          </span>
        )}
        <span className="chip error" aria-label="Status: Unreachable — could not reach the server">
          <span className="dot" />
          Unreachable
        </span>
      </div>
    );
  }
  // 200 null before the first scrape — show, don't error.
  if (!data) {
    return <div className="updated">No scrape runs yet</div>;
  }
  const stamp = data.finished_at ?? data.started_at;
  return (
    <div className="updated">
      <span>
        Updated <strong>{relativeTime(stamp)}</strong>
      </span>
      {data.stale && (
        <span
          className="chip"
          style={{ color: 'var(--neg)' }}
          title={STALE_TITLE}
          aria-label={STALE_TITLE}
        >
          <span className="dot" style={{ background: 'var(--neg)' }} />
          Stale
        </span>
      )}
      {data.snapshot_stale && (
        <span
          className="chip"
          style={{ color: 'var(--warn)' }}
          title={SNAPSHOT_STALE_TITLE}
          aria-label={SNAPSHOT_STALE_TITLE}
        >
          <span className="dot" style={{ background: 'var(--warn)' }} />
          Showing last good snapshot
        </span>
      )}
      {data.rejected_regate > 0 && (
        <span
          className="chip"
          style={{ color: 'var(--warn)' }}
          title="Periodic re-gate sweep hid listings that previously passed the scam gate but no longer meet it"
          aria-label={regateAriaLabel(data.rejected_regate)}
        >
          <span className="dot" style={{ background: 'var(--warn)' }} />
          {data.rejected_regate} re-gated
        </span>
      )}
      <span className={`chip ${data.status}`} aria-label={`Status: ${LABEL[data.status]}`}>
        <span className="dot" />
        {LABEL[data.status]}
      </span>
    </div>
  );
}
