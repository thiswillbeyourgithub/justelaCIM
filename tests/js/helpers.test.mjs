// node --test tests/js/: the pure helpers of web/js/ (no DOM needed).
// Written by Claude Code (Opus 5.5).
import { test } from "node:test";
import assert from "node:assert/strict";

import { isSet, resolveDnt } from "../../web/js/app-init.js";
import { hoursSince, shouldShow, MAX_AGE_S } from "../../web/js/dev-banner.js";
import { fill } from "../../web/js/i18n.js";
import { extractVersion, shouldReload, RETRY_MS } from "../../web/js/update-check.js";
import { autoAction, cmpVersion } from "../../web/js/whats-new.js";

test("config values: placeholders and blanks are unset, DNT defaults to true", () => {
  assert.equal(isSet("https://u.example/s.js"), true);
  for (const v of ["", "  ", "{{ANALYTICS_URL}}", undefined, null]) assert.equal(isSet(v), false);
  assert.equal(resolveDnt("false"), "false");
  assert.equal(resolveDnt(" FALSE "), "false");
  for (const v of ["true", "", "{{ANALYTICS_DNT}}", undefined]) assert.equal(resolveDnt(v), "true");
});

test("dev banner: only DEV=1, not past MAX_AGE_S, not when dismissed for this start", () => {
  const now = 1_800_000_000_000;
  const start = String(now / 1000 - 3 * 3600);
  assert.equal(hoursSince(start, now), 3);
  assert.equal(hoursSince("{{STARTED_AT}}", now), null);
  assert.equal(shouldShow({ dev: "1", startedAt: start }, null, now), true);
  assert.equal(shouldShow({ dev: "{{DEV}}", startedAt: start }, null, now), false);
  assert.equal(shouldShow({ dev: "1", startedAt: start }, start, now), false);
  assert.equal(shouldShow({ dev: "1", startedAt: start }, "123", now), true);
  assert.equal(shouldShow({ dev: "1", startedAt: String(now / 1000 - MAX_AGE_S - 1) }, null, now), false);
  assert.equal(shouldShow({ dev: "1", startedAt: "" }, null, now), true);
});

test("fill keeps unknown slots", () => {
  assert.equal(fill("{n} results, {m}", { n: 3 }), "3 results, {m}");
});

test("update check: version parse and retry rule", () => {
  assert.equal(extractVersion('window.__APP_VERSION__ = "0.2.0";'), "0.2.0");
  assert.equal(extractVersion("garbage"), null);
  assert.equal(shouldReload("0.1.0", "0.1.0", null, 0, false), false);
  assert.equal(shouldReload("0.1.0", "0.2.0", null, 0, false), true);
  const tried = { version: "0.2.0", at: 1000 };
  assert.equal(shouldReload("0.1.0", "0.2.0", tried, 1000 + RETRY_MS - 1, false), false);
  assert.equal(shouldReload("0.1.0", "0.2.0", tried, 1000 + RETRY_MS - 1, true), true);
  assert.equal(shouldReload("0.1.0", "0.2.0", tried, 1000 + RETRY_MS, false), true);
});

test("what's new: numeric version order, silent first visit", () => {
  assert.equal(cmpVersion("0.9.0", "0.10.0"), -1);
  assert.equal(cmpVersion("1.0.0", "1.0.0"), 0);
  assert.equal(autoAction(null, "0.1.0"), "silent");
  assert.equal(autoAction("0.1.0", "0.2.0"), "open");
  assert.equal(autoAction("0.2.0", "0.2.0"), "none");
  assert.equal(autoAction("0.3.0", "0.2.0"), "none");
});
