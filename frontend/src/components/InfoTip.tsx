// Inline "what does this mean" affordance — a focusable ⓘ button that reveals
// a short explanation on hover/focus. The bubble renders with `position:
// fixed` at JS-computed viewport coordinates (not CSS-anchored to the
// trigger) so it can escape ancestors that clip overflow, e.g. `.table-wrap`'s
// scroll box. Escape blurs the trigger so the bubble dismisses without moving
// the pointer.
import { useId, useLayoutEffect, useRef } from 'react';
import { Link } from 'react-router-dom';

// Keep the bubble this far from the viewport edge when it would overflow.
const EDGE_MARGIN = 8;
// Gap between the trigger and the bubble.
const GAP = 7;

interface InfoTipProps {
  /** Accessible name for the trigger button, e.g. "What's median rent?" */
  label: string;
  /** Short explanation shown in the bubble. */
  children: React.ReactNode;
  /** Optional "Learn more" link, e.g. to a docs anchor. */
  to?: string;
}

export function InfoTip({ label, children, to }: InfoTipProps) {
  const tipId = useId();
  const triggerRef = useRef<HTMLButtonElement>(null);
  const bubbleRef = useRef<HTMLSpanElement>(null);

  // Positioning is computed on activation (hover/focus) rather than up
  // front, since the bubble opens above the trigger by default and flips
  // below when there isn't room — both need the trigger's live position.
  useLayoutEffect(() => {
    const trigger = triggerRef.current;
    const bubble = bubbleRef.current;
    if (!trigger || !bubble) return;

    let active = false;

    const place = () => {
      const triggerRect = trigger.getBoundingClientRect();
      const bubbleRect = bubble.getBoundingClientRect();

      const openAbove = triggerRect.top - bubbleRect.height - GAP >= EDGE_MARGIN;
      const top = openAbove
        ? triggerRect.top - bubbleRect.height - GAP
        : triggerRect.bottom + GAP;

      const maxLeft = Math.max(window.innerWidth - bubbleRect.width - EDGE_MARGIN, EDGE_MARGIN);
      const left = Math.min(
        Math.max(triggerRect.left + triggerRect.width / 2 - bubbleRect.width / 2, EDGE_MARGIN),
        maxLeft,
      );

      bubble.style.top = `${top}px`;
      bubble.style.left = `${left}px`;
    };

    const activate = () => {
      active = true;
      place();
    };
    const deactivate = () => {
      active = false;
    };
    const reposition = () => {
      if (active) place();
    };

    trigger.addEventListener('mouseenter', activate);
    trigger.addEventListener('focus', activate);
    trigger.addEventListener('mouseleave', deactivate);
    trigger.addEventListener('blur', deactivate);
    window.addEventListener('scroll', reposition, true);
    window.addEventListener('resize', reposition);

    return () => {
      trigger.removeEventListener('mouseenter', activate);
      trigger.removeEventListener('focus', activate);
      trigger.removeEventListener('mouseleave', deactivate);
      trigger.removeEventListener('blur', deactivate);
      window.removeEventListener('scroll', reposition, true);
      window.removeEventListener('resize', reposition);
    };
  }, []);

  return (
    <span className="infotip">
      <button
        ref={triggerRef}
        type="button"
        className="infotip-trigger"
        aria-label={label}
        aria-describedby={tipId}
        onKeyDown={(e) => {
          if (e.key === 'Escape') e.currentTarget.blur();
        }}
      >
        <span aria-hidden="true">i</span>
      </button>
      <span id={tipId} role="tooltip" className="infotip-bubble" ref={bubbleRef}>
        {children}
        {to && (
          <>
            {' '}
            <Link to={to} className="infotip-link">
              Learn more
            </Link>
          </>
        )}
      </span>
    </span>
  );
}
