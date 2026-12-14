// node --test tests/js/*.test.mjs: the URL-state helpers of web/js/search.js.
// Written by Claude Code (Opus 5.5).
import { test } from "node:test";
import assert from "node:assert/strict";

import { codeUrl, DEFAULT_V, defaultV, groupResults, readState, retryAfter, stateUrl } from "../../web/js/search.js";

test("defaultV: CIM-10 in French, CIM-11 otherwise", () => {
  assert.equal(defaultV("fr"), "cim10");
  assert.equal(defaultV("en"), "cim11");
});

test("the language default: a missing v takes it, and it is not written without a query", () => {
  assert.deepEqual(readState("?q=asthme", "cim10"), { q: "asthme", v: "cim10" });
  assert.deepEqual(readState("?q=asthme&v=cim11", "cim10"), { q: "asthme", v: "cim11" });
  assert.equal(stateUrl({ q: "", v: "cim10" }, "", "cim10"), "/");
  assert.equal(stateUrl({ q: "", v: "cim11" }, "", "cim10"), "/?v=cim11");
  assert.equal(stateUrl({ q: "asthme", v: "cim10" }, "", "cim10"), "/?q=asthme&v=cim10");
});

test("readState: trims q, unknown or missing v falls back to the default", () => {
  assert.deepEqual(readState("?q=+d%C3%A9prim%C3%A9+&v=cim10"), { q: "déprimé", v: "cim10" });
  assert.deepEqual(readState("?v=cim9"), { q: "", v: DEFAULT_V });
  assert.deepEqual(readState(""), { q: "", v: DEFAULT_V });
});

test("stateUrl: only non-default values are written, and it round-trips", () => {
  assert.equal(stateUrl({ q: "", v: DEFAULT_V }), "/");
  assert.equal(stateUrl({ q: "", v: "cim10" }), "/?v=cim10");
  // v always goes with a query, so a shared link does not depend on the reader's language
  assert.equal(stateUrl({ q: "trouble anxieux", v: DEFAULT_V }), "/?q=trouble+anxieux&v=cim11");
  for (const s of [{ q: "F32.1", v: "cim10" }, { q: "a&b=c?", v: "cim11" }]) {
    assert.deepEqual(readState(stateUrl(s).slice(1)), s);
  }
});

test("stateUrl: parameters search does not own survive (?tour=1 was lost on load)", () => {
  assert.equal(stateUrl({ q: "asthme", v: "cim10" }, "?debug=1&q=x&v=cim11"), "/?debug=1&q=asthme&v=cim10");
  assert.equal(stateUrl({ q: "", v: DEFAULT_V }, "?tour=1"), "/?tour=1");
  assert.equal(stateUrl({ q: "", v: DEFAULT_V }, "?v=cim10"), "/");
});

test("retryAfter: seconds clamped to 1..30, 3 when unreadable", () => {
  assert.equal(retryAfter("5"), 5);
  assert.equal(retryAfter("0"), 1);
  assert.equal(retryAfter("120"), 30);
  for (const h of [null, "", "Wed, 21 Oct 2026 07:28:00 GMT"]) assert.equal(retryAfter(h), 3);
});

test("codeUrl: slugs are encoded but keep their slashes", () => {
  assert.equal(codeUrl("cim10", "F32.1"), "/cim10/F32.1");
  assert.equal(codeUrl("cim11", "1A00/2"), "/cim11/1A00/2");
  assert.equal(codeUrl("cim11", "a b"), "/cim11/a%20b");
});

test("groupResults: groups by best result, members in code order, the group's own result as head", () => {
  const F43 = { key: "F43", code: "F43" };
  const F32 = { key: "F32", code: "F32" };
  const r = (key, group) => ({ key, code: key, group });
  const results = [r("F43.2", F43), r("F32", F32), r("F43.0", F43), r("F32.5", F32), r("F32.10", F32)];
  const keys = groupResults(results).map((g) => [g.group.key, g.head?.key ?? null, g.members.map((m) => m.key)]);
  assert.deepEqual(keys, [
    ["F43", null, ["F43.0", "F43.2"]],
    ["F32", "F32", ["F32.10", "F32.5"]],
  ]);
  // codeless members (CIM-11 blocks) go last, and an answer without groups stays flat
  const B = { key: "B", code: "6A70" };
  assert.deepEqual(groupResults([{ key: "x", code: "", group: B }, r("6A70.1", B)])[0].members.map((m) => m.key), ["6A70.1", "x"]);
  assert.deepEqual(groupResults([{ key: "a", code: "A" }, { key: "b", code: "B" }]).map((g) => g.head.key), ["a", "b"]);
});
