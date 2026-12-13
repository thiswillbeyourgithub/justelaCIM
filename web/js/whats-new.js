// The "What's new / Nouveautés" popup.
//
// The notes are written per release in docs/changelog/<version>/changelog.md and
// compiled by scripts/build_site.py (lib/changelog.py) into /changelog.json:
// {releases: [{version, date, sections: [{key, items: [{en, fr}]}]}]}, newest first.
// This module only decides WHEN to show them, and renders them.
//
// Auto-open: localStorage cim_seen_version holds the last version this browser was
// shown. When the running version (window.__APP_VERSION__) is newer, the popup opens
// with every release since, and the new version is stored. A first-time visitor sees
// nothing (there is no "since"; the guided tour greets them instead): the version is
// stored silently. Never while the tour is on screen.
// Manual: any [data-changelog] element (footer) opens it with every release.
//
// Both languages are rendered (span pairs), so a language switch needs no re-render.
//
// Written by Claude Code (Opus 5.5).

import { biNode, el, tNode } from "./i18n.js";
import { openPopup } from "./popup.js";
import { load, save } from "./store.js";

const SEEN_KEY = "cim_seen_version";

/** Compare two "X.Y.Z" versions numerically ("0.9.0" < "0.10.0"): -1, 0 or 1. */
export function cmpVersion(a, b) {
  const x = String(a).split("."), y = String(b).split(".");
  for (let i = 0; i < 3; i++) {
    const d = (parseInt(x[i], 10) || 0) - (parseInt(y[i], 10) || 0);
    if (d) return d < 0 ? -1 : 1;
  }
  return 0;
}

/**
 * What the auto-open should do for a visitor whose stored version is `seen`.
 * @returns {"silent"|"open"|"none"} silent: first visit, store only; open: show since `seen`.
 */
export function autoAction(seen, current) {
  if (!current) return "none";
  if (!seen) return "silent";
  return cmpVersion(current, seen) > 0 ? "open" : "none";
}

let cache = null;
async function fetchNotes() {
  if (!cache) {
    cache = fetch("/changelog.json", { cache: "no-cache" }).then((res) => {
      if (!res.ok) throw new Error(`/changelog.json: HTTP ${res.status}`);
      return res.json();
    });
    cache.catch(() => { cache = null; }); // a failed fetch may be retried by the next click
  }
  return cache;
}

function renderRelease(rel) {
  const box = el("section", "changelog-release");
  const h = el("h3", null, rel.version);
  h.append(el("span", "muted", rel.date));
  box.append(h);
  for (const sec of rel.sections || []) {
    const h4 = el("h4");
    h4.append(tNode(`cl_${sec.key}`));
    const ul = el("ul");
    for (const item of sec.items || []) {
      const li = el("li");
      li.append(biNode(item));
      ul.append(li);
    }
    box.append(h4, ul);
  }
  return box;
}

/** Fill `body` with the releases newer than `since` (all when null), plus "show all". */
function fill(body, releases, since) {
  body.textContent = "";
  const shown = releases.filter((r) => !since || cmpVersion(r.version, since) > 0);
  body.append(...shown.map(renderRelease));
  if (shown.length < releases.length) {
    const more = el("button", "link-btn more");
    more.type = "button";
    more.append(tNode("show_all"));
    more.addEventListener("click", () => fill(body, releases, null));
    body.append(more);
  }
}

export async function showWhatsNew(since = null) {
  try {
    const data = await fetchNotes();
    const { body } = openPopup("whats_new", "changelog");
    fill(body, data.releases || [], since);
    window.trackEvent?.("whats-new", { since: since || "all" });
  } catch (err) {
    window.showErrorBanner?.(String(err.message || err));
  }
}

export function initWhatsNew() {
  document.addEventListener("click", (ev) => {
    if (ev.target.closest?.("[data-changelog]")) showWhatsNew(null);
  });
  const current = window.__APP_VERSION__;
  const seen = load(SEEN_KEY, null);
  const action = autoAction(seen, current);
  if (action === "none" || window.__TOUR_ACTIVE__ || new URLSearchParams(location.search).has("tour")) return;
  save(SEEN_KEY, current);
  if (action === "open") showWhatsNew(seen);
}
