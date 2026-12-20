# CLAUDE.md

Instructions for coding agents working on justelaCIM. Read ARCHITECTURE.md first (map of every file, design decisions), and DESIGN.md for the history and the evaluation numbers.

## Conventions

- **No build step, no package manager for the front.** `web/` is vanilla ES modules, served as is. Third-party code is vendored under `web/vendor/` and pinned in `web/vendor/VERSIONS.md`, never loaded from a CDN. Since there is no linter, `python scripts/check_js.py` is the safety net for free variables.
- **CSP `default-src 'self'`** (sent by `docker/Caddyfile`): no inline scripts, no `on*=` attributes, no `eval` or `new Function`, no inline `style=` (use classes or CSSOM). A new origin has to be added to the CSP explicitly. The same applies to Playwright code: `page.evaluate` and `wait_for_function` take a function (`"() => ..."`), not a bare expression, or the CSP blocks them.
- **Python helpers are PEP 723 scripts** in `scripts/`, run with `uv run`, with click and loguru, type hints, NumPy-style docstrings and keyword arguments. `server/` is stdlib + numpy + snowballstemmer only.
- **Static first.** A feature that plain HTML written by `build_site.py` can carry goes there, and JS only adds behaviour. Code pages must keep working without JS.
- **Routing lives in `docker/Caddyfile` only.** `scripts/dev_server.py` parses it, so do not add routing logic to the dev server. Change the Caddyfile and extend `tests/test_dev_server.py`.
- **Copied files stay copies.** `web/js/tour/*`, `web/tour.css` and `scripts/check_js.py` come from neurarium, and `docker/web.Dockerfile` and `docker/entrypoint.sh` from justelesRCP. Fix them in a way that can be carried back, and tell the author so the sibling gets the same fix.
- **The encoder is never copied.** `scripts/embed.py` imports `../justelesRCP/src/onnx_embed.py` by path, so passage and query vectors come from the same code.
- **Privacy.** A search query must never be logged (not by `server/search.py`, not by Caddy, whose access log filter deletes `q`) and never sent to analytics. If you change what leaves the browser, update `web/_about.html` (both languages) and the "Privacy" section of both READMEs in the same commit.
- **No em-dashes** anywhere (code, comments, docs, commits).

## i18n

The UI is French and English. Every UI string lives in `web/strings.json` under both `fr` and `en`; a string with only one language is a bug (`tests/test_build_site.py` and `tests/js/` check the tables match). The French says "vous". Long prose (the About page) is written as two `lang` blocks in the template instead. Code, comments and developer docs are in English.

## Versioning

- `web/version.js` holds the only version string. Every shipped change bumps it (patch at least, semver otherwise) and adds `docs/changelog/<version>/changelog.md`: title `# <version> (YYYY-MM-DD)`, `##` sections, and each bullet followed by its French twin as a nested bullet (see `docs/changelog/0.1.0/`). `tests/test_version.py` refuses a version without its changelog.
- The bump is its own commit, separate from the feature commits.
- Changes made before a version is first deployed stay in that version.

## Tests

Run before committing anything non-trivial (the pre-push hook runs the first three):

```sh
uv run --with pytest --with click --with loguru --with numpy --with snowballstemmer pytest -q tests/
node --test tests/js/*.test.mjs
python scripts/check_js.py
```

**Any UI change** (HTML templates, CSS, `web/js/`, `web/strings.json`) is also checked with the headless tour walk, against the dev server running with the real CSP:

```sh
INDEX_DIR=$PWD/dist/index EMBED_URL=http://127.0.0.1:8461 uv run server/search.py &   # needs an encoder on 8461
uv run scripts/dev_server.py &
uv run scripts/tour_walk.py
```

After editing `web/`, refresh `dist/www/` with `uv run scripts/build_site.py --only F32.1` (copies the static files and rebuilds one page in about a second) instead of the full 46 s build.

**Any ranking change** (`server/ranking.py`, `scripts/rows.py`, the index) reports `uv run scripts/eval.py` numbers before and after, and updates the table in DESIGN.md.

A bug fix comes with a test that fails before the fix.

## Git

- Enable the hook once per clone: `git config core.hooksPath .githooks`. It refuses to push anything but `main` to `main`.
- Small commits, each one self-contained. Stage files by name (never `git add -A`: several agent sessions may share the tree).
- Update README.md, README.fr.md (in sync) and ARCHITECTURE.md in the same change as the code they describe.

## Docker

`docker` needs sudo here. Building images works (`sudo -n docker build`, `compose config`, `compose build`), but `docker run` does not, so a container is tested by a throwaway `docker build` whose last `RUN` starts the service and probes it. Real deployments go through `deploy.sh`, which the author runs.

Every env var is plumbed end to end: read by the code, passed to the container (`environment:` or `env_file:` in `docker/docker-compose.yml`), and documented in `docker/env.example` and, if user-visible, the READMEs.
