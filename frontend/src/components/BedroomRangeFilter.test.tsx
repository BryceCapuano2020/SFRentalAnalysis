import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { BedroomRangeFilter } from './BedroomRangeFilter';

describe('BedroomRangeFilter', () => {
  it('emits a full range patch when the min changes, preserving max', () => {
    const onChange = vi.fn();
    render(
      <BedroomRangeFilter value={{ bedsMax: 3 }} onChange={onChange} idPrefix="t" />,
    );
    fireEvent.change(screen.getByLabelText('Min beds'), { target: { value: '1' } });
    expect(onChange).toHaveBeenCalledWith({ bedsMin: 1, bedsMax: 3 });
  });

  it('clears a bound when "Any" is picked', () => {
    const onChange = vi.fn();
    render(
      <BedroomRangeFilter
        value={{ bedsMin: 2, bedsMax: 4 }}
        onChange={onChange}
        idPrefix="t"
      />,
    );
    fireEvent.change(screen.getByLabelText('Max beds'), { target: { value: '' } });
    expect(onChange).toHaveBeenCalledWith({ bedsMin: 2, bedsMax: undefined });
  });

  it('raises max to meet a higher min so the range never inverts', () => {
    const onChange = vi.fn();
    render(
      <BedroomRangeFilter
        value={{ bedsMin: 1, bedsMax: 2 }}
        onChange={onChange}
        idPrefix="t"
      />,
    );
    fireEvent.change(screen.getByLabelText('Min beds'), { target: { value: '4' } });
    expect(onChange).toHaveBeenCalledWith({ bedsMin: 4, bedsMax: 4 });
  });

  it('lowers min to meet a lower max so the range never inverts', () => {
    const onChange = vi.fn();
    render(
      <BedroomRangeFilter
        value={{ bedsMin: 3, bedsMax: 4 }}
        onChange={onChange}
        idPrefix="t"
      />,
    );
    fireEvent.change(screen.getByLabelText('Max beds'), { target: { value: '1' } });
    expect(onChange).toHaveBeenCalledWith({ bedsMin: 1, bedsMax: 1 });
  });
});
