/*
 * theme.js: theme (auto / light / dark) and language (fr / en), applied before first paint.
 *
 * Loaded SYNCHRONOUSLY in every page's <head>, before the stylesheet paints, so a reader
 * who chose dark or English never sees a flash of the other one:
 *   - theme: the stored choice wins, else no attribute and style.css follows
 *     prefers-color-scheme; data-theme="light"|"dark" on <html> forces one;
 *   - language: the stored choice wins, else the first of navigator.languages that is
 *     French or English, else French. It sets <html lang> and data-lang, which
 *     style.css uses to hide the other language's spans (pages carry both, see
 *     scripts/lib/site.py).
 *
 * On DOMContentLoaded it wires the two header buttons (#theme-toggle cycles auto ->
 * light -> dark, #lang-toggle swaps fr <-> en) and keeps <meta name="theme-color"> in
 * step with --bg. A language change fires a "cim:lang" event on document, which
 * site.js listens to (it swaps the data-i18n-* attributes and the JS-built texts).
 *
 * Exposes window.__cimPrefs = { lang(), setLang(lang) }. Classic script, not a
 * module (modules are deferred). localStorage is wrapped in try/catch: private
 * browsing may throw. CSP-safe: no inline handler, no style attribute.
 *
 * Written by Claude Code (Opus 5.5).
 */
(function () {
  "use strict";
  var THEME_KEY = "cim_theme";
  var LANG_KEY = "cim_lang";
  var MODES = ["auto", "light", "dark"];
  // The --bg of each theme (style.css), for the browser chrome colour.
  var BG = { light: "#ffffff", dark: "#14161a" };
  var root = document.documentElement;

  function get(key) {
    try { return localStorage.getItem(key); } catch (e) { return null; }
  }
  function set(key, value) {
    try { localStorage.setItem(key, value); } catch (e) { /* private mode: not remembered */ }
  }

  function readTheme() {
    var v = get(THEME_KEY);
    return v === "light" || v === "dark" ? v : "auto";
  }
  function effectiveTheme(mode) {
    if (mode !== "auto") return mode;
    try { return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"; }
    catch (e) { return "light"; }
  }
  function applyTheme(mode) {
    if (mode === "light" || mode === "dark") root.setAttribute("data-theme", mode);
    else root.removeAttribute("data-theme");
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", BG[effectiveTheme(mode)]);
  }

  function readLang() {
    var v = get(LANG_KEY);
    if (v === "fr" || v === "en") return v;
    var langs = navigator.languages || [navigator.language || ""];
    for (var i = 0; i < langs.length; i++) {
      var l = String(langs[i]).slice(0, 2).toLowerCase();
      if (l === "fr" || l === "en") return l;
    }
    return "fr";
  }
  function applyLang(lang) {
    root.setAttribute("lang", lang);
    root.setAttribute("data-lang", lang);
  }

  applyTheme(readTheme());
  applyLang(readLang());

  window.__cimPrefs = {
    lang: function () { return root.getAttribute("data-lang") || "fr"; },
    setLang: function (lang) {
      set(LANG_KEY, lang);
      applyLang(lang);
      document.dispatchEvent(new CustomEvent("cim:lang", { detail: { lang: lang } }));
    },
  };

  // Glyph of the CURRENT mode: sun, moon, half disc for "follow the system".
  function glyph(mode) { return mode === "light" ? "☀︎" : mode === "dark" ? "☾" : "◐"; }

  function wire() {
    var themeBtn = document.getElementById("theme-toggle");
    if (themeBtn) {
      themeBtn.textContent = glyph(readTheme());
      themeBtn.addEventListener("click", function () {
        var next = MODES[(MODES.indexOf(readTheme()) + 1) % MODES.length];
        set(THEME_KEY, next);
        applyTheme(next);
        themeBtn.textContent = glyph(next);
      });
    }
    var langBtn = document.getElementById("lang-toggle");
    if (langBtn) {
      langBtn.addEventListener("click", function () {
        window.__cimPrefs.setLang(window.__cimPrefs.lang() === "fr" ? "en" : "fr");
      });
    }
    // An OS theme switch while in "auto" mode: follow it in the browser chrome too.
    try {
      window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", function () {
        applyTheme(readTheme());
      });
    } catch (e) { /* old browser: the colour updates on the next page */ }
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", wire);
  else wire();
})();
