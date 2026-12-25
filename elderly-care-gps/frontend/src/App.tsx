import React from 'react';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { ToastContainer } from './components/ToastContainer';
import { AppLayout } from './layouts/AppLayout';
import { ActivityPage } from './pages/ActivityPage';
import { AdaptiveLabPage } from './pages/AdaptiveLabPage';
import { AlertsPage } from './pages/AlertsPage';
import { AnalysisLabPage } from './pages/AnalysisLabPage';
import { DashboardPage } from './pages/DashboardPage';
import { DevicesPage } from './pages/DevicesPage';
import { GeofencesPage } from './pages/GeofencesPage';
import { HistoryPage } from './pages/HistoryPage';
import { HomePage } from './pages/HomePage';
import { RoutineTestingLabPage } from './pages/RoutineTestingLabPage';
import { ScenarioBuilderPage } from './pages/ScenarioBuilderPage';
import { SettingsPage } from './pages/SettingsPage';
import { SimulationPage } from './pages/SimulationPage';
import { TrackerPage } from './pages/TrackerPage';
import { AuthProvider } from './providers/AuthContext';

export const App: React.FC = () => {
  return (
    <AuthProvider>
      <BrowserRouter>
        <Routes>
          <Route element={<AppLayout />}>
            <Route path="/" element={<HomePage />} />
            <Route path="/tracker" element={<TrackerPage />} />
            <Route path="/dashboard" element={<DashboardPage />} />
            <Route path="/map" element={<ActivityPage />} />
            <Route path="/activity" element={<ActivityPage />} />
            <Route path="/routine" element={<Navigate to="/map?tab=routine" replace />} />
            <Route path="/history" element={<HistoryPage />} />
            <Route path="/analysis" element={<AnalysisLabPage />} />
            <Route path="/adaptive-lab" element={<AdaptiveLabPage />} />
            <Route path="/scenario-builder" element={<ScenarioBuilderPage />} />
            <Route path="/routine-testing-lab" element={<RoutineTestingLabPage />} />
            <Route path="/geofences" element={<GeofencesPage />} />
            <Route path="/alerts" element={<AlertsPage />} />
            <Route path="/devices" element={<DevicesPage />} />
            <Route path="/simulation" element={<SimulationPage />} />
            <Route path="/settings" element={<SettingsPage />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Route>
        </Routes>
      </BrowserRouter>
      <ToastContainer />
    </AuthProvider>
  );
};

export default App;
