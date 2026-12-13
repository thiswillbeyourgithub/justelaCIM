// "Prototype under development" banner, shown only when the container runs with DEV=1.
//
// docker/entrypoint.sh puts DEV and STARTED_AT (epoch seconds of the container start)
// into /app-config.js. Shown only on an exact "1", so an empty value, "0" or a local
// "{{DEV}}" placeholder keeps the site looking normal. It says how long ago the server
// restarted ("restarted 3 h ago"), so a tester knows whether a fix is live.
//
// Clicking it dismisses it on this device until the next restart: the dismissal is
// stored as the STARTED_AT it was dismissed under (localStorage cim_dev_dismissed), so
// a new deploy, with a new STARTED_AT, brings it back. It also retires itself
// MAX_AGE_S after the restart: a deploy nobody touched for days is not news.
//
// Same behaviour as justelesRCP/src/dev-banner.js. Written by Claude Code (Opus 5.5).

import { el, tNode } from "./i18n.js";
import { load, save } from "./store.js";

const DISMISS_KEY = "cim_dev_dismissed";
export const MAX_AGE_S = 5 * 24 * 3600;

/** Hours since `startedAt` (epoch seconds) at `nowMs`, or null without a valid stamp. */
export function hoursSince(startedAt, nowMs) {
  const s = Number(startedAt);
  if (!Number.isFinite(s) || s <= 0) return null;
  return Math.max(0, Math.round((nowMs / 1000 - s) / 3600));
}

/** Whether the banner shows for config `cfg`, a stored dismissal and the time now. */
export function shouldShow(cfg, dismissed, nowMs) {
  if (!cfg || cfg.dev !== "1") return false;
  const s = Number(cfg.startedAt);
  const stamped = Number.isFinite(s) && s > 0;
  if (stamped && nowMs / 1000 - s > MAX_AGE_S) return false;
  return !(stamped && dismissed === String(s));
}

export function initDevBanner(cfg = window.__APP_CONFIG__ || {}) {
  if (!shouldShow(cfg, load(DISMISS_KEY, null), Date.now())) return;
  const banner = el("div", "dev-banner");
  banner.setAttribute("role", "status");
  const text = el("span");
  text.append(tNode("dev_notice"));
  const hours = hoursSince(cfg.startedAt, Date.now());
  if (hours != null) {
    text.append(" ");
    text.append(tNode("dev_restarted", { n: hours }));
  }
  const close = el("button", "banner-close", "×");
  close.type = "button";
  close.setAttribute("data-i18n-aria-label", "close");
  banner.append(text, close);
  banner.addEventListener("click", () => {
    if (Number(cfg.startedAt) > 0) save(DISMISS_KEY, String(Number(cfg.startedAt)));
    banner.remove();
  });
  document.body.prepend(banner);
}
