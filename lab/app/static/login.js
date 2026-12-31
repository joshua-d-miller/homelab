// SPDX-License-Identifier: AGPL-3.0-or-later
// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
//
//   login.js
//
//   Version:   1.0.0
//   Author:    Joshua Miller
//   Created:   2026-12-26
//   Updated:   2026-12-27
//
//   Purpose:   The sign-in form.
//
//   CHANGELOG
//   | Version | Date       | Author        | Description                     |
//   |---------|------------|---------------|---------------------------------|
//   | 1.0.0   | 2026-12-26 | Joshua Miller | First version.                  |
//
// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
document.querySelector('input:not([hidden])').focus();
document.getElementById('login').addEventListener('submit', async event => {
  event.preventDefault();
  const message = document.getElementById('message');
  const box = document.getElementById('password');
  message.textContent = '';
  try {
    const r = await fetch('/api/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: document.getElementById('name').value, password: box.value })
    });
    if (r.ok) return location.reload();
    message.textContent = (await r.json()).error;
  } catch {
    message.textContent = 'The page could not be reached.';
  }
  box.select();
});
