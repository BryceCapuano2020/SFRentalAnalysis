// App chrome: top nav, freshness indicator, mock-mode banner.

import { NavLink, Outlet } from 'react-router-dom';
import { LastUpdated } from './LastUpdated';
import { USE_MOCK } from '../api';

export function Layout() {
  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          SF<span>Rentals</span>
        </div>
        <nav className="nav">
          <NavLink to="/" end>
            Dashboard
          </NavLink>
          <NavLink to="/budget">Budget</NavLink>
          <NavLink to="/listings">Listings</NavLink>
          <NavLink to="/map">Map</NavLink>
        </nav>
        <div className="topbar-right">
          <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
            {USE_MOCK && <span className="mock-banner">MOCK DATA</span>}
            <LastUpdated />
          </div>
        </div>
      </header>
      <main className="content">
        <Outlet />
      </main>
    </div>
  );
}
