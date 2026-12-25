import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

vi.mock('react-leaflet', () => ({
  MapContainer: ({ children }: { children: React.ReactNode }) => <div data-testid="mock-map">{children}</div>,
  TileLayer: () => null,
  Polyline: ({ pathOptions }: { pathOptions?: { color?: string } }) => (
    <div data-testid="mock-polyline" data-color={pathOptions?.color ?? ''} />
  ),
  Circle: () => null,
  CircleMarker: ({ children }: { children?: React.ReactNode }) => <div data-testid="mock-circle-marker">{children}</div>,
  Marker: ({ children }: { children?: React.ReactNode }) => <div data-testid="mock-marker">{children}</div>,
  Popup: ({ children }: { children?: React.ReactNode }) => <div>{children}</div>,
  Tooltip: ({ children }: { children?: React.ReactNode }) => <div>{children}</div>,
  useMap: () => ({
    dragging: { enable: vi.fn(), disable: vi.fn() },
    getContainer: () => {
      const div = document.createElement('div');
      return div;
    },
    containerPointToLatLng: () => ({ lat: 21.0285, lng: 105.8542 }),
  }),
  useMapEvents: () => null,
}));

const mockAuth = {
  user: { id: 'u-admin', username: 'admin', role: 'admin', full_name: 'Admin' },
  loading: false,
  login: vi.fn(),
  quickLoginRole: vi.fn(),
  logout: vi.fn(),
  addToast: vi.fn(),
  toasts: [],
  dismissToast: vi.fn(),
};

vi.mock('../providers/AuthContext', () => ({
  useAuth: () => mockAuth,
}));

vi.mock('../services/scenarioApi', () => ({
  scenarioApi: {
    listScenarios: vi.fn().mockResolvedValue([]),
  },
}));

import { ScenarioBuilderPage } from '../pages/ScenarioBuilderPage';

describe('ScenarioBuilderPage 4-Layer Map Controls (Phase 5.1)', () => {
  it('renders and independently toggles all 4 distinct GPS map layers', () => {
    render(
      <MemoryRouter>
        <ScenarioBuilderPage />
      </MemoryRouter>
    );

    const gtBtn = screen.getByRole('button', { name: /Ground Truth \(OSM\)/i });
    const rawBtn = screen.getByRole('button', { name: /Simulated Raw GPS/i });
    const kalmanBtn = screen.getByRole('button', { name: /Filtered GPS \(Kalman\)/i });
    const mmBtn = screen.getByRole('button', { name: /Map Matching \(OSM\)/i });

    expect(gtBtn).toBeInTheDocument();
    expect(rawBtn).toBeInTheDocument();
    expect(kalmanBtn).toBeInTheDocument();
    expect(mmBtn).toBeInTheDocument();

    // Initially Ground Truth, Simulated Raw, and Filtered Kalman are active; Map Matching is off
    expect(gtBtn.className).not.toContain('line-through');
    expect(rawBtn.className).not.toContain('line-through');
    expect(kalmanBtn.className).not.toContain('line-through');
    expect(mmBtn.className).toContain('line-through');

    // Toggle each layer independently
    fireEvent.click(gtBtn);
    expect(gtBtn.className).toContain('line-through');

    fireEvent.click(mmBtn);
    expect(mmBtn.className).not.toContain('line-through');
  });
});
