// Opt-in single-key shortcuts, and the popup that lists them and switches them on.
//
// Off by default: a single key that does something is a trap for a visitor who did
// not ask for it (a "c" typed while the focus slipped off the search field would
// copy instead of type). The footer's "Keyboard shortcuts" button opens the list
// with a checkbox; the choice is stored (store.js, key cim_shortcuts) and holds on
// every page of the site.
//
// When on, a key acts only when it cannot be text: no Ctrl/Alt/Meta, focus not in a
// field (input, textarea, select, contenteditable) and no popup open. Each key
// "presses" an element the page already has (the header toggles, the page's copy
// and star buttons, the 10/11 radios), so a shortcut can never do anything a click
// could not, and a page without that element simply ignores the key:
//
//   KEYS[0] == {key: "/", label: "key_search", run: focus the landing field, else the header one}
//
// Written by Claude Code (Opus 5.5).

import { el, tNode } from "./i18n.js";
import { openPopup } from "./popup.js";
import { load, save } from "./store.js";

const STORE_KEY = "cim_shortcuts";

/** Click the first element matching `selector`; false when the page has none. */
function press(selector) {
  const node = document.querySelector(selector);
  node?.click();
  return Boolean(node);
}

/** Focus and select the landing search field, or the header one on other pages. */
function focusSearch() {
  const field = document.getElementById("q") || document.querySelector(".mini-search input[name=q]");
  field?.focus();
  field?.select();
  return Boolean(field);
}

/** Landing page: tick the other classification's radio (search.js listens for "change"). */
function switchVersion() {
  const other = document.querySelector('#search-form input[name="v"]:not(:checked)');
  if (!other) return false;
  other.checked = true;
  other.dispatchEvent(new Event("change", { bubbles: true }));
  return true;
}

// The page's own copy and star buttons are the ones in its <article> (the code
// header); the stars of result lists and favourites are not "the page's".
export const KEYS = [
  { key: "/", label: "key_search", run: focusSearch },
  { key: "v", label: "key_version", run: switchVersion },
  { key: "c", label: "key_copy", run: () => press("article [data-copy]") },
  { key: "s", label: "key_star", run: () => press("article [data-star]") },
  { key: "l", label: "key_lang", run: () => press("#lang-toggle") },
  { key: "t", label: "key_theme", run: () => press("#theme-toggle") },
  { key: "?", label: "key_help", run: () => (showShortcuts(), true) },
];

export const enabled = () => load(STORE_KEY, false) === true;

/** True when a keydown must be left alone: modifier held, typing in a field, or a popup open. */
export function ignored(ev, active = document.activeElement, popupOpen = Boolean(document.querySelector("dialog[open]"))) {
  if (ev.ctrlKey || ev.altKey || ev.metaKey || ev.isComposing) return true;
  if (popupOpen) return true;
  const tag = active?.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || Boolean(active?.isContentEditable);
}

/** The shortcut bound to a key ("C" with Shift counts as "c"), or undefined. */
export const lookup = (key) => KEYS.find((k) => k.key === (key.length === 1 ? key.toLowerCase() : key));

/** The popup: the on/off checkbox, then one row per key. */
export function showShortcuts() {
  const { body } = openPopup("shortcuts", "shortcuts-popup");
  const label = el("label", "switch");
  const box = el("input");
  box.type = "checkbox";
  box.checked = enabled();
  box.setAttribute("data-track", "shortcuts toggle");
  box.addEventListener("change", () => save(STORE_KEY, box.checked));
  label.append(box, " ", tNode("shortcuts_enable"));
  const table = el("table", "keys");
  for (const k of KEYS) {
    const row = el("tr");
    const keyCell = el("td");
    keyCell.append(el("kbd", "", k.key));
    const what = el("td");
    what.append(tNode(k.label));
    row.append(keyCell, what);
    table.append(row);
  }
  body.append(label, table);
  // Focus the checkbox: the first thing a visitor who opened this wants to change.
  box.focus();
}

export function initShortcuts() {
  for (const btn of document.querySelectorAll("[data-shortcuts]")) {
    btn.addEventListener("click", showShortcuts);
  }
  document.addEventListener("keydown", (ev) => {
    if (!enabled() || ignored(ev)) return;
    const k = lookup(ev.key);
    if (k && k.run() !== false) {
      ev.preventDefault(); // "/" would otherwise open Firefox's quick find
      window.trackEvent?.("shortcut", { key: k.key });
    }
  });
}
