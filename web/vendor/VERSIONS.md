# Vendored third-party files

Served same-origin so the CSP stays `default-src 'self'` and no CDN is contacted. Pinned: update on purpose, then record the new version here.

| Path | What | Version | Licence | Source |
|---|---|---|---|---|
| `atkinson-hyperlegible-next/` | Atkinson Hyperlegible Next variable font (normal + italic, weights 200 to 800) | googlefonts/atkinson-hyperlegible-next commit 7925f50, `fonts/webfonts/` | SIL OFL 1.1 (`OFL.txt`) | copied from justelesRCP |
| `eruda/eruda.js` | eruda on-screen console, loaded only on `?debug=1` (`/debug.js`) | 3.4.3 | MIT | `curl -fsSL https://cdn.jsdelivr.net/npm/eruda@3.4.3/eruda.js -o web/vendor/eruda/eruda.js` |
