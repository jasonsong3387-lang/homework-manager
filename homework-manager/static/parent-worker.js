self.addEventListener('push', event => {
    let message = {};
    try { message = event.data.json(); } catch {}
    event.waitUntil(self.registration.showNotification(message.title || '스스로 숲 · 새 요청', {
        body: message.body || '엄빠 모드에서 새 요청을 확인해 주세요.',
        icon: '/island-assets/parent-icon.png',
        tag: 'family-requests',
        renotify: true
    }));
});

self.addEventListener('notificationclick', event => {
    event.notification.close();
    const target = new URL('/?parent=requests', self.location.origin).href;
    event.waitUntil((async () => {
        const windows = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
        const app = windows.find(client => new URL(client.url).pathname === '/');
        if (app) {
            const opened = await app.navigate(target).catch(() => null);
            if (opened) return opened.focus();
        }
        return self.clients.openWindow(target);
    })());
});
