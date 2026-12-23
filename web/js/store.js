// Everything the site remembers, all in this browser's localStorage, never sent.
//
// Keys (all prefixed cim_): theme and lang are handled by theme.js; here:
//   cim_favs     [{v, key, slug, code, title: {fr, en}}], newest first, at most MAX_FAVS
//   cim_history  [{q, v}], newest first, deduplicated, at most MAX_HISTORY
//   cim_grouped  boolean, landing results nested by category (search.js), default true
//   cim_title_only boolean, search matches titles only, ignoring synonyms/inclusions (search.js), default false
//   cim_seen_version, cim_tour_seen, cim_shortcuts, cim_dev_dismissed: small flags
// Storage may throw (private mode, quota): reads then fall back and writes are lost,
// the site keeps working. A "cim:store" event on document announces a change, so the
// landing page lists stay in step with a star clicked elsewhere on the page.
//
// Written by Claude Code (Opus 5.5).

export const MAX_FAVS = 200;
export const MAX_HISTORY = 12;

export function load(key, fallback) {
  try {
    const raw = localStorage.getItem(key);
    return raw == null ? fallback : JSON.parse(raw);
  } catch {
    return fallback;
  }
}

export function save(key, value) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch { /* private mode or full: not remembered */ }
  document.dispatchEvent(new CustomEvent("cim:store", { detail: { key } }));
}

export const favourites = () => load("cim_favs", []);

export function isFavourite(v, key) {
  return favourites().some((f) => f.v === v && f.key === key);
}

/** Add or remove a favourite; returns true when it is now starred. */
export function toggleFavourite(fav) {
  const list = favourites();
  const i = list.findIndex((f) => f.v === fav.v && f.key === fav.key);
  if (i >= 0) {
    list.splice(i, 1);
    save("cim_favs", list);
    return false;
  }
  save("cim_favs", [fav, ...list].slice(0, MAX_FAVS));
  return true;
}

export const history = () => load("cim_history", []);

/** Remember a search (accent- and case-insensitive dedup keeps the newest wording). */
export function pushHistory(q, v) {
  const norm = (s) => s.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase().trim();
  const list = history().filter((h) => !(h.v === v && norm(h.q) === norm(q)));
  save("cim_history", [{ q, v }, ...list].slice(0, MAX_HISTORY));
}

export const clearHistory = () => save("cim_history", []);
