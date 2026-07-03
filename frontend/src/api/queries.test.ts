import { describe, expect, it } from 'vitest';
import { advancedRun } from './queries';

describe('advancedRun', () => {
  it('adopts the first observed id without invalidating (hydration)', () => {
    const seen = { current: undefined as number | undefined };
    expect(advancedRun(seen, 100)).toBe(false);
    expect(seen.current).toBe(100);
  });

  it('ignores an unchanged id (remount / navigation return)', () => {
    const seen = { current: 100 as number | undefined };
    expect(advancedRun(seen, 100)).toBe(false);
    expect(seen.current).toBe(100);
  });

  it('invalidates on a genuine id advance and records it', () => {
    const seen = { current: 100 as number | undefined };
    expect(advancedRun(seen, 101)).toBe(true);
    expect(seen.current).toBe(101);
  });

  it('does nothing while the id is undefined (no runs yet)', () => {
    const seen = { current: undefined as number | undefined };
    expect(advancedRun(seen, undefined)).toBe(false);
    expect(seen.current).toBeUndefined();
  });
});
