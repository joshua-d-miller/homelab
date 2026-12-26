"use strict";
// Light or dark as chosen on this device, before anything is drawn. No choice means the device decides.
function useTheme() {
  let chosen = "";
  try { chosen = localStorage.getItem("theme"); } catch { /* storage is off */ }
  if (chosen === "light" || chosen === "dark") document.documentElement.dataset.theme = chosen; else delete document.documentElement.dataset.theme;
}
useTheme();
addEventListener("storage", useTheme);  // the network map and other open tabs follow along
