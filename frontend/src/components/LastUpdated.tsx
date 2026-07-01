// Freshness + run-health indicator. Polls /meta/last-run via useLastRun and
// shows "updated N min ago" plus a status chip (DESIGN.md §9).

import { useLastRun } from '../api/queries';
import { relativeTime } from '../utils/format';
import type { RunStatus } from '../api/types';

const LABEL: Record<RunStatus, string> = {
  ok: 'Healthy',
  running: 'Scraping',
  blocked: 'Blocked',
  error: 'Error',
};

export function LastUpdated() {
  const { data, isLoading } = useLastRun();
  if (isLoading) {
    return <div className="updated">Checking freshness…</div>;
  }
  // 200 null (or a failed poll) before the first scrape — show, don't error.
  if (!data) {
    return <div className="updated">No scrape runs yet</div>;
  }
  const stamp = data.finished_at ?? data.started_at;
  return (
    <div className="updated">
      <span>
        Updated <strong>{relativeTime(stamp)}</strong>
      </span>
      <span className={`chip ${data.status}`}>
        <span className="dot" />
        {LABEL[data.status]}
      </span>
    </div>
  );
}
