// Runtime configuration: umami audience measurement and the DEV banner.
//
// In production this file is NOT served: docker/entrypoint.sh renders a fresh
// /app-config.js from docker/.env at container start (ANALYTICS_URL,
// ANALYTICS_WEBSITE_ID, ANALYTICS_SRI, ANALYTICS_DNT, DEV, the start time and the
// source link) and Caddy serves that one instead. This copy is the local fallback
// (scripts/dev_server.py, a plain file server): every value is a "{{...}}"
// placeholder, which web/js/app-init.js and web/js/dev-banner.js read as "unset",
// so a local run loads no tracker and shows no banner.
//
// Named generically (not "analytics.js") because blockers and filtering proxies
// 404 such paths, which would break the page's script order.
window.__APP_CONFIG__ = {
  url: "{{ANALYTICS_URL}}",
  websiteId: "{{ANALYTICS_WEBSITE_ID}}",
  sri: "{{ANALYTICS_SRI}}",
  dnt: "{{ANALYTICS_DNT}}",
  dev: "{{DEV}}",
  startedAt: "{{STARTED_AT}}",
  sourceUrl: "{{SOURCE_URL}}",
};
