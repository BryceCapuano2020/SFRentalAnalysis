import { describe, expect, it } from 'vitest';
import {
  chainSpan,
  postMortemDaysLabel,
  repostPriceVaries,
  sortChainMembers,
} from './ListingDetail';

describe('repostPriceVaries', () => {
  it('flags a group whose prices spread beyond 15% (mixed units)', () => {
    expect(repostPriceVaries([9050, 12700])).toBe(true); // +40%
  });

  it('treats a tight spread as the same unit relisted', () => {
    expect(repostPriceVaries([9000, 9100])).toBe(false); // ~1%
  });

  it('needs 2+ priced members to judge', () => {
    expect(repostPriceVaries([9050])).toBe(false);
    expect(repostPriceVaries([9050, null, undefined])).toBe(false);
  });

  it('ignores null/zero prices when measuring spread', () => {
    expect(repostPriceVaries([null, 9000, 9100, 0])).toBe(false);
  });
});

describe('postMortemDaysLabel', () => {
  it('prefers lifecycle days when present', () => {
    expect(postMortemDaysLabel(30, 12)).toBe('30d');
  });

  it('falls back to days_tracked on a 0/null lifecycle (|| not ??)', () => {
    expect(postMortemDaysLabel(0, 12)).toBe('12d');
    expect(postMortemDaysLabel(null, 12)).toBe('12d');
  });

  it('renders "< 1 day" when the result is still 0', () => {
    expect(postMortemDaysLabel(0, 0)).toBe('< 1 day');
    expect(postMortemDaysLabel(null, 0)).toBe('< 1 day');
  });
});

describe('sortChainMembers', () => {
  it('orders by first_seen, then cl_post_id for ties (stable)', () => {
    const members = [
      { first_seen: '2026-07-03', cl_post_id: 5 },
      { first_seen: '2026-07-01', cl_post_id: 9 },
      { first_seen: '2026-07-03', cl_post_id: 2 },
    ];
    expect(sortChainMembers(members).map((m) => m.cl_post_id)).toEqual([9, 2, 5]);
  });

  it('does not mutate the input', () => {
    const members = [
      { first_seen: '2026-07-03', cl_post_id: 2 },
      { first_seen: '2026-07-01', cl_post_id: 1 },
    ];
    sortChainMembers(members);
    expect(members[0].cl_post_id).toBe(2);
  });
});

describe('chainSpan', () => {
  const base = { cl_post_id: 1, title: 't', price: 100, is_self: false };

  it('renders "→ active" for a still-live member', () => {
    expect(chainSpan({ ...base, first_seen: '2026-07-01T00:00:00Z', delisted_at: null })).toBe(
      '2026-07-01 → active',
    );
  });

  it('collapses a same-day span to "(< 1 day)"', () => {
    expect(
      chainSpan({
        ...base,
        first_seen: '2026-07-03T09:00:00Z',
        delisted_at: '2026-07-03T20:00:00Z',
      }),
    ).toBe('2026-07-03 (< 1 day)');
  });

  it('renders a full range across distinct days', () => {
    expect(
      chainSpan({
        ...base,
        first_seen: '2026-07-01T00:00:00Z',
        delisted_at: '2026-07-05T00:00:00Z',
      }),
    ).toBe('2026-07-01 → 2026-07-05');
  });
});
