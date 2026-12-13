// Optional cookieless audience measurement by a self-hosted umami.
//
// The config comes from window.__APP_CONFIG__ (/app-config.js, rendered by
// docker/entrypoint.sh from ANALYTICS_URL, ANALYTICS_WEBSITE_ID, ANALYTICS_SRI and
// ANALYTICS_DNT). ANALYTICS_URL is the URL of umami's tracker script itself. Without
// both URL and website id (local run, or measurement switched off) nothing loads and
// nothing is sent. The CSP (docker/Caddyfile) allows the tracker's origin only when
// the entrypoint was given one.
//
// window.trackEvent(name, data) is the one way the rest of the site reports an event
// ("search", "copy", "star"...): a no-op until umami has loaded, and never throws.
// A capture-phase click listener also records which button or link was used, labelled
// by data-track, else aria-label, else id, else its text, so no call site needs wiring.
//
// Adapted from neurarium/public/js/app-init.js. Written by Claude Code (Opus 5.5).

/** A config value counts only if it is a non-empty string that is not a "{{...}}" placeholder. */
export function isSet(value) {
  return typeof value === "string" && value.trim().length > 0 && !value.startsWith("{{");
}

/** umami's data-do-not-track: "true" (respect the browser's DNT) unless explicitly "false". */
export function resolveDnt(value) {
  return typeof value === "string" && value.trim().toLowerCase() === "false" ? "false" : "true";
}

export function initAnalytics(cfg = window.__APP_CONFIG__ || {}) {
  window.trackEvent = function trackEvent(name, data) {
    try {
      if (window.umami && typeof window.umami.track === "function") window.umami.track(name, data);
    } catch { /* measurement is best-effort, it never breaks the page */ }
  };
  if (!isSet(cfg.url) || !isSet(cfg.websiteId)) return;

  const script = document.createElement("script");
  script.defer = true;
  script.src = cfg.url;
  script.setAttribute("data-website-id", cfg.websiteId);
  script.setAttribute("data-do-not-track", resolveDnt(cfg.dnt));
  if (isSet(cfg.sri)) {
    script.integrity = cfg.sri;
    script.crossOrigin = "anonymous";
  }
  document.head.append(script);

  document.addEventListener("click", (ev) => {
    const node = ev.target.closest?.("[data-track], button, a[href]");
    if (!node) return;
    const label = (node.getAttribute("data-track") || node.getAttribute("aria-label") || node.id
      || (node.textContent || "").trim()).slice(0, 60);
    if (label) window.trackEvent("click", { target: label });
  }, { capture: true });
}
