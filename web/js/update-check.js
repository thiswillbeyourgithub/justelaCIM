// Reload onto the latest deploy when the page on screen is an older build.
//
// Pages are served with Cache-Control: no-cache, so a fresh load is always current. A
// stale build reaches the screen only when the browser brings back a tab it kept
// (back/forward cache, a phone's frozen tab, the installed app brought to the front)
// without loading anything. So on load, when the tab becomes visible again, when it
// comes back from the back/forward cache and when the connection returns, this
// fetches /version.js past every cache and reloads if it names another version.
// Offline the fetch fails and the page keeps running.
//
// A reload keeps the view, since it lives in the URL. sessionStorage cim_update_tried
// remembers the last attempt as {version, at}, so a server that keeps answering a
// version this tab cannot load never loops: the same version is retried only after
// RETRY_MS, or at once when the connection comes back. Never reloads while the
// guided tour is on screen (window.__TOUR_ACTIVE__); a later check picks it up.
//
// Adapted from justelesRCP/src/update-check.js. Written by Claude Code (Opus 5.5).

const TRIED_KEY = "cim_update_tried";
const MIN_INTERVAL_MS = 30_000;
export const RETRY_MS = 10 * 60_000;

/** The version a /version.js body declares, or null. */
export function extractVersion(text) {
  const m = /__APP_VERSION__\s*=\s*["']([^"']+)["']/.exec(text || "");
  return m ? m[1] : null;
}

/** Whether a tab running `local` should reload for `remote`, given the last attempt
 * `tried` ({version, at} or null). `force` (connection back) skips the RETRY_MS wait. */
export function shouldReload(local, remote, tried, now, force) {
  if (!local || !remote || remote === local) return false;
  if (!tried || tried.version !== remote) return true;
  return force || now - tried.at >= RETRY_MS;
}

function readTried() {
  try {
    const v = JSON.parse(sessionStorage.getItem(TRIED_KEY));
    if (v && typeof v.version === "string") return { version: v.version, at: Number(v.at) || 0 };
  } catch { /* storage blocked or garbage */ }
  return null;
}

let last = 0;
async function check(force) {
  const local = window.__APP_VERSION__;
  const now = Date.now();
  if (!local || (!force && now - last < MIN_INTERVAL_MS)) return;
  last = now;
  let remote;
  try {
    const res = await fetch("/version.js", { cache: "no-store" });
    remote = res.ok ? extractVersion(await res.text()) : null;
  } catch {
    return; // offline: keep the page as it is
  }
  if (!shouldReload(local, remote, readTried(), Date.now(), force) || window.__TOUR_ACTIVE__) return;
  try {
    sessionStorage.setItem(TRIED_KEY, JSON.stringify({ version: remote, at: Date.now() }));
  } catch { /* storage blocked */ }
  location.reload();
}

export function initUpdateCheck() {
  check(false);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") check(false);
  });
  window.addEventListener("pageshow", (e) => { if (e.persisted) { last = 0; check(false); } });
  window.addEventListener("online", () => check(true));
}
