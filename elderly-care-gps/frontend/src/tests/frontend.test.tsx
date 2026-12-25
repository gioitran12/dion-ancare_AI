import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { GpsMap } from '../components/GpsMap';
import { AnalysisLabPage } from '../pages/AnalysisLabPage';
import { TrackerPage } from '../pages/TrackerPage';
import { AuthProvider } from '../providers/AuthContext';
import { SimulationLocationProvider } from '../providers/SimulationLocationProvider';
import { formatDistance, getLocationStatusLabel, getQualityLabel } from '../utils/format';
import { LocationRecord } from '../types/gps';

// Mock react-leaflet cleanly for jsdom tests so we can assert map, marker, accuracy circle, and polyline props
vi.mock('react-leaflet', () => ({
  MapContainer: ({ children }: { children: React.ReactNode }) => (
    <div data-testid="leaflet-map">{children}</div>
  ),
  TileLayer: ({ url, attribution }: { url: string; attribution: string }) => (
    <div data-testid="leaflet-tile" data-url={url} data-attribution={attribution} />
  ),
  Marker: ({ position, children }: { position: [number, number]; children?: React.ReactNode }) => (
    <div data-testid="leaflet-marker" data-lat={position[0]} data-lon={position[1]}>
      {children}
    </div>
  ),
  Circle: ({ radius }: { radius: number }) => (
    <div data-testid="leaflet-accuracy-circle" data-radius={radius} />
  ),
  CircleMarker: ({ children }: { children?: React.ReactNode }) => (
    <div data-testid="leaflet-circle-marker">{children}</div>
  ),
  Polyline: ({ positions }: { positions: [number, number][] }) => (
    <div data-testid="leaflet-polyline" data-count={positions.length} />
  ),
  Popup: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  useMap: () => ({
    setView: vi.fn(),
    panTo: vi.fn(),
    getZoom: () => 16,
  }),
}));

const sampleLoc: LocationRecord = {
  id: 'rec-1',
  event_id: 'evt-1',
  device_id: 'dev-1',
  session_id: null,
  schema_version: 1,
  source: 'browser_real',
  latitude: 21.0285,
  longitude: 105.8542,
  accuracy_m: 12.5,
  altitude_m: null,
  speed_mps: 1.4,
  heading_deg: 90,
  recorded_at: '2026-12-08T07:00:00Z',
  received_at: '2026-12-08T07:00:01Z',
  quality_status: 'GOOD',
  is_outlier: false,
  rejection_reason: null,
  is_simulated: false,
};

describe('GpsMap Component', () => {
  it('shows empty state without fake marker when no location exists', () => {
    render(<GpsMap deviceName="Ông Nội" latestLocation={null} historyRecords={[]} />);
    expect(screen.getByText(/Chưa có tọa độ GPS nào/i)).toBeInTheDocument();
    expect(screen.queryByTestId('leaflet-marker')).not.toBeInTheDocument();
  });

  it('renders marker, accuracy circle, and real/simulated badge when location exists', () => {
    render(<GpsMap deviceName="Ông Nội" latestLocation={sampleLoc} historyRecords={[sampleLoc]} />);
    expect(screen.getByTestId('leaflet-marker')).toHaveAttribute('data-lat', '21.0285');
    expect(screen.getByTestId('leaflet-accuracy-circle')).toHaveAttribute('data-radius', '12.5');
    expect(screen.getByText(/Dữ liệu Thật/i)).toBeInTheDocument();
  });

  it('displays Simulation Mode badge for simulated data', () => {
    render(
      <GpsMap
        deviceName="Sim Device"
        isSimulated
        latestLocation={{ ...sampleLoc, source: 'simulated', is_simulated: true }}
      />
    );
    expect(screen.getByText(/Dữ liệu Mô phỏng/i)).toBeInTheDocument();
  });
});

describe('SimulationLocationProvider', () => {
  it('generates reproducible coordinates with the same seed and supports outlier injection', () => {
    const p1 = new SimulationLocationProvider(42);
    const p2 = new SimulationLocationProvider(42);
    const a = p1.nextPoint({ mode: 'walking', speedMultiplier: 1, noiseMeters: 5 });
    const b = p2.nextPoint({ mode: 'walking', speedMultiplier: 1, noiseMeters: 5 });
    expect(a.latitude).toBe(b.latitude);
    expect(a.longitude).toBe(b.longitude);

    const normal = p1.nextPoint({ mode: 'walking', speedMultiplier: 1, noiseMeters: 5 });
    const spike = p2.nextPoint({ mode: 'walking', speedMultiplier: 1, noiseMeters: 5, injectOutlier: true });
    expect(Math.abs(spike.latitude - normal.latitude)).toBeGreaterThan(0.03);
  });
});

describe('TrackerPage Geolocation Lifecycle', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('gps_device_paired_id', 'dev-paired-1');
    localStorage.setItem('gps_device_sender_token', 'fake-device-token');
    vi.restoreAllMocks();
  });

  it('starts watchPosition and clears watch on stop', async () => {
    const watchMock = vi.fn().mockReturnValue(77);
    const clearMock = vi.fn();
    Object.defineProperty(navigator, 'geolocation', {
      configurable: true,
      value: {
        watchPosition: watchMock,
        clearWatch: clearMock,
        getCurrentPosition: vi.fn(),
      },
    });
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ id: 'sess-1', device_id: 'dev-paired-1', status: 'ACTIVE' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    );

    render(
      <AuthProvider>
        <MemoryRouter>
          <TrackerPage />
        </MemoryRouter>
      </AuthProvider>
    );

    // Must check consent checkbox first
    const consent = screen.getByRole('checkbox', { name: /Tôi đồng ý chủ động chia sẻ vị trí/i });
    fireEvent.click(consent);

    const startBtn = screen.getByRole('button', { name: /Bắt đầu chia sẻ vị trí/i });
    fireEvent.click(startBtn);

    await waitFor(() => {
      expect(watchMock).toHaveBeenCalledTimes(1);
    });
    expect(screen.getByText(/ĐANG CHIA SẺ VỊ TRÍ/i)).toBeInTheDocument();

    const stopBtn = screen.getByRole('button', { name: /Dừng chia sẻ vị trí/i });
    fireEvent.click(stopBtn);

    await waitFor(() => {
      expect(clearMock).toHaveBeenCalledWith(77);
    });
  });

  it('handles Geolocation PERMISSION_DENIED error gracefully', async () => {
    const watchMock = vi.fn((_ok, errCb) => {
      errCb({ code: 1, PERMISSION_DENIED: 1, POSITION_UNAVAILABLE: 2, TIMEOUT: 3, message: 'Denied' });
      return 88;
    });
    Object.defineProperty(navigator, 'geolocation', {
      configurable: true,
      value: {
        watchPosition: watchMock,
        clearWatch: vi.fn(),
        getCurrentPosition: vi.fn(),
      },
    });
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ id: 'sess-2', device_id: 'dev-paired-1', status: 'ACTIVE' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    );

    render(
      <AuthProvider>
        <MemoryRouter>
          <TrackerPage />
        </MemoryRouter>
      </AuthProvider>
    );

    fireEvent.click(screen.getByRole('checkbox', { name: /Tôi đồng ý chủ động chia sẻ vị trí/i }));
    fireEvent.click(screen.getByRole('button', { name: /Bắt đầu chia sẻ vị trí/i }));

    await waitFor(() => {
      expect(screen.getByText(/PERMISSION_DENIED/i)).toBeInTheDocument();
    });
  });

  it('handles Geolocation TIMEOUT error gracefully', async () => {
    const watchMock = vi.fn((_ok, errCb) => {
      errCb({ code: 3, PERMISSION_DENIED: 1, POSITION_UNAVAILABLE: 2, TIMEOUT: 3, message: 'Timeout' });
      return 99;
    });
    Object.defineProperty(navigator, 'geolocation', {
      configurable: true,
      value: {
        watchPosition: watchMock,
        clearWatch: vi.fn(),
        getCurrentPosition: vi.fn(),
      },
    });
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ id: 'sess-3', device_id: 'dev-paired-1', status: 'ACTIVE' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    );

    render(
      <AuthProvider>
        <MemoryRouter>
          <TrackerPage />
        </MemoryRouter>
      </AuthProvider>
    );

    fireEvent.click(screen.getByRole('checkbox', { name: /Tôi đồng ý chủ động chia sẻ vị trí/i }));
    fireEvent.click(screen.getByRole('button', { name: /Bắt đầu chia sẻ vị trí/i }));

    await waitFor(() => {
      expect(screen.getByText(/TIMEOUT/i)).toBeInTheDocument();
    });
  });
});

describe('Formatting & Quality helpers', () => {
  it('formats distance and classifies quality & stale status labels in Vietnamese', () => {
    expect(formatDistance(450)).toBe('450.0 m');
    expect(formatDistance(1520)).toBe('1.52 km');
    expect(getQualityLabel('EXCELLENT').label).toContain('Rất tốt');
    expect(getQualityLabel('VERY_POOR').label).toContain('Rất kém');
    expect(getLocationStatusLabel('STALE').label).toBe('Vị trí cũ');
  });
});

describe('AnalysisLabPage (Phase 2)', () => {
  it('prompts login when unauthenticated', () => {
    localStorage.clear();
    render(
      <AuthProvider>
        <MemoryRouter>
          <AnalysisLabPage />
        </MemoryRouter>
      </AuthProvider>
    );
    expect(screen.getByText(/GPS Analysis Lab/i)).toBeInTheDocument();
  });
});
