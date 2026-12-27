// SPDX-License-Identifier: AGPL-3.0-or-later
// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
//
//   theme.js
//
//   Version:   1.0.0
//   Author:    Joshua Miller
//   Created:   2026-12-26
//   Updated:   2026-12-27
//
//   Purpose:   Light or dark, on every page and before anything is drawn.
//
//   CHANGELOG
//   | Version | Date       | Author        | Description                     |
//   |---------|------------|---------------|---------------------------------|
//   | 1.0.0   | 2026-12-26 | Joshua Miller | First version.                  |
//
// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
'use strict';

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------------ //
// | useTheme | //
// ------------ //
// Light or dark as chosen on this device, before anything is drawn. No choice
// means the device decides.
function useTheme() {
  let chosen = '';
  try {
    chosen = localStorage.getItem('theme');
  } catch {
    /* storage is off */
  }
  if (chosen === 'light' || chosen === 'dark') document.documentElement.dataset.theme = chosen;
  else delete document.documentElement.dataset.theme;
}
useTheme();
addEventListener('storage', useTheme); // the network map and other open tabs follow along
