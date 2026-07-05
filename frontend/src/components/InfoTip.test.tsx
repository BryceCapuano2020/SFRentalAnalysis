import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import { InfoTip } from './InfoTip';

describe('InfoTip', () => {
  it('exposes an accessible, keyboard-focusable trigger', () => {
    render(
      <MemoryRouter>
        <InfoTip label="What's median rent?">Explanation text</InfoTip>
      </MemoryRouter>,
    );
    const trigger = screen.getByRole('button', { name: "What's median rent?" });
    expect(trigger).toBeTruthy();
    expect(trigger.tagName).toBe('BUTTON');
  });

  it('associates the trigger with the tooltip content via aria-describedby', () => {
    render(
      <MemoryRouter>
        <InfoTip label="What's median rent?">Explanation text</InfoTip>
      </MemoryRouter>,
    );
    const trigger = screen.getByRole('button', { name: "What's median rent?" });
    const tooltip = screen.getByRole('tooltip');
    expect(trigger.getAttribute('aria-describedby')).toBe(tooltip.id);
    expect(tooltip.textContent).toContain('Explanation text');
  });

  it('renders a "Learn more" link when `to` is given', () => {
    render(
      <MemoryRouter>
        <InfoTip label="What's median rent?" to="/docs#median-rent">
          Explanation text
        </InfoTip>
      </MemoryRouter>,
    );
    const link = screen.getByRole('link', { name: 'Learn more' });
    expect(link.getAttribute('href')).toBe('/docs#median-rent');
  });

  it('omits the link when `to` is not given', () => {
    render(
      <MemoryRouter>
        <InfoTip label="What's median rent?">Explanation text</InfoTip>
      </MemoryRouter>,
    );
    expect(screen.queryByRole('link')).toBeNull();
  });
});
