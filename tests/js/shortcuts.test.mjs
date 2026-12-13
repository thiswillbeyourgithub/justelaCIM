// node --test tests/js/*.test.mjs: the pure parts of web/js/shortcuts.js (key lookup,
// when a keydown is left alone, and that every key has its strings in both languages).
// Written by Claude Code (Opus 5.5).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import { ignored, KEYS, lookup } from "../../web/js/shortcuts.js";

const strings = JSON.parse(readFileSync(new URL("../../web/strings.json", import.meta.url), "utf8"));

test("lookup: case-insensitive for letters, exact for symbols, undefined otherwise", () => {
  assert.equal(lookup("c").label, "key_copy");
  assert.equal(lookup("C").label, "key_copy");
  assert.equal(lookup("/").label, "key_search");
  assert.equal(lookup("?").label, "key_help");
  assert.equal(lookup("x"), undefined);
  assert.equal(lookup("Enter"), undefined);
});

test("ignored: modifiers, fields, contenteditable and open popups win over a shortcut", () => {
  const body = { tagName: "BODY" };
  assert.equal(ignored({ key: "c" }, body, false), false);
  assert.equal(ignored({ key: "c", ctrlKey: true }, body, false), true);
  assert.equal(ignored({ key: "c", metaKey: true }, body, false), true);
  assert.equal(ignored({ key: "c", altKey: true }, body, false), true);
  assert.equal(ignored({ key: "c" }, { tagName: "INPUT" }, false), true);
  assert.equal(ignored({ key: "c" }, { tagName: "TEXTAREA" }, false), true);
  assert.equal(ignored({ key: "c" }, { tagName: "DIV", isContentEditable: true }, false), true);
  assert.equal(ignored({ key: "c" }, body, true), true);
});

test("every key is unique and its label exists in fr and en", () => {
  assert.equal(new Set(KEYS.map((k) => k.key)).size, KEYS.length);
  for (const k of KEYS) {
    for (const lang of ["fr", "en"]) assert.ok(strings[lang]?.[k.label], `${lang}.${k.label}`);
  }
  for (const lang of ["fr", "en"]) assert.ok(strings[lang].shortcuts && strings[lang].shortcuts_enable);
});
