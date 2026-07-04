// Inline "what does this mean" affordance — a focusable ⓘ button that reveals
// a short explanation on hover/focus (pure-CSS bubble, no JS state). Escape
// blurs the trigger so the bubble dismisses without moving the pointer.
import { useId } from 'react';
import { Link } from 'react-router-dom';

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
      <span id={tipId} role="tooltip" className="infotip-bubble">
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
