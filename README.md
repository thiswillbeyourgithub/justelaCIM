# justelaCIM

[Version française](README.fr.md)

Search ICD-10 (CIM-10) and ICD-11 (CIM-11) in your own words. Type "ne dort plus et parle très vite" or "feels down all the time" and get codes ranked by closeness of meaning, not only by keyword matches. Every code has its own static page: French and English titles, definition, inclusions, exclusions (with links to where the excluded concept is coded), subcodes, the official WHO ICD-10 <-> ICD-11 mapping, and semantically similar codes. Served at [cim.olicorne.org](https://cim.olicorne.org), by [Olivier Cornelis](https://olicorne.org).

It is a sister site of [justelesRCP](https://justelesrcp.olicorne.org) and [psychiathèque](https://psychiatheque.olicorne.org), and shares their look and their text encoder (jina-embeddings-v5-text-small), so no second model runs on the server.

![Search results for "déprimé" in ICD-11](docs/screenshot.png)

Built with [Claude Code](https://claude.com/claude-code) (Opus 5.5) and Mistral Vibe.

## Quick start (local)

You need [uv](https://docs.astral.sh/uv/), node (for the JS tests only), a free [WHO ICD API account](https://icd.who.int/icdapi) and a checkout of [justelesRCP](https://github.com/thiswillbeyourgithub/justelesRCP) next to this one (`../justelesRCP`), whose `src/onnx_embed.py` is the encoder.

```sh
# 1. WHO credentials, gitignored
printf 'ICD_CLIENT_ID=...\nICD_CLIENT_SECRET=...\n' > .env

# 2. Download the sources (data/raw/, gitignored)
uv run scripts/fetch_cim10_fr.py              # ATIH CIM-10 FR (PMSI), ClaML
uv run scripts/fetch_who.py icd10 --lang en   # WHO ICD-10 2019, English titles
uv run scripts/fetch_who.py icd11 --lang fr   # WHO ICD-11 MMS
uv run scripts/fetch_who.py icd11 --lang en
uv run scripts/fetch_mappings.py              # WHO 10 <-> 11 tables

# 3. Normalize and cut into rows (dist/work/)
uv run scripts/normalize_cim10.py
uv run scripts/normalize_cim11.py
uv run scripts/normalize_maps.py
uv run scripts/rows.py

# 4. Embed (data/vectors/bakes_ignore_backups/, out of the backups). CPU works but
#    takes hours; on an NVIDIA GPU:
uv run --with nvidia-cudnn-cu12 --with nvidia-cublas-cu12 --with nvidia-cuda-runtime-cu12 \
  --with nvidia-cufft-cu12 --with nvidia-curand-cu12 scripts/embed.py --gpu --weights model.onnx

# 5. Build the search index and the static site
uv run scripts/build_index.py                 # dist/index/ + dist/work/neighbours.json
uv run scripts/build_site.py                  # dist/www/ (about 100k files)
```

Every step is gated on a content digest, so re-running it with nothing changed is cheap.

Then serve it the way production does, in three terminals:

```sh
# the encoder: justelesRCP's embed service, or any server speaking its wire format on 8461
INDEX_DIR=$PWD/dist/index EMBED_URL=http://127.0.0.1:8461 uv run server/search.py   # port 8653
uv run scripts/dev_server.py                                                        # http://127.0.0.1:8474
```

`scripts/dev_server.py` reads `docker/Caddyfile` and applies its rules (clean URLs, Markdown twins for agents, headers, CSP, 404s), proxying `/api/search` to the service. Without the search service, the pages, tree and code pages still work. Only the search box fails, with a red banner.

## Usage

- **Search**: type a description in French or English, pick ICD-10 or ICD-11 (ICD-10 by default in both languages; a search link always names its classification). A code (`F32.1`, `f321`, `6A70`) jumps to that code first. Results match the codes' titles only by default; each result says which text it matched on when it is not the title ("matched on synonym or inclusion: Déprimé SAI", in the full mode). An exclusion leads to the code it points to, shown as "to tell apart from". Results are grouped under their category by default (F41.0 and F41.2 under F41, categories ranked by their best result, codes inside in classification order). The collapsed "Advanced" panel under the search box holds two remembered choices: "Group by category" (untick for the flat ranking) and "Titles only" (untick to also match synonyms, inclusions and definitions).
- **Browse**: `/cim10/` and `/cim11/` list the chapters, and each code page shows its subtree. The tree is plain HTML, so it works without JS.
- **Code pages**: copy the code in one click, star it (favourites stay in your browser), follow the WHO mapping to the other version, or look at the similar codes, which are labelled as suggestions.
- **Landing page**: favourites, recent searches, example queries and the chapter grid.
- **Links**: the search, the version and the open code are in the URL, so any view can be shared.
- **Extras**: opt-in keyboard shortcuts (footer), a guided tour (`?tour=1`, or from About), and `?debug=1` for an on-screen console (eruda).
- **AI assistants**: [`/llms.txt`](https://cim.olicorne.org/llms.txt), a Markdown twin of every page (`Accept: text/markdown`, or any known agent User-Agent including curl), and `/api/search.md?q=...&v=cim10` (or `v=cim11`; CIM-10 when omitted). The API matches titles only by default; add `&title_only=0` for the full mode (synonyms, inclusions, definitions).

## Privacy

Kept identical to the About page (`web/_about.html`):

- The text you search is sent to the server, which turns it into a vector and compares it with the codes. It is neither stored nor logged: the Caddy access log drops the `q` parameter, and the search service never logs queries.
- Favourites, search history, the grouping and title-only choices, theme and language stay in your browser (localStorage) and are never sent.
- Cookieless audience measurement by a self-hosted umami instance (page views and a few clicks, never the text of your searches). It is disabled when `ANALYTICS_URL` is empty.

## Deploy

The VPS runs two hardened containers from `docker/` (non-root, read-only, `cap_drop: ALL`, `no-new-privileges`, memory ceilings, healthchecks):

- `justelacim`: Caddy with a rate-limit module. It serves `dist/www/`, sends the CSP and security headers, rate-limits `/api/*` per IP and proxies it to the search service. It is bound to `127.0.0.1:8654`, and TLS is terminated by the host's reverse proxy.
- `justelacim-search`: `server/search.py` with `dist/index/`. It sits on the compose network and on the external `justeles-embed` network, where it reaches justelesRCP's encoder (`EMBED_URL`, default `http://justelesrcp-embed:8461`).

```sh
VPS_USERNAME=... VPS_IP=... VPS_PORT=... ./deploy.sh            # rebuilds dist/www first
VPS_USERNAME=... VPS_IP=... VPS_PORT=... ./deploy.sh --no-build
VPS_USERNAME=... VPS_IP=... VPS_PORT=... ./deploy.sh --rebuild-web   # after a Caddy or plugin bump
```

`deploy.sh` refuses a dirty tree or Syncthing conflict files. It rsyncs `docker/`, `server/`, `dist/index/` and `dist/www/` to `~/docker/justelacim`, creates `docker/.env` from `env.example` and the `justeles-embed` network when they are missing, rebuilds the `search` image and restarts the containers, waits for both healthchecks, then compares the public files with the local ones and runs two searches. The `web` image (Caddy with the caddy-ratelimit plugin, compiled by xcaddy) is not rebuilt on an ordinary deploy, because that compile takes minutes on the VPS and can fail on a network hiccup: the first deploy reuses `justelesrcp-web`, built from the same recipe, and `--rebuild-web` forces a rebuild. Every setting is documented in [`docker/env.example`](docker/env.example).

## Tests

```sh
uv run --with pytest --with click --with loguru --with numpy --with snowballstemmer pytest -q tests/
node --test tests/js/*.test.mjs
python scripts/check_js.py          # free variables in the site's JS (there is no linter)
uv run scripts/tour_walk.py         # headless walk of the guided tour, needs dev_server.py running
```

`.githooks/pre-push` runs the first three, and refuses to push anything but `main` to `main`. Enable it once per clone with `git config core.hooksPath .githooks`.

## Code layout

```
scripts/   build pipeline (PEP 723, uv run), dev server, tour walk, JS checker
server/    the search service and its ranking (stdlib HTTP + numpy)
web/       static front: templates, CSS, vanilla JS modules, icons, vendored font and eruda
docker/    Dockerfiles, compose, Caddyfile, entrypoint, env.example
tests/     pytest (tests/*.py) and node --test (tests/js/)
eval/      hand-written queries with their expected codes, for scripts/eval.py
docs/      changelog per version, README screenshot
```

Every file is described in [ARCHITECTURE.md](ARCHITECTURE.md), and the decisions behind the design in [DESIGN.md](DESIGN.md).

## Known limits

<details>
<summary>Details</summary>

- **Not an official tool.** It is not affiliated with the WHO or the ATIH. Similar codes and "suggestion" mappings are computed and can be wrong, so always check a code in the official source.
- **Paraphrased clinical pictures are still missed.** Queries like "entend des voix" land on voice disorders, and "lave ses mains cent fois par jour" on hand conditions. The encoder matches words, not the clinical picture. On 92 hand-written queries, ICD-11 gets R@1 0.60 and R@10 0.81, ICD-10 R@1 0.55 and R@10 0.80 (see DESIGN.md, "Evaluation").
- **78 WHO-only ICD-10 codes are left out**, since the site follows the French PMSI edition. These are the U13-U49 reserved codes and B18.00/.09/.10/.19.
- **PMSI restrictions** (pills such as "not for main diagnosis") are not shown yet. They wait for the ATIH restrictions file.
- **Postcoordination is read-only.** The axes are listed, but there is no cluster builder.
- **Installable, not offline.** The site has a web manifest but no service worker, because search needs the server.
- **Heavy site.** The static site is about 100k files (856 MB, two pages per code), and the index is 374 MB on disk.

</details>

## Credits

- ICD-11 MMS and ICD-10 2019: World Health Organization, through the WHO ICD API. ICD-11 is licensed CC BY-ND 3.0 IGO and is shown unchanged.
- CIM-10 FR à usage PMSI: Agence technique de l'information sur l'hospitalisation (ATIH).
- The encoder: [jina-embeddings-v5-text-small-retrieval](https://huggingface.co/jinaai/jina-embeddings-v5-text-small-retrieval), run by justelesRCP.
- The font: [Atkinson Hyperlegible Next](https://www.brailleinstitute.org/freefont/) (Braille Institute, SIL OFL 1.1).
- [eruda](https://github.com/liriliri/eruda) (MIT), for `?debug=1`.
- The guided tour engine comes from [neurarium](https://github.com/thiswillbeyourgithub/neurarium).

Licence: [AGPL v3](LICENSE).
