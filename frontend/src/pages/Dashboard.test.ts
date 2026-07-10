import { describe, expect, it } from 'vitest';
import { medianScopeLabel } from './Dashboard';

describe('medianScopeLabel', () => {
  it('flags an unscoped filter as blended across all sizes', () => {
    expect(medianScopeLabel(undefined, undefined)).toBe('all sizes');
  });

  it('names a single bedroom count when min == max', () => {
    expect(medianScopeLabel(0, 0)).toBe('Studio');
    expect(medianScopeLabel(1, 1)).toBe('1 BR');
  });

  it('describes a true range and open-ended bounds', () => {
    expect(medianScopeLabel(1, 3)).toBe('1–3 BR');
    expect(medianScopeLabel(2, undefined)).toBe('2+ BR');
    expect(medianScopeLabel(2, 5)).toBe('2+ BR');
  });
});
