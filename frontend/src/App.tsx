import { Route, Routes } from 'react-router-dom';
import { Layout } from './components/Layout';
import { Budget } from './pages/Budget';
import { Dashboard } from './pages/Dashboard';
import { Listings } from './pages/Listings';
import { MapView } from './pages/MapView';

export function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Dashboard />} />
        <Route path="budget" element={<Budget />} />
        <Route path="listings" element={<Listings />} />
        <Route path="map" element={<MapView />} />
      </Route>
    </Routes>
  );
}
