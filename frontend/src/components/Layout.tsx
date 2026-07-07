// App chrome: top nav, freshness indicator, mock-mode banner.

import { useEffect, useRef, useState } from 'react';
import { NavLink, Outlet, useLocation } from 'react-router-dom';
import { LastUpdated } from './LastUpdated';
import { ErrorBoundary } from './ErrorBoundary';
import { USE_MOCK } from '../api';
import { useLastRun } from '../api/queries';

// Fallback while last-run hasn't loaded yet / has no data — matches the
// backend's default (config.py scrape_interval_hours) so the placeholder
// reads true in the common case.
const DEFAULT_SCRAPE_INTERVAL_HOURS = 2;

// Per-route document titles (centralized here so page files stay untouched).
const ROUTE_TITLES: Record<string, string> = {
  '/': 'Dashboard',
  '/budget': 'Budget',
  '/listings': 'Listings',
  '/gone': 'Gone',
  '/map': 'Map',
  '/methodology': 'Methodology',
  '/terms': 'Terms',
  '/privacy': 'Privacy',
};

// Below this width the nav becomes a dropdown overlay instead of an inline
// row (see .nav-toggle / .nav-open in index.css) — only then does opening it
// warrant moving/trapping focus. jsdom has no matchMedia, so default to
// "not mobile" when it's unavailable (tests never open the menu).
function isMobileNav() {
  return typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    ? window.matchMedia('(max-width: 880px)').matches
    : false;
}

export function Layout() {
  const { pathname } = useLocation();
  const [navOpen, setNavOpen] = useState(false);
  const toggleRef = useRef<HTMLButtonElement>(null);
  const navRef = useRef<HTMLElement>(null);
  const { data: lastRun } = useLastRun();
  const scrapeIntervalHours = lastRun?.scrape_interval_hours ?? DEFAULT_SCRAPE_INTERVAL_HOURS;

  // Route change closes the mobile menu (also covers the title update).
  useEffect(() => {
    const section = ROUTE_TITLES[pathname];
    document.title = section ? `${section} · SF Rental Analytics` : 'SF Rental Analytics';
    setNavOpen(false);
  }, [pathname]);

  // On open (mobile only — desktop nav is inline, not an overlay): move
  // focus into the menu, trap Tab within it, and let Escape close it and
  // return focus to the toggle.
  useEffect(() => {
    if (!navOpen) return;
    let raf = 0;
    if (isMobileNav()) {
      // .nav's visibility flip rides a CSS transition (index.css), which
      // takes a couple of frames to commit after the class lands — an
      // element still computed as hidden silently refuses focus(). Poll a
      // few frames instead of guessing a fixed delay.
      const tryFocus = (attempt: number) => {
        const nav = navRef.current;
        if (!nav) return;
        if (getComputedStyle(nav).visibility === 'hidden' && attempt < 5) {
          raf = requestAnimationFrame(() => tryFocus(attempt + 1));
          return;
        }
        nav.querySelector<HTMLElement>('a')?.focus();
      };
      raf = requestAnimationFrame(() => tryFocus(0));
    }
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setNavOpen(false);
        toggleRef.current?.focus();
        return;
      }
      if (e.key !== 'Tab' || !isMobileNav()) return;
      const links = navRef.current?.querySelectorAll<HTMLElement>('a');
      if (!links || links.length === 0) return;
      const first = links[0];
      const last = links[links.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    };
    document.addEventListener('keydown', onKeyDown);
    return () => {
      if (raf) cancelAnimationFrame(raf);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [navOpen]);

  // Clicking/tapping outside the open menu and its toggle dismisses it.
  useEffect(() => {
    if (!navOpen) return;
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (navRef.current?.contains(target) || toggleRef.current?.contains(target)) return;
      setNavOpen(false);
    };
    document.addEventListener('mousedown', onPointerDown);
    return () => document.removeEventListener('mousedown', onPointerDown);
  }, [navOpen]);

  return (
    <div className="app">
      <a href="#main-content" className="skip-link">
        Skip to content
      </a>
      <header className="topbar">
        <div className="brand">
          SF Rental <span>Analytics</span>
        </div>
        <nav
          ref={navRef}
          id="primary-nav"
          className={navOpen ? 'nav nav-open' : 'nav'}
          onClick={(e) => {
            if ((e.target as HTMLElement).closest('a')) setNavOpen(false);
          }}
        >
          <NavLink to="/" end>
            Dashboard
          </NavLink>
          <NavLink to="/budget">Budget</NavLink>
          <NavLink to="/listings">Listings</NavLink>
          <NavLink to="/gone">Gone</NavLink>
          <NavLink to="/map">Map</NavLink>
          <NavLink to="/methodology">Methodology</NavLink>
        </nav>
        <div className="topbar-right">
          <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
            {USE_MOCK && <span className="mock-banner">MOCK DATA</span>}
            <LastUpdated />
          </div>
        </div>
        <button
          ref={toggleRef}
          type="button"
          className="nav-toggle"
          aria-expanded={navOpen}
          aria-controls="primary-nav"
          aria-label={navOpen ? 'Close navigation menu' : 'Open navigation menu'}
          onClick={() => setNavOpen((open) => !open)}
        >
          <span className="nav-toggle-bars">
            <span />
            <span />
            <span />
          </span>
        </button>
      </header>
      <main id="main-content" className="content">
        <ErrorBoundary resetKey={pathname}>
          <Outlet />
        </ErrorBoundary>
      </main>
      <footer className="footer">
        <div className="footer-meta">
          <NavLink to="/methodology">Methodology</NavLink>
          <span className="footer-dot">·</span>
          <NavLink to="/terms">Terms</NavLink>
          <span className="footer-dot">·</span>
          <NavLink to="/privacy">Privacy</NavLink>
          <span className="footer-dot">·</span>
          <span>data refreshed every {scrapeIntervalHours}h</span>
          <span className="footer-dot">·</span>
          <span>listings from Craigslist, analysis ours</span>
        </div>
        <div className="footer-legal">
          Unofficial tool — not affiliated with, endorsed by, or sponsored by
          Craigslist. Informational only, not professional or financial
          advice — accuracy not guaranteed. Removal requests:{' '}
          <a href="mailto:bryce.capuano@gmail.com">bryce.capuano@gmail.com</a>
        </div>
      </footer>
    </div>
  );
}
