# Architecture

How justelaCIM is put together: a map of every tracked file, then the design decisions and why they were taken. DESIGN.md keeps the original plan and the Q&A it came from; this file describes what is actually there. Update it in the same change as the code it describes.

Written with Claude Code (Opus 5.5).

## The big picture

```
build time, local (RTX 3090 Ti)                              VPS
-------------------------------                              ---
ATIH ClaML  ─┐                                               ┌─ justelacim (Caddy, read-only)
WHO API     ─┼─ fetch_* ─> data/raw/                         │   serves dist/www/ (static)
WHO mapping ─┘     │                                         │   /api/search* ──┐
                   v                                         │                  v
         normalize_* ─> dist/work/<v>.jsonl, maps.json       └─ justelacim-search (server/search.py)
                   │                                              dist/index/ (bits + int8)
              rows.py ─> dist/work/rows_<v>.jsonl                      │ POST /api/sem/embed
                   │                                                   v
              embed.py ─> data/vectors/bakes_ignore_backups/    justelesrcp-embed (shared encoder,
                   │        (imports ../justelesRCP/src/onnx_embed.py)  other repo, network justeles-embed)
          build_index.py ─> dist/index/ + dist/work/neighbours.json
                   │
           build_site.py ─> dist/www/ (one HTML page + one Markdown twin per code)
                                 │
                            deploy.sh (rsync) ──────────────────────> ~/docker/justelacim
```

Sizes at version 0.1.0: CIM-10 has 13044 records and 51204 rows, CIM-11 has 37211 records and 279010 rows. `dist/index/` is 374 MB (int8 rows: 51 MB + 272 MB, binary rows: 6 MB + 34 MB, JSON metadata: 13 MB). `dist/www/` is about 100k files and 856 MB, and building it takes about 46 s.

## File map

### Root

| File | Role |
|---|---|
| `README.md`, `README.fr.md` | User-facing docs, English and French, kept in sync section by section. |
| `DESIGN.md` | The original plan and the Q&A decisions, plus the evaluation numbers. |
| `ARCHITECTURE.md` | This file. |
| `CLAUDE.md` | Conventions for coding agents: versioning, i18n, tests, what to run after a UI change. |
| `LICENSE` | AGPL v3. |
| `deploy.sh` | zsh deploy to the VPS: refuses a dirty tree, rebuilds `dist/www`, rsyncs, rebuilds the `search` image (the `web` one only with `--rebuild-web`, seeded from `justelesrcp-web` on a first deploy), restarts the containers, waits for healthchecks, compares public hashes, runs two searches. |
| `.gitignore` | `data/raw/`, `data/vectors/`, `dist/`, `docker/.env`, `/.env`. |
| `.githooks/pre-push` | Refuses to push anything but `main` to `main`, then runs `check_js.py`, the node tests and pytest. Enabled per clone with `git config core.hooksPath .githooks`. |
| `.github/dependabot.yml` | Weekly updates of the Docker base images and of `docker/requirements-search.txt`. |

### `scripts/`: build pipeline and tools

All Python scripts are PEP 723 (`uv run scripts/x.py`), with click and loguru.

| File | Role |
|---|---|
| `fetch_cim10_fr.py` | Downloads the ATIH CIM-10 FR (PMSI) ClaML zip into `data/raw/atih/`, logs its sha256. |
| `fetch_who.py` | Walks a WHO tree (ICD-10 2019 EN, ICD-11 MMS FR or EN) through the WHO ICD API v2, online (OAuth, `.env`) or `--local` (container), into `data/raw/who/<tree>_<release>_<lang>.jsonl`. Resumable. |
| `fetch_mappings.py` | Downloads the WHO `mapping.zip` and keeps the three 10 <-> 11 tables. |
| `run_icd_api.sh` | Optional: starts the WHO ICD-API container on 127.0.0.1 for `fetch_who.py --local`. |
| `normalize_cim10.py` | ATIH ClaML (French, the reference) + WHO dump (English titles) into `dist/work/cim10.jsonl`. Expands 4th-character modifier tables into real codes, and parses exclusion targets. |
| `normalize_cim11.py` | The two WHO MMS dumps into `dist/work/cim11.jsonl`, keyed by linearization id because blocks and residual categories have no code. |
| `normalize_maps.py` | The WHO tables into `dist/work/maps.json`, dropping targets that do not exist on either side. |
| `rows.py` | Cuts records into embeddable rows (`title`, `synonym`, `definition`, `exclusion`), with a hierarchy prefix. Exclusion rows are owned by their target code. |
| `embed.py` | Embeds the rows with `../justelesRCP/src/onnx_embed.py`, loaded by path, into `data/vectors/bakes_ignore_backups/<bake>/<v>.npy` (float16, 1024 dims). Gated on a digest of model, weights, prefix and texts. |
| `build_index.py` | The served index (`dist/index/<v>/`: `bits.npy`, `q8.npy`, `index.json`) and the precomputed neighbours of every code (`dist/work/neighbours.json`). |
| `build_site.py` | The static site `dist/www/`: landing, about, chapter grids, one page + Markdown twin per code, 404, `llms.txt`, `robots.txt`, sitemap index, `strings.js`, `changelog.json`. `--only CODE` rebuilds a few pages without wiping the tree. |
| `eval.py` | Recall@1/5/10 and MRR on `eval/queries.jsonl`, using the service's own `ranking.search`. Sweeps dims, BM25 weight, demotion, lexical pool. Measures the served titles-only mode by default, `--full` for the full mode. |
| `dev_server.py` | Serves `dist/www/` the way production Caddy does, by parsing `docker/Caddyfile`, and proxies `/api/search*` to a local `server/search.py`. |
| `tour_walk.py` | Headless Playwright walk of the guided tour against the dev server: every step reached with real input, clean end state, no console error. |
| `check_js.py` | Stdlib scope checker for `web/**/*.js`: reports identifiers no enclosing scope binds. Copied from neurarium. |
| `make_icons.sh` | Renders the PNG icons from `web/icons/icon.svg` and `web/og.png` from `web/og.svg` with rsvg-convert. |
| `lib/common.py` | Paths (`RAW`, `WORK`, `VECTORS`, `DIST`) and small helpers shared by the scripts. |
| `lib/who_api.py` | Minimal WHO ICD API v2 client (OAuth token, retries with backoff). |
| `lib/site.py` | Renders one code page: HTML body, Markdown twin, subtree. |
| `lib/changelog.py` | Compiles `docs/changelog/*/changelog.md` into the JSON the "What's new" popup reads. |

### `server/`: the search service

| File | Role |
|---|---|
| `search.py` | Stdlib HTTP service: `/api/search` (JSON), `/api/search.md` (Markdown for agents), `/api/health` (reachable only inside the compose network, for the healthcheck: Caddy does not proxy it). Bounded concurrency and queue (503 + `Retry-After` when full). Never logs the query. |
| `ranking.py` | The ranking core, shared by `search.py`, `build_index.py` and `eval.py` (see "Ranking" below). |
| `text.py` | Accent and case folding, shared by the service and the build scripts so both sides fold the same way. |

### `web/`: the static front

Copied as is into `dist/www/` by `build_site.py`, except the `_*.html` templates and `strings.json`, which it renders.

| File | Role |
|---|---|
| `_layout.html` | Shared chrome of every page: head (CSP-safe scripts only), header, footer, `<noscript>` agent note. |
| `_home.html` | Landing page body: search box, CIM-10 / CIM-11 choice, a collapsed "Advanced" `<details>` panel holding the "Group by category" and "Titles only" boxes, results, favourites, history, examples, chapter grid. |
| `_about.html` | About page, FR and EN blocks. Its privacy section and the README's say the same thing. |
| `strings.json` | Every UI string, FR and EN. Fills the HTML at build time and becomes `strings.js` for the JS. |
| `version.js` | `window.__APP_VERSION__`, the only place the version is written. |
| `theme.js` | Classic script in `<head>`: applies theme and language before first paint, then wires the two header buttons (theme cycle, FR/EN). |
| `site.js` | Module entry point of every page: wires the modules below. |
| `error-banner.js` | Red dismissible banners for every uncaught error and rejected promise. |
| `debug.js` | Loads the vendored eruda only with `?debug=1`. |
| `app-config.js` | Dev placeholder of `window.__APP_CONFIG__`; in production `docker/entrypoint.sh` renders it from the environment. |
| `style.css` | The one stylesheet: house tokens (light in `:root`, dark redefines only tokens), layout, components. |
| `tour.css` | The tour overlay styles, copied from neurarium with its tokens mapped to ours. |
| `manifest.webmanifest`, `icons/` | Installable app (no service worker). `icons/icon.svg` is the source of every PNG. |
| `og.svg`, `og.png` | The 1200x630 social card and its source. |
| `js/search.js` | Landing page: live search, URL state (`?q=&v=`, CIM-10 by default in every language), results nested under their top category (`groupResults`, the API's `group`) or flat, "Titles only" toggle (sends `title_only=1|0` explicitly, the API default being 1), favourites and history lists. |
| `js/page-actions.js` | The buttons the static pages carry: version slots, copy buttons, stars (delegated listeners, so results built later work too). |
| `js/store.js` | localStorage wrapper (try/catch for private mode), keys prefixed `cim_` (`cim_grouped`, `cim_title_only`, favourites, history). |
| `js/i18n.js` | `t(key)` over `window.__I18N__`, and the language switch. |
| `js/popup.js` | The shared `<dialog>` used by What's new, shortcuts and the DEV popup. |
| `js/whats-new.js` | Opens the changelog when the stored last-seen version is older than the current one. |
| `js/update-check.js` | Reloads (or offers to) when the deployed version is newer than the loaded one; never during the tour. |
| `js/shortcuts.js` | Opt-in single-key shortcuts and their help popup. |
| `js/dev-banner.js` | The DEV/WIP popup when `DEV=1`, with "restarted X ago". |
| `js/app-init.js` | Injects umami when `ANALYTICS_URL` is set; `window.trackEvent` is a no-op otherwise. |
| `js/tour-steps.js` | The guided tour's steps, owned by this site. |
| `js/tour/` | The app-agnostic tour engine (`index.js`, `layout.js`, `overlay.js`, `scroll.js`), copied from neurarium. |
| `vendor/` | Atkinson Hyperlegible Next (OFL) and eruda (MIT), pinned in `vendor/VERSIONS.md`. |

### `docker/`: production

| File | Role |
|---|---|
| `docker-compose.yml` | Two services: `web` (`justelacim`) and `search` (`justelacim-search`), both non-root, read-only, `cap_drop: ALL`, `no-new-privileges`, memory-capped, healthchecked; `web` bound to `127.0.0.1:${PORT:-8654}`, `search` also on the external `justeles-embed` network. |
| `web.Dockerfile` | Caddy built with the rate-limit module (xcaddy), plus the entrypoint. |
| `search.Dockerfile` | Python slim with numpy and snowballstemmer (pinned in `requirements-search.txt`); `server/` is a bind mount. |
| `requirements-search.txt` | The search service's two pinned dependencies, bumped by dependabot. |
| `Caddyfile` | Clean URLs (`/cim10/F32.1` -> `.html`), Markdown twins for agents (by `Accept` or User-Agent), `Link` and `Vary` headers, CSP and security headers (relaxed only for `?debug=1`), per-IP rate limit on `/api/*`, Markdown 404 for agents, access log without the `q` parameter. |
| `entrypoint.sh` | Stamps `STARTED_AT`, refuses a misconfigured `ANALYTICS_URL`, renders `/app-config.js` into a tmpfs, then execs Caddy. |
| `env.example` | Every setting, documented. Copied to `docker/.env` (gitignored) on the VPS. |
| `.dockerignore` | Deny-all allow-list (only `requirements-search.txt` is let in), so a new file, `docker/.env` included, never slips into an image by accident. Shipped by `deploy.sh` so the VPS build honours it too. |

### `tests/`, `eval/`, `docs/`

| File | Role |
|---|---|
| `tests/conftest.py` | Puts `scripts/` and `server/` on the import path. |
| `tests/test_normalize_cim10.py`, `test_normalize_cim11.py`, `test_normalize_maps.py` | Tiny hand-written ClaML and WHO dumps covering every construct the normalizers handle. |
| `tests/test_rows.py`, `test_embed.py`, `test_build_index.py`, `test_build_site.py` | Row cutting, the embed digest gate, neighbours, page rendering and the strings table. |
| `tests/test_ranking.py`, `test_search.py` | Ranking on a four-code index with obvious geometry; the service with a fake encoder (gate, queue, HTTP). |
| `tests/test_dev_server.py` | `dev_server.py` against the real `docker/Caddyfile`: the same table that was probed against real Caddy in docker. |
| `tests/test_version.py`, `test_changelog.py` | The version has its changelog; the changelog compiles. |
| `tests/js/*.test.mjs` | `node --test`: pure helpers, URL state, shortcuts, and every tour selector still exists in the landing page. |
| `eval/queries.jsonl` | 92 hand-written queries (FR and EN) with their expected codes. |
| `docs/changelog/<version>/changelog.md` | Release notes, each bullet in English and French. |
| `docs/screenshot.png` | README screenshot (shot-scraper, `?tour=0`). |

## Design decisions

### Ranking happens on the server, with the shared encoder

The browser downloads no vector: about 330k rows at 1024 dims would be hundreds of MB. The VPS already runs justelesRCP's encoder for psychiathèque, so the search service reaches it over the `justeles-embed` docker network (`POST /api/sem/embed {q, dim}`, base64 int8 back) and no second model sits in RAM. The corpus side is baked locally on the GPU with the same `onnx_embed.py`, imported by path rather than copied, so passage and query vectors cannot drift apart.

### Ranking: Hamming shortlist, int8 rescore, max-pool, BM25 blend

Per query (`server/ranking.py`), in the full mode (see "Title-only mode is the default" below for what the default changes):

1. The Hamming distance between the query's sign bits and every row's bits (`bits.npy`, 128 B per row) keeps the best 2000 rows. This is cheap enough to scan all 279k CIM-11 rows.
2. Those 2000 are rescored with the int8 vectors (`q8.npy`, memory-mapped, so only the shortlist is read from disk).
3. Rows are max-pooled per owner code, so one precise synonym is enough to raise its code. The pool keeps `max(top_k, 50)` codes, so a small `top_k` does not starve the BM25 blend of candidates.
4. Stemmed, accent-folded BM25 (French and English Snowball) over the whole classification adds its own best 50 codes, then `score = cosine + 0.2 * bm25 / best_bm25 - 0.1 * supplementary`. `supplementary` is 1 for the ICD-11 chapters that never stand alone (X extension codes, V functioning, 26 traditional medicine). Without the demotion, chapter X (18% of CIM-11 rows) filled the top of "dépression" with "Diminution de la pression".

Every constant was chosen with `scripts/eval.py`. The numbers are in DESIGN.md, and a ranking change has to report them again.

### Title-only mode is the default

Since 0.3.1 the ranking defaults to rows of kind `title` only (`ranking.search`'s `title_only=True`, the service's and the eval's default too, so the eval still measures what the site serves): synonym, inclusion, definition and exclusion rows are filtered out of the Hamming shortlist, and a separate BM25 index built on title texts only (`Index.bm25_title`) replaces the full one. `Index.is_title` (a per-row boolean mask) and `Index.bm25_title` are rebuilt from the rows on every load, so nothing extra is stored on disk. The full mode is opt-out: untick "Titles only" in the collapsed "Advanced" panel (localStorage `cim_title_only`, default true), pass `title_only=0` to the API, or `--full` to `scripts/eval.py`. Both modes' eval numbers are in DESIGN.md.

### Exclusions are rows owned by their target

"F32 excludes trouble de l'adaptation (F43.2)" means a reader typing "trouble de l'adaptation" wants F43.2. So the exclusion text becomes a row owned by F43.2 with `via: "F32"`, and the result shows "to tell apart from F32". F32 gains nothing from it. An exclusion without a resolvable target is shown on the page but not embedded.

### A static page per code, and neighbours computed at build time

Each code is a real HTML page (`/cim10/F32.1`), so it is crawlable, shareable, works without JS, and costs nothing at runtime. Its similar codes are computed once by `build_index.py` and written into the page, which is why there is no `/api/neighbours`. The cost is about 100k files. They are rsynced with `--checksum`, so a deploy only sends what changed.

### One Caddyfile, mirrored by the dev server

`scripts/dev_server.py` does not reimplement the routing: it parses `docker/Caddyfile` (proxied paths, security headers, agent matchers, Markdown 404) and applies it. A routing change is therefore made in one place and tested by `tests/test_dev_server.py`, whose table was first checked against real Caddy in a throwaway docker build. The tour walk runs against it with the real CSP, which is how it caught `page.evaluate` strings that needed `eval`.

### Agents get Markdown

A request with `Accept: text/markdown`, or from a known agent User-Agent (including curl and wget), gets the page's Markdown twin with `X-Robots-Tag: noindex`. `/` answers with `llms.txt`, and an unknown path gets a Markdown 404 that says how to report a problem. Browsers get HTML with a `Link: <...md>; rel=alternate` header. As a consequence, `curl https://cim.olicorne.org/cim10/F32.1` shows Markdown, so use a browser User-Agent to see the HTML.

### Privacy: the query is never logged

The search text has to reach the server, so the next best thing is to keep it nowhere. `search.py` logs no query, and Caddy's access log runs a filter that deletes the `q` parameter from the logged URI. umami receives page views and clicks, never the text.

### Installable, but no service worker

Search needs the server, and a precached copy of 100k pages would be absurd. So the manifest is there for "add to home screen", and offline support was deliberately left out.

### No build step for the front

Vanilla ES modules, vendored libraries, no bundler. Without a linter, `check_js.py` catches the one bug class a parse cannot see (a free variable), and the pre-push hook runs it.

### Copied code (kept in step by hand)

These files are copies, so a fix in one place has to be carried to the other:

- `web/js/tour/*` and `web/tour.css` (neurarium);
- `scripts/check_js.py` (neurarium; neurarium's copy lacks `PopStateEvent` in its globals);
- `docker/web.Dockerfile` and `docker/entrypoint.sh` (justelesRCP);
- the agent User-Agent list in `docker/Caddyfile` (justelesRCP, neurarium).
