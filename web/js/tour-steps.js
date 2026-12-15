// The guided tour of the landing page: the steps this site owns, fed to the
// app-agnostic engine in ./tour/ (copied from neurarium).
//
// It runs once on a first visit to the landing page (flag cim_tour_seen, set when the
// tour is finished or skipped, not when the tab is closed mid-way), and again from
// /?tour=1 (the footer and About links). /?tour=0 never starts it, for screenshots.
// A landing URL that already carries a search (?q=...) is someone following a shared
// link: they came for that result, so the tour waits for a later visit.
//
// Every step drives the real page through the URL, the way a visitor's own Back
// button does: before() writes the demo state with replaceState and fires popstate,
// which search.js already answers by filling the form and searching. So a step sets
// an exact state (idempotent, safe to re-run on Back) and the tour needs no hook in
// search.js. When the tour ends the URL the visitor arrived with is put back the same
// way, which empties the field and the results again:
//
//   arrived at "/"  ->  steps show "/?q=essoufflement&v=cim10"  ->  end: back to "/"
//
// Step bodies are both languages as two lang spans, like the static pages, so the
// language switch (one of the things the tour shows) flips the open bubble at once.
// The engine sets the button labels once, so onLang below refreshes them.
//
// tests/js/tour.test.mjs checks that every target still exists in the landing page
// HTML or in the module that builds it, and that every key has both languages.
//
// Written by Claude Code (Opus 5.5).

import { lang, onLang, t } from "./i18n.js";
import { stateUrl } from "./search.js";
import { createTour } from "./tour/index.js";

/**
 * The search every hands-on step shows, in CIM-10 (the site's default; the version
 * step then switches it to CIM-11). "essoufflement" is an everyday word that no
 * title contains, and it lands on the medical term through a synonym in both
 * classifications: R06.0 "Dyspnée" in CIM-10, MD11.5 "Dyspnée" in CIM-11.
 * "déprimé", the demo while CIM-11 was the default, was dropped: in CIM-10 its
 * first result is F31.4, a bipolar disorder, through a definition that contains
 * the word (and the accentless "deprime" ranks FA70.2 "Lordose" first in CIM-11).
 */
export const DEMO = { q: "essoufflement", v: "cim10" };

/** Show a landing state through the URL, as the Back button would (see the header). */
function show(state) {
  const url = typeof state === "string" ? state : stateUrl(state, location.search);
  if (url === location.pathname + location.search) return;
  window.history.replaceState(null, "", url);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

const demo = () => show(DEMO);

// `key` is the strings.json entry of the bubble text; the rest goes to the engine as is
// (see the step format at the top of ./tour/index.js).
export const STEPS = [
  { key: "tour_welcome", placement: "center" },
  { key: "tour_search", target: "#q", before: demo },
  { key: "tour_results", target: "#results > li:first-child", before: demo },
  { key: "tour_star", target: "#results > li:first-child [data-star]", before: demo },
  // Hands-on: Next stays grey until the visitor clicks ICD-11 (label or radio, a click
  // on the label reaches the radio too), which reruns the demo search in CIM-11.
  { key: "tour_version", target: "#search-form .vpick", interactive: true, tapTarget: '#search-form .vpick input[value="cim11"]', before: demo },
  { key: "tour_tools", target: "header.top .tools" },
  { key: "tour_chapters", target: ".grids", scrollTo: true, scrollAlign: "top" },
  { key: "tour_footer", target: "footer.foot [data-shortcuts]", scrollTo: true },
];

const esc = (s) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

/** A bubble text as the fr/en span pair (the engine puts it in with innerHTML). */
const bilingual = (key) => ["fr", "en"].map((l) => `<span lang="${l}">${esc(t(key, {}, l))}</span>`).join("");

// Getters, not values: the engine reads them when it shows a step, so they follow the
// language. The title is only read by screen readers (the engine hides it visually).
const toStep = (s) => ({
  ...s,
  get title() { return t("tour"); },
  get body() { return bilingual(s.key); },
});

const labels = {
  get next() { return t("tour_next"); },
  get back() { return t("tour_back"); },
  get done() { return t("tour_done"); },
  get skip() { return t("tour_skip"); },
  step: (n, total) => t("tour_step", { n, total }),
};

export function initTour() {
  if (!document.getElementById("search-form")) return; // landing page only
  const params = new URLSearchParams(location.search);
  const asked = params.get("tour");
  if (asked !== null) {
    // Drop ?tour= so a reload, or the URL the visitor copies, does not replay it.
    params.delete("tour");
    const rest = params.toString();
    window.history.replaceState(null, "", location.pathname + (rest ? `?${rest}` : ""));
  }
  const arrived = location.pathname + location.search;

  const tour = createTour({
    steps: STEPS.map(toStep),
    labels,
    seenKey: "cim_tour_seen",
    onEnd: (reason) => {
      window.__TOUR_ACTIVE__ = false; // update-check.js and whats-new.js wait for this
      show(arrived);
      window.scrollTo(0, 0);
      window.trackEvent?.("tour end", { reason });
    },
  });

  onLang(() => {
    if (!tour.active) return;
    const root = document.getElementById("tour-root");
    const other = lang() === "fr" ? "en" : "fr";
    for (const [cls, key] of [["tour-back", "tour_back"], ["tour-skip", "tour_skip"]]) {
      const b = root?.querySelector(`.${cls}`);
      if (b) b.textContent = t(key);
    }
    const next = root?.querySelector(".tour-next");
    if (next) next.textContent = next.textContent === t("tour_done", {}, other) ? t("tour_done") : t("tour_next");
  });

  if (asked === "1") tour.start();
  else if (asked !== "0") tour.maybeAutoStart(!params.get("q"));
  window.__TOUR_ACTIVE__ = tour.active;
  if (tour.active) window.trackEvent?.("tour start", { replay: asked === "1" });
}
