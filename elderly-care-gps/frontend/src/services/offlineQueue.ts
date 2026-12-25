import { LocationIngestPayload } from '../types/gps';

const DB_NAME = 'elderly_care_gps_offline_db';
const DB_VERSION = 1;
const STORE_NAME = 'pending_locations';
const MAX_QUEUE_SIZE = 500;
const MAX_RETENTION_MS = 24 * 60 * 60 * 1000; // 24 hours
const MAX_RETRIES = 10;

export interface QueuedLocation {
  event_id: string;
  payload: LocationIngestPayload;
  queued_at: number;
  retries: number;
}

function openDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    if (typeof indexedDB === 'undefined') {
      reject(new Error('IndexedDB không khả dụng trên trình duyệt này.'));
      return;
    }
    const req = indexedDB.open(DB_NAME, DB_VERSION);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(STORE_NAME)) {
        const store = db.createObjectStore(STORE_NAME, { keyPath: 'event_id' });
        store.createIndex('queued_at', 'queued_at', { unique: false });
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error || new Error('Không thể mở IndexedDB.'));
  });
}

// Fallback memory queue for test environments without IndexedDB
let memoryFallback: QueuedLocation[] = [];

export const offlineQueue = {
  async enqueue(payload: LocationIngestPayload): Promise<number> {
    const entry: QueuedLocation = {
      event_id: payload.event_id,
      payload,
      queued_at: Date.now(),
      retries: 0,
    };

    if (typeof indexedDB === 'undefined') {
      if (!memoryFallback.some((x) => x.event_id === entry.event_id)) {
        memoryFallback.push(entry);
        if (memoryFallback.length > MAX_QUEUE_SIZE) {
          memoryFallback = memoryFallback.slice(-MAX_QUEUE_SIZE);
        }
      }
      return memoryFallback.length;
    }

    const db = await openDb();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, 'readwrite');
      const store = tx.objectStore(STORE_NAME);
      store.put(entry);

      const getAllReq = store.getAll();
      getAllReq.onsuccess = () => {
        const items: QueuedLocation[] = getAllReq.result || [];
        const now = Date.now();
        // Prune expired or overflow items
        const sorted = items.sort((a, b) => a.queued_at - b.queued_at);
        let remaining = sorted.length;
        for (const item of sorted) {
          if (now - item.queued_at > MAX_RETENTION_MS || remaining > MAX_QUEUE_SIZE) {
            store.delete(item.event_id);
            remaining -= 1;
          }
        }
        resolve(Math.max(0, remaining));
      };
      tx.onerror = () => reject(tx.error);
    });
  },

  async listForDevice(deviceId: string): Promise<QueuedLocation[]> {
    if (typeof indexedDB === 'undefined') {
      return memoryFallback.filter((x) => x.payload.device_id === deviceId);
    }
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, 'readonly');
      const req = tx.objectStore(STORE_NAME).getAll();
      req.onsuccess = () => {
        const now = Date.now();
        const items: QueuedLocation[] = (req.result || []).filter(
          (x: QueuedLocation) =>
            x.payload.device_id === deviceId &&
            now - x.queued_at <= MAX_RETENTION_MS &&
            x.retries < MAX_RETRIES
        );
        items.sort((a, b) => a.queued_at - b.queued_at);
        resolve(items);
      };
      req.onerror = () => reject(req.error);
    });
  },

  async countForDevice(deviceId: string): Promise<number> {
    const items = await this.listForDevice(deviceId);
    return items.length;
  },

  async removeByEventIds(eventIds: string[]): Promise<void> {
    if (!eventIds.length) return;
    if (typeof indexedDB === 'undefined') {
      const set = new Set(eventIds);
      memoryFallback = memoryFallback.filter((x) => !set.has(x.event_id));
      return;
    }
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, 'readwrite');
      const store = tx.objectStore(STORE_NAME);
      for (const id of eventIds) {
        store.delete(id);
      }
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error);
    });
  },

  async incrementRetries(eventIds: string[]): Promise<void> {
    if (!eventIds.length || typeof indexedDB === 'undefined') return;
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, 'readwrite');
      const store = tx.objectStore(STORE_NAME);
      for (const id of eventIds) {
        const req = store.get(id);
        req.onsuccess = () => {
          const item: QueuedLocation | undefined = req.result;
          if (item) {
            item.retries += 1;
            if (item.retries >= MAX_RETRIES) store.delete(id);
            else store.put(item);
          }
        };
      }
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error);
    });
  },

  async clearForDevice(deviceId: string): Promise<void> {
    const items = await this.listForDevice(deviceId);
    await this.removeByEventIds(items.map((i) => i.event_id));
  },
};
