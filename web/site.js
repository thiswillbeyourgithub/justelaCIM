// Entry point of every page (loaded by web/_layout.html as a module, after the deferred
// version.js and strings.js, so window.__APP_VERSION__ and window.__I18N__ exist).
//
// The pages are complete static HTML in both languages; everything here is an
// upgrade: measurement, the DEV banner, the version slots, copy and star buttons,
// "What's new", the stale-tab reload, the opt-in keyboard shortcuts, and on the
// landing page the live search and its guided tour (after the search, whose
// popstate listener the tour drives).
// Each init is wrapped so one failing feature shows a red banner (error-banner.js)
// and the others still start.
//
// Written by Claude Code (Opus 5.5).

import { initAnalytics } from "./js/app-init.js";
import { initDevBanner } from "./js/dev-banner.js";
import { onLang, swapAttrs } from "./js/i18n.js";
import { initPageActions } from "./js/page-actions.js";
import { initSearch } from "./js/search.js";
import { initShortcuts } from "./js/shortcuts.js";
import { initTour } from "./js/tour-steps.js";
import { initUpdateCheck } from "./js/update-check.js";
import { initWhatsNew } from "./js/whats-new.js";

const inits = [initAnalytics, initDevBanner, initPageActions, initWhatsNew, initUpdateCheck, initSearch, initShortcuts, initTour];

for (const init of inits) {
  try {
    init();
  } catch (err) {
    window.showErrorBanner?.(`${init.name}: ${err.message || err}`);
    console.error(err);
  }
}

// Attributes cannot hold a span pair, so they follow the language here (once now,
// since theme.js may have picked English before the page was parsed).
swapAttrs();
onLang(() => swapAttrs());
