import { lazy, Suspense } from 'react';
import { Navigate, Route, Routes } from 'react-router-dom';
import { Layout } from './components/Layout';
import { NotFound } from './components/NotFound';

// Route-level code splitting: each page is its own chunk, so heavy deps
// (echarts, maplibre-gl) load only on the routes that use them.
const Dashboard = lazy(() => import('./pages/Dashboard').then((m) => ({ default: m.Dashboard })));
const Budget = lazy(() => import('./pages/Budget').then((m) => ({ default: m.Budget })));
const Listings = lazy(() => import('./pages/Listings').then((m) => ({ default: m.Listings })));
const ListingDetail = lazy(() =>
  import('./pages/ListingDetail').then((m) => ({ default: m.ListingDetail })),
);
const Gone = lazy(() => import('./pages/Gone').then((m) => ({ default: m.Gone })));
const MapView = lazy(() => import('./pages/MapView').then((m) => ({ default: m.MapView })));
const Methodology = lazy(() =>
  import('./pages/Methodology').then((m) => ({ default: m.Methodology })),
);
const Terms = lazy(() => import('./pages/Terms').then((m) => ({ default: m.Terms })));
const Privacy = lazy(() => import('./pages/Privacy').then((m) => ({ default: m.Privacy })));

// Minimal, dependency-free placeholder shown while a page chunk loads.
// Layout (chrome) renders eagerly; only the routed content suspends.
// One-viewport min-height keeps the footer below the fold during the load,
// so it isn't visible-then-gone when the real page mounts (CLS).
function PageFallback() {
  return <div className="page-fallback">Loading…</div>;
}

function page(element: JSX.Element) {
  return <Suspense fallback={<PageFallback />}>{element}</Suspense>;
}

export function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={page(<Dashboard />)} />
        <Route path="budget" element={page(<Budget />)} />
        <Route path="listings" element={page(<Listings />)} />
        <Route path="listing/:id" element={page(<ListingDetail />)} />
        {/* No id → the listing index (bare /listing/ would otherwise render blank). */}
        <Route path="listing" element={<Navigate to="/listings" replace />} />
        <Route path="gone" element={page(<Gone />)} />
        <Route path="map" element={page(<MapView />)} />
        <Route path="methodology" element={page(<Methodology />)} />
        <Route path="terms" element={page(<Terms />)} />
        <Route path="privacy" element={page(<Privacy />)} />
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  );
}
