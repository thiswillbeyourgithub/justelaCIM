/*
 * version.js: the one place the site version is written.
 *
 * Every shipped change bumps it (patch at least) and adds
 * docs/changelog/<version>/changelog.md, in its own commit; tests/test_version.py
 * refuses a version without its changelog. Classic script loaded first in <head>
 * so every module can read window.__APP_VERSION__; site.js copies it into each
 * [data-app-version] slot, and whats-new.js compares it with the last version the
 * visitor saw. Not derived from git, so a local build and the deployed one agree.
 */
window.__APP_VERSION__ = "0.2.0";
