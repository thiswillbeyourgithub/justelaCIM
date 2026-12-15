// node --test tests/js/*.test.mjs: every guided-tour step still points at something
// the landing page has, and says it in both languages. The fast twin of the headless
// walk (scripts/tour_walk.py): a renamed id or class breaks a step silently otherwise.
//
// How: web/js/tour-steps.js is imported for real (nothing in it touches the DOM before
// initTour runs). Each selector a step names (target, tapTarget) is split into its
// compound parts ("#results > li:first-child" -> "#results", "li"), pseudo-classes
// dropped, and each part must either match a start tag of the landing templates
// (web/_layout.html + web/_home.html: tag, id, every class, every [attr] or
// [attr="v"]), or be listed in DYNAMIC with the module that builds it at runtime,
// which must still contain the token literally.
//
// Written by Claude Code (Opus 5.5).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import { DEFAULT_V } from "../../web/js/search.js";
import { DEMO, STEPS } from "../../web/js/tour-steps.js";

const read = (rel) => readFileSync(new URL(`../../${rel}`, import.meta.url), "utf8");
const strings = JSON.parse(read("web/strings.json"));
const html = read("web/_layout.html") + read("web/_home.html");

// Parts built by JavaScript, with the module that must still build them.
const DYNAMIC = {
  li: ["web/js/search.js", 'el("li")'],
  "[data-star]": ["web/js/search.js", '"data-star"'],
};

const tags = [...html.matchAll(/<([a-z][a-z0-9]*)\b([^>]*)>/g)].map(([, tag, rest]) => {
  const attrs = Object.fromEntries([...rest.matchAll(/([\w:-]+)(?:="([^"]*)")?/g)].map(([, k, v]) => [k, v ?? ""]));
  return { tag, attrs, classes: (attrs.class || "").split(/\s+/) };
});

/** Does some template start tag satisfy this compound selector part? */
function matchesStatic(part) {
  const tag = part.match(/^[a-z][a-z0-9]*/)?.[0];
  const id = part.match(/#([\w-]+)/)?.[1];
  const classes = [...part.matchAll(/\.([\w-]+)/g)].map((m) => m[1]);
  const attrs = [...part.matchAll(/\[([\w-]+)(?:="([^"]*)")?\]/g)].map((m) => [m[1], m[2]]);
  return tags.some((n) => (!tag || n.tag === tag)
    && (!id || n.attrs.id === id)
    && classes.every((c) => n.classes.includes(c))
    && attrs.every(([k, v]) => k in n.attrs && (v === undefined || n.attrs[k] === v)));
}

const selectorsOf = (step) => [step.target, step.tapTarget].filter((s) => typeof s === "string");

test("every part of every tour selector exists in the landing page or its builder", () => {
  for (const step of STEPS) {
    for (const sel of selectorsOf(step)) {
      for (const raw of sel.split(/\s*[\s>+~]\s*/).filter(Boolean)) {
        const part = raw.replace(/:[\w-]+(\([^)]*\))?/g, "");
        if (matchesStatic(part)) continue;
        const dyn = DYNAMIC[part];
        assert.ok(dyn, `${step.key}: "${part}" (from "${sel}") is in no template and not in DYNAMIC`);
        assert.ok(read(dyn[0]).includes(dyn[1]), `${step.key}: ${dyn[0]} no longer builds "${part}"`);
      }
    }
  }
});

test("every tour string exists in French and English", () => {
  const keys = [...STEPS.map((s) => s.key), "tour", "tour_next", "tour_back", "tour_done", "tour_skip", "tour_step"];
  for (const key of keys) {
    for (const lang of ["fr", "en"]) assert.ok(strings[lang][key], `${lang}.${key}`);
  }
});

test("the demo search is a valid landing state", () => {
  assert.ok(DEMO.q && ["cim10", "cim11"].includes(DEMO.v));
});

test("the demo runs in the default classification and the hands-on click goes to the other one", () => {
  // Clicking the radio already checked fires no change: Next would stay grey for good.
  assert.equal(DEMO.v, DEFAULT_V);
  const hands = STEPS.find((s) => s.key === "tour_version");
  const other = DEMO.v === "cim10" ? "cim11" : "cim10";
  assert.equal(hands.tapTarget, `#search-form .vpick input[value="${other}"]`);
});

test("the matcher itself rejects a renamed id or class", () => {
  assert.equal(matchesStatic("#search-form"), true);
  assert.equal(matchesStatic("#search-forms"), false);
  assert.equal(matchesStatic("header.top"), true);
  assert.equal(matchesStatic("header.bottom"), false);
});
