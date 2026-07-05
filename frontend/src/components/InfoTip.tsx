// Inline "what does this mean" affordance — a focusable ⓘ button that reveals
// a short explanation on hover/focus (CSS-driven bubble; JS only clamps its
// horizontal position to the viewport). Escape blurs the trigger so the
// bubble dismisses without moving the pointer.
import { useId, useLayoutEffect, useRef } from 'react';
import { Link } from 'react-router-dom';

// Keep the bubble this far from the viewport edge when it would overflow.
const EDGE_MARGIN = 8;

interface InfoTipProps {
  /** Accessible name for the trigger button, e.g. "What's leverage?" */
  label: string;
  /** Short explanation shown in the bubble. */
  children: React.ReactNode;
  /** Optional "Learn more" link, e.g. to a methodology anchor. */
  to?: string;
}

export function InfoTip({ label, children, to }: InfoTipProps) {
  const tipId = useId();
  const bubbleRef = useRef<HTMLSpanElement>(null);

  // The bubble is always in the DOM (hidden via opacity/visibility, not
  // display:none), so it can be measured without waiting for it to open.
  // Re-measuring its default centered position and nudging it back inside
  // the viewport keeps it from overflowing near screen edges at any width.
  useLayoutEffect(() => {
    const bubble = bubbleRef.current;
    if (!bubble) return;

    const clamp = () => {
      bubble.style.removeProperty('--tip-shift');
      const rect = bubble.getBoundingClientRect();
      let shift = 0;
      if (rect.left < EDGE_MARGIN) shift = EDGE_MARGIN - rect.left;
      else if (rect.right > window.innerWidth - EDGE_MARGIN) {
        shift = window.innerWidth - EDGE_MARGIN - rect.right;
      }
      if (shift !== 0) bubble.style.setProperty('--tip-shift', `${shift}px`);
    };

    clamp();
    window.addEventListener('resize', clamp);
    return () => window.removeEventListener('resize', clamp);
  }, []);

  return (
    <span className="infotip">
      <button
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
