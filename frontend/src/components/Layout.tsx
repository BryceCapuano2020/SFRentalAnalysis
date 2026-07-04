// App chrome: top nav, freshness indicator, mock-mode banner.

import { useEffect } from 'react';
import { Link, NavLink, Outlet, useLocation } from 'react-router-dom';
import { LastUpdated } from './LastUpdated';
import { ErrorBoundary } from './ErrorBoundary';
import { USE_MOCK } from '../api';

// Per-route document titles (centralized here so page files stay untouched).
const ROUTE_TITLES: Record<string, string> = {
  '/': 'Dashboard',
  '/budget': 'Budget',
  '/listings': 'Listings',
  '/gone': 'Gone',
  '/map': 'Map',
  '/methodology': 'Methodology',
};

export function Layout() {
  const { pathname } = useLocation();

  useEffect(() => {
    const section = ROUTE_TITLES[pathname];
    document.title = section ? `${section} · SF Rental Analytics` : 'SF Rental Analytics';
  }, [pathname]);

  return (
    <div className="app">
      <a href="#main-content" className="skip-link">
        Skip to content
      </a>
      <header className="topbar">
        <div className="brand">
          SF Rental <span>Analytics</span>
        </div>
        <nav className="nav">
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
      </header>
      <main id="main-content" className="content">
        <ErrorBoundary resetKey={pathname}>
          <Outlet />
        </ErrorBoundary>
      </main>
      <footer className="footer">
        <div className="footer-meta">
          <Link to="/methodology">Methodology</Link>
          <span className="footer-dot">·</span>
          <span>data refreshed every 2h</span>
          <span className="footer-dot">·</span>
          <span>listings from Craigslist, analysis ours</span>
        </div>
        <div className="footer-legal">
          Unofficial tool — not affiliated with, endorsed by, or sponsored by
          Craigslist. Removal requests:{' '}
          <a href="mailto:bryce.capuano@gmail.com">bryce.capuano@gmail.com</a>
        </div>
      </footer>
    </div>
  );
}
