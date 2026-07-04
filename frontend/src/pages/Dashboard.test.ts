import { describe, expect, it } from 'vitest';
import { medianScopeLabel } from './Dashboard';

describe('medianScopeLabel', () => {
  it('flags an unscoped filter as blended across all sizes', () => {
    expect(medianScopeLabel(undefined)).toBe('all sizes');
  });

  it('names the specific bedroom count when one is selected', () => {
    expect(medianScopeLabel(0)).toBe('Studio');
    expect(medianScopeLabel(1)).toBe('1 BR');
  });
});
