import { WsEventEnvelope } from '../types/gps';
import { api } from './api';

export type WsConnectionState = 'disconnected' | 'connecting' | 'connected' | 'reconnecting' | 'error';

interface WsClientOptions {
  deviceId: string;
  onEvent: (event: WsEventEnvelope) => void;
  onStateChange: (state: WsConnectionState) => void;
  onResyncNeeded: () => void;
}

export class GpsWebSocketClient {
  private ws: WebSocket | null = null;
  private options: WsClientOptions;
  private shouldReconnect = false;
  private reconnectAttempt = 0;
  private reconnectTimer: number | null = null;
  private pingTimer: number | null = null;
  private hasConnectedOnce = false;

  constructor(options: WsClientOptions) {
    this.options = options;
  }

  async connect(): Promise<void> {
    // Guard against duplicate WebSocket connections
    if (this.ws && (this.ws.readyState === WebSocket.OPEN || this.ws.readyState === WebSocket.CONNECTING)) {
      return;
    }

    this.shouldReconnect = true;
    this.options.onStateChange(this.hasConnectedOnce ? 'reconnecting' : 'connecting');

    try {
      // Obtain short-lived single-use ticket (never put long-lived JWT in WS URL)
      const ticketRes = await api.getWsTicket(this.options.deviceId);
      if (!this.shouldReconnect) return;

      const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      const wsBase = import.meta.env.VITE_WS_BASE_URL || '/ws/v1';
      const url = `${protocol}//${window.location.host}${wsBase}/gps/${this.options.deviceId}?ticket=${encodeURIComponent(ticketRes.ticket)}`;

      const ws = new WebSocket(url);
      this.ws = ws;

      ws.onopen = () => {
        const wasReconnect = this.hasConnectedOnce;
        this.hasConnectedOnce = true;
        this.reconnectAttempt = 0;
        this.options.onStateChange('connected');
        this.startPing();
        // On reconnect, resynchronize latest position via REST API
        if (wasReconnect) {
          this.options.onResyncNeeded();
        }
      };

      ws.onmessage = (ev) => {
        if (ev.data === 'pong') return;
        try {
          const parsed = JSON.parse(ev.data) as WsEventEnvelope;
          this.options.onEvent(parsed);
        } catch {
          // ignore malformed frames
        }
      };

      ws.onerror = () => {
        this.options.onStateChange('error');
      };

      ws.onclose = () => {
        this.stopPing();
        this.ws = null;
        if (this.shouldReconnect) {
          this.scheduleReconnect();
        } else {
          this.options.onStateChange('disconnected');
        }
      };
    } catch {
      if (this.shouldReconnect) {
        this.scheduleReconnect();
      } else {
        this.options.onStateChange('error');
      }
    }
  }

  private startPing(): void {
    this.stopPing();
    this.pingTimer = window.setInterval(() => {
      if (this.ws && this.ws.readyState === WebSocket.OPEN) {
        this.ws.send('ping');
      }
    }, 25000);
  }

  private stopPing(): void {
    if (this.pingTimer !== null) {
      window.clearInterval(this.pingTimer);
      this.pingTimer = null;
    }
  }

  private scheduleReconnect(): void {
    if (this.reconnectTimer !== null) return;
    this.options.onStateChange('reconnecting');
    // Exponential backoff: 1s, 2s, 4s, 8s, max 30s
    const delayMs = Math.min(30000, 1000 * Math.pow(2, this.reconnectAttempt));
    this.reconnectAttempt += 1;
    this.reconnectTimer = window.setTimeout(() => {
      this.reconnectTimer = null;
      if (this.shouldReconnect) {
        void this.connect();
      }
    }, delayMs);
  }

  disconnect(): void {
    this.shouldReconnect = false;
    this.stopPing();
    if (this.reconnectTimer !== null) {
      window.clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    if (this.ws) {
      this.ws.close(1000, 'Client disconnect');
      this.ws = null;
    }
    this.options.onStateChange('disconnected');
  }
}
