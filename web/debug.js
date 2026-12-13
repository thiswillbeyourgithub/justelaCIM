// Debug mode: `?debug=1` loads the eruda on-screen console (desktop and mobile).
//
// Without the flag this returns at once, so visitors never download a debug console;
// real failures still reach everyone through the red banners (error-banner.js). eruda
// is vendored same-origin (vendor/eruda/eruda.js, see vendor/VERSIONS.md) so no
// third-party script is pulled, and this loader is a file rather than an inline script
// so script-src stays 'self'. eruda injects <style> tags and a data: icon font, so
// docker/Caddyfile relaxes style-src and font-src for ?debug=1 responses only.
//
// The entry button is pinned to the top-right corner (eruda's panel covers the bottom
// on a phone) and re-pinned on resize, because eruda's own resize handler puts it back.
//
// Adapted from justelesRCP/src/debug.js. Written by Claude Code (Opus 5.5).

(function () {
  "use strict";
  try {
    if (new URLSearchParams(location.search).get("debug") !== "1") return;
  } catch (e) { return; }
  var s = document.createElement("script");
  s.src = "/vendor/eruda/eruda.js";
  s.onload = function () {
    if (!window.eruda) return;
    window.eruda.init();
    var topRight = function () { window.eruda.position({ x: window.innerWidth - 50, y: 10 }); };
    topRight();
    window.addEventListener("resize", topRight);
  };
  document.head.appendChild(s);
})();
