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

export function Layout() {
  const { pathname } = useLocation();
  const [navOpen, setNavOpen] = useState(false);
  const toggleRef = useRef<HTMLButtonElement>(null);
  const { data: lastRun } = useLastRun();
  const scrapeIntervalHours = lastRun?.scrape_interval_hours ?? DEFAULT_SCRAPE_INTERVAL_HOURS;

  // Route change closes the mobile menu (also covers the title update).
  useEffect(() => {
    const section = ROUTE_TITLES[pathname];
    document.title = section ? `${section} · SF Rental Analytics` : 'SF Rental Analytics';
    setNavOpen(false);
  }, [pathname]);

  // Escape closes the menu and returns focus to the toggle.
  useEffect(() => {
    if (!navOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setNavOpen(false);
        toggleRef.current?.focus();
      }
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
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
