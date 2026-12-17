// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Theme before first paint: saved choice, else the OS preference, else dark. A file, not an
// inline script, so the deployed playground's CSP can forbid inline scripts.
(function () {
  var t = null;
  try { t = localStorage.getItem('nw-theme'); } catch (e) {}
  if (t !== 'light' && t !== 'dark') {
    t = window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark';
  }
  document.documentElement.setAttribute('data-theme', t);
})();
