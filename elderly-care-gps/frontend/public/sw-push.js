/* Elderly Care GPS — Free VAPID Web Push Service Worker (Phase 4.2A) */
self.addEventListener('push', (event) => {
  let data = {
    title: 'ElderlyCare GPS — Cảnh báo mới',
    message: 'Có sự kiện an toàn mới cần kiểm tra.',
    url: '/alerts',
    event_id: 'elderly-care-alert',
    severity: 'INFO',
  };
  try {
    if (event.data) {
      data = Object.assign(data, event.data.json());
    }
  } catch {
    if (event.data) {
      data.message = event.data.text();
    }
  }

  const options = {
    body: data.message,
    tag: data.event_id || 'elderly-care-alert',
    renotify: false,
    requireInteraction: data.severity === 'WARNING' || data.severity === 'CRITICAL',
    data: { url: data.url || '/alerts', alert_id: data.alert_id || null },
  };

  event.waitUntil(self.registration.showNotification(data.title, options));
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const targetUrl = (event.notification.data && event.notification.data.url) || '/alerts';
  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((clientsArr) => {
      for (const client of clientsArr) {
        if ('focus' in client) {
          client.navigate(targetUrl);
          return client.focus();
        }
      }
      if (self.clients.openWindow) {
        return self.clients.openWindow(targetUrl);
      }
      return undefined;
    })
  );
});
