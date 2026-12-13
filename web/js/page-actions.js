// The buttons the static pages carry (scripts/lib/site.py writes them), made alive:
//
// - [data-app-version] slots get window.__APP_VERSION__ (web/version.js);
// - [data-copy="F32.1"] copies its value to the clipboard and says "Copied" for a moment;
// - [data-star] (data-v, data-key, data-slug, data-code) adds or removes a favourite
//   (store.js, localStorage only) and shows ★ / ☆. The title stored with it is read
//   from the page's <h1 .t> span pair, so the landing page can list favourites in both
//   languages without fetching anything.
//
// Delegated listeners on document, so the buttons search.js builds later work too.
// The copy and star helpers are exported for the keyboard shortcuts.
//
// Written by Claude Code (Opus 5.5).

import { t, tNode } from "./i18n.js";
import { isFavourite, toggleFavourite } from "./store.js";

export function fillVersions(root = document) {
  const v = window.__APP_VERSION__;
  if (!v) return;
  for (const slot of root.querySelectorAll("[data-app-version]")) slot.textContent = `v${v}`;
}

/** Copy `text`; the async clipboard API needs a secure context, else the old selection trick. */
export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.className = "visually-hidden";
    document.body.append(area);
    area.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch { /* nothing more to try */ }
    area.remove();
    return ok;
  }
}

/** Copy a [data-copy] button's value and flash "Copied" in its place. */
export async function copyFrom(button) {
  const value = button.getAttribute("data-copy");
  if (!value || !(await copyText(value))) return;
  window.trackEvent?.("copy", { code: value });
  if (button.dataset.flashing) return;
  button.dataset.flashing = "1";
  const saved = [...button.childNodes];
  button.replaceChildren(tNode("copied"));
  setTimeout(() => {
    button.replaceChildren(...saved);
    delete button.dataset.flashing;
  }, 1200);
}

/** {fr, en} from a node holding either a span pair or a single text. */
export function pairOf(node) {
  if (!node) return { fr: "", en: "" };
  const fr = node.querySelector(':scope > [lang="fr"]')?.textContent;
  const en = node.querySelector(':scope > [lang="en"]')?.textContent;
  if (fr || en) return { fr: fr || en, en: en || fr };
  const text = node.textContent.trim();
  return { fr: text, en: text };
}

function paintStar(button) {
  const on = isFavourite(button.dataset.v, button.dataset.key);
  button.classList.toggle("on", on);
  button.textContent = on ? "★" : "☆";
  button.setAttribute("aria-pressed", String(on));
  button.setAttribute("data-i18n-aria-label", on ? "unstar" : "star");
  button.setAttribute("aria-label", t(on ? "unstar" : "star"));
}

export function paintStars(root = document) {
  for (const button of root.querySelectorAll("[data-star]")) paintStar(button);
}

/** Star or unstar from a [data-star] button. */
export function starFrom(button) {
  const d = button.dataset;
  const title = pairOf(button.closest("article, li")?.querySelector(".t"));
  const on = toggleFavourite({ v: d.v, key: d.key, slug: d.slug, code: d.code, title });
  window.trackEvent?.(on ? "star" : "unstar", { v: d.v, code: d.code });
  paintStars();
}

export function initPageActions() {
  fillVersions();
  paintStars();
  document.addEventListener("click", (ev) => {
    const copy = ev.target.closest?.("[data-copy]");
    if (copy) return void copyFrom(copy);
    const star = ev.target.closest?.("[data-star]");
    if (star) starFrom(star);
  });
  // Another tab starred something: localStorage fires "storage" there, not "cim:store".
  window.addEventListener("storage", (ev) => { if (ev.key === "cim_favs") paintStars(); });
}
