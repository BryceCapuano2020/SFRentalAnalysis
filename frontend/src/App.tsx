import { Navigate, Route, Routes } from 'react-router-dom';
import { Layout } from './components/Layout';
import { Budget } from './pages/Budget';
import { Dashboard } from './pages/Dashboard';
import { ListingDetail } from './pages/ListingDetail';
import { Gone } from './pages/Gone';
import { Listings } from './pages/Listings';
import { MapView } from './pages/MapView';
import { Methodology } from './pages/Methodology';
import { NotFound } from './components/NotFound';

export function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Dashboard />} />
        <Route path="budget" element={<Budget />} />
        <Route path="listings" element={<Listings />} />
        <Route path="listing/:id" element={<ListingDetail />} />
        {/* No id → the listing index (bare /listing/ would otherwise render blank). */}
        <Route path="listing" element={<Navigate to="/listings" replace />} />
        <Route path="gone" element={<Gone />} />
        <Route path="map" element={<MapView />} />
        <Route path="methodology" element={<Methodology />} />
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  );
}
