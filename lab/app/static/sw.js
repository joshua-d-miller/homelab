// SPDX-License-Identifier: AGPL-3.0-or-later
// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
//
//   sw.js
//
//   Version:   1.0.0
//   Author:    Joshua Miller
//   Created:   2026-12-28
//   Updated:   2026-12-28
//
//   Purpose:   Shows alerts from this page, also while the page is closed.
//              Tapping one opens the page.
//
//   CHANGELOG
//   | Version | Date       | Author        | Description                     |
//   |---------|------------|---------------|---------------------------------|
//   | 1.0.0   | 2026-12-28 | Joshua Miller | First version.                  |
//
// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
addEventListener('push', e => {
  const m = e.data.json();
  e.waitUntil(registration.showNotification(m.title, { body: m.message, icon: '/icon.png' }));
});
addEventListener('notificationclick', e => {
  e.notification.close();
  e.waitUntil(clients.matchAll({ type: 'window' }).then(all => (all[0] ? all[0].focus() : clients.openWindow('/'))));
});
