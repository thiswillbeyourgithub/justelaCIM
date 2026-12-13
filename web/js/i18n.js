// UI strings for the JavaScript side, from the one table web/strings.json.
//
// scripts/build_site.py writes that table to /strings.js as window.__I18N__ =
// {fr: {...}, en: {...}, examples: {...}}; the static HTML already carries both
// languages (see scripts/lib/site.py), so this module only serves what JS builds
// at runtime (search results, popups, the tour) and the attributes an HTML span
// pair cannot hold (placeholder, aria-label, title: data-i18n-<attr>="key").
//
// The current language is <html data-lang>, set by theme.js before first paint; a
// switch fires "cim:lang" on document (onLang).
//
// Written by Claude Code (Opus 5.5).

/** "fr" or "en". */
export const lang = () => document.documentElement.getAttribute("data-lang") || "fr";

/** `text` with its `{name}` slots filled from `vars` (unknown slots kept as is). */
export function fill(text, vars = {}) {
  return text.replace(/\{(\w+)\}/g, (m, name) => (name in vars ? String(vars[name]) : m));
}

/** The string `key` in `language` (default: the current one), else French, else the key. */
export function t(key, vars = {}, language = lang()) {
  const table = window.__I18N__ || {};
  return fill(table[language]?.[key] ?? table.fr?.[key] ?? key, vars);
}

/** The text of a {fr, en} pair in the current language, else the other one. */
export function pick(pair) {
  if (!pair) return "";
  return pair[lang()] || pair[lang() === "fr" ? "en" : "fr"] || "";
}

/** Run `fn` on every language switch. */
export function onLang(fn) {
  document.addEventListener("cim:lang", () => fn(lang()));
}

// Attributes the layout translates through data-i18n-<attr> (site.py Strings.a).
const ATTRS = ["placeholder", "aria-label", "title"];

/** Put every data-i18n-<attr> attribute under `root` in the current language. */
export function swapAttrs(root = document) {
  for (const attr of ATTRS) {
    for (const node of root.querySelectorAll(`[data-i18n-${attr}]`)) {
      node.setAttribute(attr, t(node.getAttribute(`data-i18n-${attr}`)));
    }
  }
}

/** A {fr, en} text as the static pages write it: two lang spans, or one text. */
export function biNode(pair) {
  const fr = pair?.fr || "", en = pair?.en || "";
  if (!fr || !en || fr === en) return document.createTextNode(fr || en);
  const frag = document.createDocumentFragment();
  for (const [code, text] of [["fr", fr], ["en", en]]) {
    const span = document.createElement("span");
    span.lang = code;
    span.textContent = text;
    frag.append(span);
  }
  return frag;
}

/** A UI string as a span pair, so it follows a later language switch with no JS. */
export function tNode(key, vars = {}) {
  return biNode({ fr: t(key, vars, "fr"), en: t(key, vars, "en") });
}

/** Small element builder: el("a", "cls", "text"). */
export function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text != null) node.textContent = text;
  return node;
}
