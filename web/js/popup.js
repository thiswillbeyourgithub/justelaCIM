// The one popup frame of the site ("What's new", keyboard shortcuts): a modal
// <dialog class="popup"> with a title, a close cross and a body the caller fills.
//
// A native modal dialog gives for free what a hand-made overlay must re-implement:
// Escape closes it, focus is trapped inside and returns to the opener on close, the
// page behind is inert. A click on the backdrop (the dialog element itself, outside
// its content) closes it too. Only one popup at a time: opening one closes the other.
// The dialog is removed from the DOM on close, so nothing lingers between openings.
// Its content sits in .popup-inner (which carries the padding), so "the click hit
// the <dialog> element itself" means exactly "the click was on the backdrop".
//
// Written by Claude Code (Opus 5.5).

import { el, t, tNode } from "./i18n.js";

let current = null;

/**
 * Open a popup titled by the UI string `titleKey`.
 * @returns {{dialog: HTMLDialogElement, body: HTMLElement, close: () => void}}
 */
export function openPopup(titleKey, cls = "") {
  current?.close();
  const dialog = el("dialog", `popup ${cls}`.trim());
  const head = el("h2");
  head.append(tNode(titleKey));
  const cross = el("button", "icon-btn close", "×");
  cross.type = "button";
  cross.setAttribute("data-track", `close ${titleKey}`);
  cross.setAttribute("data-i18n-aria-label", "close"); // swapAttrs() keeps it in the current language
  cross.setAttribute("aria-label", t("close"));
  cross.addEventListener("click", () => dialog.close());
  const body = el("div", "popup-body");
  const inner = el("div", "popup-inner");
  inner.append(cross, head, body);
  dialog.append(inner);
  dialog.addEventListener("click", (ev) => {
    if (ev.target === dialog) dialog.close();
  });
  dialog.addEventListener("close", () => {
    dialog.remove();
    if (current?.dialog === dialog) current = null;
  });
  document.body.append(dialog);
  dialog.showModal();
  current = { dialog, body, close: () => dialog.close() };
  return current;
}
