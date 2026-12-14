// The landing page: live semantic search, favourites, history and examples.
//
// State lives in the URL (?q=...&v=cim10) so a search is a shareable link. The
// default classification follows the language (defaultV: CIM-10 in French, the one
// French coders use, CIM-11 in English), so v is written whenever there is a query,
// and a shared link shows the same classification whatever the reader's language;
// without a query, v is written only when it differs from the language default, so
// the bare landing page stays "/" and its picker follows a language switch. Typing
// updates the URL in place (replaceState); a submitted search, an example or a
// history entry adds a history step (pushState), and Back replays the previous search.
//
// Each query goes to /api/search (server/search.py) after a short pause in typing
// (DEBOUNCE_MS), the previous request aborted, so a fast typist sends one query, not
// one per key. Answers: 503 means the shared encoder is busy, retried once after its
// Retry-After; anything else that is not 200 shows a plain "unavailable" line.
//
// Every result explains itself under its title: "exact code", or the row that
// matched when it is not the title (a synonym, a definition), or for an exclusion
// redirection "to tell apart from F32 ..." with a link to the code that excludes it.
// Results, favourites and history are built with textContent only (no innerHTML),
// titles as span pairs (i18n.biNode) so a language switch needs no re-render.
//
// The searches remembered (store.js history) are the deliberate ones: a submit, an
// example, a history entry, or a result opened. Nothing leaves the browser except the
// query itself, sent to our own /api/search (see the About page).
//
// Written by Claude Code (Opus 5.5).

import { biNode, el, lang, onLang, t, tNode } from "./i18n.js";
import { paintStars } from "./page-actions.js";
import { clearHistory, favourites, history, pushHistory } from "./store.js";

export const VERSIONS = ["cim11", "cim10"];
/** The classification of the API and of an English visitor; see defaultV. */
export const DEFAULT_V = "cim11";

/** The classification shown when the URL names none: CIM-10 in French, else DEFAULT_V. */
export const defaultV = (language) => (language === "fr" ? "cim10" : DEFAULT_V);
const DEBOUNCE_MS = 350;
const N_RESULTS = 20;

/** {q, v} from a location.search string; a missing or unknown v falls back to `fallback`. */
export function readState(search, fallback = DEFAULT_V) {
  const params = new URLSearchParams(search);
  const v = params.get("v");
  return { q: (params.get("q") || "").trim(), v: VERSIONS.includes(v) ? v : fallback };
}

/**
 * The landing URL for a state: v always goes with a query, and alone only when it is
 * not `fallback` (the language default). `keep` is a query string whose other
 * parameters survive (search owns only q and v): live typing rewrites the URL, and
 * must not drop ?debug=1 or ?tour=1 before their own scripts read them.
 *   stateUrl({q: "asthme", v: "cim10"}, "?debug=1&q=x") == "/?debug=1&q=asthme&v=cim10"
 *   stateUrl({q: "", v: "cim10"}, "", "cim10") == "/"
 */
export function stateUrl({ q, v }, keep = "", fallback = DEFAULT_V) {
  const params = new URLSearchParams(keep);
  params.delete("q");
  params.delete("v");
  if (q) params.set("q", q);
  if (v && (q || v !== fallback)) params.set("v", v);
  const s = params.toString();
  return s ? `/?${s}` : "/";
}

/** Seconds to wait from a Retry-After header (seconds form only), clamped to 1..30. */
export function retryAfter(header) {
  const n = parseInt(header, 10);
  return Number.isFinite(n) ? Math.min(30, Math.max(1, n)) : 3;
}

/** URL of a code page. */
export const codeUrl = (v, slug) => `/${v}/${encodeURIComponent(slug).replace(/%2F/gi, "/")}`;

// ------------------------------------------------------------------ rendering

function codeLink(v, slug, code, title) {
  const a = el("a", "ref");
  a.href = codeUrl(v, slug);
  if (code) a.append(el("span", "c", code), " ");
  const tt = el("span", "t");
  tt.append(biNode(title));
  a.append(tt);
  return a;
}

function starButton({ v, key, slug, code }) {
  const b = el("button", "btn star");
  b.type = "button";
  Object.assign(b.dataset, { v, key, slug, code: code || "" });
  b.setAttribute("data-star", "");
  return b;
}

/** The "why this result" line, or null when the title itself matched. */
function why(v, r) {
  if (r.exact) return el("span", "why exact", t("exact_code"));
  const m = r.match;
  if (!m) return null;
  const line = el("span", "why");
  if (m.via) {
    line.append(tNode("matched_exclusion"), " ");
    if (m.via_slug) line.append(codeLink(v, m.via_slug, m.via_code, m.via_title || {}));
    else line.append(m.via);
    line.append(` ("${m.text}")`);
    return line;
  }
  if (m.kind === "title") return null;
  line.append(tNode("matched"), " ");
  line.append(tNode(m.kind === "definition" ? "match_definition" : "match_synonym"));
  line.append(`: "${m.text.length > 160 ? `${m.text.slice(0, 157)}...` : m.text}"`);
  return line;
}

function resultItem(v, r) {
  const li = el("li");
  li.append(codeLink(v, r.slug, r.code, r.title), " ", starButton({ v, key: r.key, slug: r.slug, code: r.code }));
  const w = why(v, r);
  if (w) li.append(w);
  if (r.chapter) {
    const path = el("span", "path");
    path.append(`${r.chapter.code || ""} `.trimStart());
    path.append(biNode(r.chapter.title));
    li.append(path);
  }
  return li;
}

/** The classification name, small, following the language switch. */
function muted(key) {
  const span = el("span", "muted");
  span.append(tNode(key));
  return span;
}

function favouriteItem(f) {
  const li = el("li");
  li.append(codeLink(f.v, f.slug, f.code, f.title), " ", muted(f.v), " ", starButton(f));
  return li;
}

function historyItem(h) {
  const li = el("li");
  const a = el("a", null, h.q);
  a.href = stateUrl(h);
  a.dataset.replay = "";
  li.append(a, " ", muted(h.v));
  return li;
}

// ------------------------------------------------------------------ the page

export function initSearch() {
  const form = document.getElementById("search-form");
  if (!form) return; // not the landing page
  const input = document.getElementById("q");
  const status = document.getElementById("status");
  const list = document.getElementById("results");
  const favSec = document.getElementById("favourites");
  const histSec = document.getElementById("history");

  let timer = 0;
  let controller = null;
  let shown = ""; // "v|q" of the results on screen, so a repeated query is not re-sent

  const currentV = () => form.querySelector('input[name="v"]:checked')?.value || defaultV(lang());
  const setV = (v) => { const r = form.querySelector(`input[name="v"][value="${v}"]`); if (r) r.checked = true; };

  function setStatus(key, vars) {
    status.replaceChildren(key ? tNode(key, vars) : "");
  }

  function renderLists() {
    const favs = favourites();
    favSec.hidden = favs.length === 0;
    favSec.querySelector("ul").replaceChildren(...favs.map(favouriteItem));
    const hist = history();
    histSec.hidden = hist.length === 0;
    histSec.querySelector("ul").replaceChildren(...hist.map(historyItem));
    paintStars(favSec);
  }

  async function run(q, v, attempt = 0) {
    controller?.abort();
    clearTimeout(timer);
    if (!q) {
      shown = "";
      list.replaceChildren();
      setStatus(null);
      return;
    }
    if (`${v}|${q}` === shown && attempt === 0) return;
    controller = new AbortController();
    setStatus("searching");
    let res;
    try {
      const url = `/api/search?q=${encodeURIComponent(q)}&v=${v}&n=${N_RESULTS}`;
      res = await fetch(url, { signal: controller.signal });
    } catch (err) {
      if (err.name !== "AbortError") setStatus("search_error");
      return;
    }
    if (res.status === 503 && attempt === 0) {
      setStatus("busy");
      timer = setTimeout(() => run(q, v, 1), retryAfter(res.headers.get("Retry-After")) * 1000);
      return;
    }
    if (!res.ok) {
      setStatus("search_error");
      return;
    }
    const data = await res.json();
    shown = `${v}|${q}`;
    const results = data.results || [];
    list.replaceChildren(...results.map((r) => resultItem(v, r)));
    paintStars(list);
    setStatus(results.length ? "n_results" : "no_results", { n: results.length });
    window.trackEvent?.("search", { v, n: results.length });
  }

  /** Show `state`: fill the form, write the URL, search. `push` adds a history step. */
  function go(state, { push = false, remember = false } = {}) {
    input.value = state.q;
    setV(state.v);
    const url = stateUrl(state, location.search, defaultV(lang()));
    if (url !== location.pathname + location.search) {
      if (push) window.history.pushState(null, "", url);
      else window.history.replaceState(null, "", url);
    }
    if (remember && state.q) pushHistory(state.q, state.v);
    run(state.q, state.v);
  }

  input.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(() => go({ q: input.value.trim(), v: currentV() }), DEBOUNCE_MS);
  });
  form.addEventListener("change", (ev) => {
    if (ev.target.name === "v") go({ q: input.value.trim(), v: currentV() });
  });
  form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    shown = ""; // an explicit submit always asks again (e.g. after an error)
    go({ q: input.value.trim(), v: currentV() }, { push: true, remember: true });
  });

  // Examples and history entries are plain links to /?q=...: replayed in place.
  document.addEventListener("click", (ev) => {
    const a = ev.target.closest?.("a[data-example], a[data-replay]");
    if (!a || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.button !== 0) return;
    ev.preventDefault();
    const state = readState(new URL(a.href).search, defaultV(lang()));
    if (a.dataset.qEn && lang() === "en") state.q = a.dataset.qEn; // examples carry both wordings
    go(state, { push: true, remember: true });
    input.focus();
  });
  // A result opened: remember the search that found it.
  list.addEventListener("click", (ev) => {
    if (ev.target.closest?.("a") && input.value.trim()) pushHistory(input.value.trim(), currentV());
  });
  document.getElementById("history-clear")?.addEventListener("click", clearHistory);

  window.addEventListener("popstate", () => go(readState(location.search, defaultV(lang()))));
  // A language switch moves the picker to the new language's default, unless the URL
  // names a classification (any search does, see stateUrl): results on screen stay.
  onLang((language) => {
    if (!new URLSearchParams(location.search).has("v")) go({ q: input.value.trim(), v: defaultV(language) });
  });
  document.addEventListener("cim:store", renderLists);
  window.addEventListener("storage", (ev) => { if (ev.key?.startsWith("cim_")) renderLists(); });

  renderLists();
  const initial = readState(location.search, defaultV(lang()));
  go(initial);
  if (!initial.q) input.focus({ preventScroll: true });
}
