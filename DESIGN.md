# justelaCIM: design plan

Status: **implemented** (version 0.1.0, 2026-12-14). Written with Claude Code (Opus 5.5) from a Q&A session with the author on 2026-12-12, then kept as the record of why things are the way they are. The map of the files is in `ARCHITECTURE.md`; where this plan and the code disagree, the code and ARCHITECTURE.md win.

## What it is

justelaCIM is a site served at `cim.olicorne.org` for browsing the ICD-10 (CIM-10) and ICD-11 (CIM-11) classifications. You search in plain language ("ne dort plus et parle très vite") and get ranked codes, not keyword matches. It is a sister site of justelesRCP and psychiathèque (justelesdocs), so it reuses their look, conventions and **shared jina encoder**, the same way psychiathèque does.

## Decisions taken (Q&A of 2026-12-12)

| Topic | Decision |
|---|---|
| ICD-10 source | Both: ATIH CIM-10 FR à usage PMSI (French extended codes + PMSI restrictions) and WHO ICD-10 2019 EN |
| ICD-10 notes (inclusions, exclusions) | French from the ATIH ClaML file (labels, notes, French extensions, 4th/5th character tables), English merged from the WHO ICD-10 2019 API by code |
| ICD-11 source | WHO MMS linearization, FR + EN, with index terms (synonyms), definitions, inclusions, exclusions |
| WHO API access at build time | The online WHO API (`id.who.int`, free account, `ICD_CLIENT_ID` / `ICD_CLIENT_SECRET` in the gitignored root `.env`). It serves ICD-10 2019 EN and ICD-11 MMS FR + EN. The local `whoicd/icd-api` container (ICD-11 only) stays an option through `fetch_who.py --local` |
| Scope | Every chapter |
| Editions | Latest only (current ATIH year, latest MMS release), shown in the header. A yearly refresh script |
| ICD-10 <-> ICD-11 | WHO mapping tables, plus semantic neighbours shown as "suggestion", never as an official mapping |
| Ranking | Server side, like psychiathèque: the browser downloads no vector |
| Encoder | The shared justelesRCP encoder over the `justeles-embed` docker network. No new model in RAM on the VPS |
| Corpus embedding (bake) | Local, on the RTX 3090 Ti. `deploy.sh` ships the index |
| What is embedded | Title + synonyms/inclusions/index terms, definitions, hierarchy context, exclusions (as redirections, see below) |
| Lexical | Exact code jump (`F32`, `f32.1`, `6A70`, `6a70.0`) + accent-insensitive, FR+EN stemmed BM25 over the whole classification, blended into the semantic score |
| Results display | A 10 / 11 selector (state in the URL), the other version reachable through the mappings |
| Browse | Collapsible tree, one static page per code (crawlable, shareable), semantic neighbours on each code page |
| Code features | One-click copy, PMSI restriction pills, ICD-11 extension codes and postcoordination axes (read only), local favourites (stars) |
| Landing page | Search box, favourites, example queries, recent history, chapter grid |
| Search code reuse | A small CIM-specific service. Only `justelesRCP/src/onnx_embed.py` is imported (bake), nothing copied from psychiathèque |
| Options | SEO + social card, readable by agents (llms.txt, Markdown twins, `/api/search.md`), PWA without offline, opt-in keyboard shortcuts, `?debug=1` (eruda), DEV/WIP popup |
| Not wanted | "Copy logs" button, loading overlay |
| README | `README.md` in English + `README.fr.md` kept in sync, screenshot via shot-scraper |
| Name | Repo and site `justelaCIM` |

Everything in the `diy-webapp-pref` "Always" list applies without discussion: Atkinson Hyperlegible Next, the purple tokens, day/night toggle, FR/EN UI with "vous", version + changelog + "What's new", red error banners, stale-tab reload, state in the URL, accent-insensitive search, guided tour (engine + steps + anchor test + Playwright walk), umami injected at runtime, hardened Caddy container, CSP `default-src 'self'`, `deploy.sh`, pre-push hook, AGPL v3.

## The exclusions, concretely

A code carries two kinds of notes:

```python
{"code": "F32", "title": "Épisode dépressif",
 "inclusions": ["épisode isolé de réaction dépressive", "dépression psychogène"],
 # "these phrasings ARE coded here": treated as synonyms of F32
 "exclusions": [{"text": "trouble de l'adaptation", "target": "F43.2"},
                {"text": "trouble dépressif récurrent", "target": "F33"}]}
 # "these look alike but are NOT coded here, go to the target"
```

Each exclusion becomes its own row whose vector is the exclusion text, but whose **owner is the target code** (`F43.2`), with a `via: "F32"` tag. A query "trouble de l'adaptation" therefore raises F43.2, displayed with a note "à distinguer de : F32 Épisode dépressif". F32 itself gets nothing from that row. An exclusion without a resolvable target (free text such as "certains états infectieux") is displayed on the code page but not embedded.

## Data pipeline (build time, local)

```
scripts/fetch_cim10_fr.py   ATIH ClaML zip -> data/raw/atih/cim10fr_claml.xml
scripts/fetch_who.py        WHO API walk (icd10 en, icd11 fr/en) -> data/raw/who/<tree>_<release>_<lang>.jsonl
scripts/fetch_mappings.py   WHO mapping.zip -> data/raw/who/mapping/*.txt
scripts/normalize_cim10.py  -> dist/work/cim10.jsonl   one record per code, FR+EN merged
scripts/normalize_cim11.py  -> dist/work/cim11.jsonl   one record per entity, FR+EN merged
scripts/rows.py             -> dist/work/rows_{cim10,cim11}.jsonl   one record per embeddable row
scripts/embed.py            -> data/vectors/bakes_ignore_backups/<bake>/            imports ../justelesRCP/src/onnx_embed.py
scripts/normalize_maps.py   -> dist/work/maps.json   WHO 10<->11 mappings, targets checked
scripts/build_index.py      -> dist/index/ (service) + dist/work/neighbours.json
scripts/build_site.py       -> dist/www/ (static site, one page per code)
```

All are PEP 723 scripts run with `uv run`. Each step is content-hash gated (as in justelesdocs), so re-running with nothing changed is cheap. `data/raw/` and `data/vectors/` are gitignored downloads and bakes (the bakes in a `bakes_ignore_backups/` subfolder, out of the backups); `dist/` holds everything derived.

The ATIH ClaML defines many codes through modifier tables rather than explicit classes (E10 + ".1 avec acidocétose" gives E10.1, M00.0 + 5th character "1 Épaule..." gives M00.01). The normalizer expands the 4th-character tables into real records (titled "Diabète sucré de type 1 : avec acidocétose") so that every code the WHO lists exists; 5th-character tables stay as a table on the code page.

### Normalized record (one per code)

```python
{"v": "cim10", "code": "F32.1", "kind": "category",        # chapter | block | category
 "parent": "F32", "path": ["V", "F30-F39", "F32"], "children": [],
 "title": {"fr": "Épisode dépressif moyen", "en": "Moderate depressive episode"},
 "definition": {"fr": None, "en": None},
 "inclusions": {"fr": [{"text": ..., "refs": []}], "en": [...]},
 "exclusions": {"fr": [{"text": "trouble de l'adaptation (F43.2)", "refs": ["F43.2"]}], "en": [...]},
 "notes": {"fr": [{"kind": "note", "text": ..., "refs": []}], "en": [...]},
 "modifiers": [],               # 5th-character tables kept as tables
 "from_modifier": False, "frenchspecific": False, "in_who": True,
 "pmsi": None,                  # cim10 only, filled once the ATIH restrictions file is available
 "map": [{"to": "6A70.1", "kind": "who"}]}   # cim11 records also carry postcoordination axes
```

### Rows (what gets embedded)

One row per (code, text, language). With a hierarchy prefix so that short titles are not ambiguous:

```python
{"row": 81234, "owner": "6A70", "via": None, "lang": "fr", "kind": "synonym",
 "text": "Troubles mentaux > Troubles de l'humeur > Troubles dépressifs | dépression unipolaire, épisode unique"}
```

`kind` is one of `title`, `synonym` (inclusions + index terms), `definition`, `exclusion`. Ranking max-pools rows per owner code, so a query matching one precise synonym is enough to raise its code.

Rough size, to be measured at the first bake: ICD-11 MMS about 17k categories + about 100k index terms, ICD-10 about 42k codes with ATIH, times two languages, so in the order of 300k rows. At 1024 dims binary that is `300_000 * 128 B = 38 MB` resident, plus int8 rows memory-mapped from disk for rescoring (`300_000 * 1024 B = 300 MB` on disk, only the shortlist is read). If 1024 is too heavy, the bake drops to 512 dims (MRL) and the eval decides.

## Search service (VPS)

A small Python service (`server/search.py`, stdlib HTTP + numpy + snowballstemmer), one container on the compose network and on the external `justeles-embed` network. Per query:

1. Exact code? (`^[A-Z]\d\d(\.\d+)?$`, ICD-11 stem pattern, case-folded) -> that code first, then the semantic results.
2. `POST {EMBED_URL}/api/sem/embed {"q": ..., "dim": <index dims>}`, the same wire format psychiathèque uses.
3. Hamming pass over the binary rows of the selected version (`np.bitwise_count` on XOR), keep the best 2000 rows.
4. Rescore those rows with the int8 vectors (float query dot int8 row), max-pool per owner, keep the best 50 codes.
5. BM25 over the whole classification (accent and case folded, French and English Snowball stems, so `deprime` meets `déprimé` and `dépression` meets `dépressif`); its best 50 codes join the candidates with the cosine of their best row. Without this a one-word query failed on look-alikes: the encoder puts `varicelle` nearer to "Varices" (cosine 0.51) than to the title "Varicelle" (0.41).
6. `score = cosine + w * bm25 / best_bm25 - 0.1 * supplementary`, where `supplementary` is 1 for the ICD-11 chapters that never stand alone (X extension codes, V functioning, 26 traditional medicine). Chapter X alone is 18% of the ICD-11 rows and filled the top of `dépression` with "Diminution de la pression".
7. Return codes with the row that matched (so the UI can say "matched on synonym: dépression psychogène" or "à distinguer de F32").

`/api/neighbours?code=...` is precomputed at build time instead (top 10 per code, same version and other version), written into each code page, so it costs nothing at runtime.

The question is never logged and never sent to analytics. Rate limited per IP at the Caddy edge, body capped, bounded queue with 503 + `Retry-After`, as in psychiathèque.

## Site

Static, vanilla JS ES modules, no build step for the front. `build_site.py` writes:

- `/` landing (search, favourites, examples, history, chapters of the selected version);
- `/cim10/<code>` and `/cim11/<code>`: one static page per code (title FR/EN, path, children, inclusions, exclusions with links, definition, PMSI pills, postcoordination axes, WHO mapping, semantic neighbours, copy and star buttons) and its Markdown twin;
- `/cim10/` and `/cim11/`: the collapsible tree (static HTML `<details>`, so it works without JS and is crawlable);
- `sitemap.xml`, `robots.txt`, `llms.txt`, `og.png`.

Favourites and history live in localStorage only. Selected version, query and open code are in the URL.

## Evaluation

`eval/queries.jsonl`: a few dozen hand-written lay queries with their expected code(s), FR and EN, for example:

```python
{"q": "ne dort plus, parle très vite, dépense tout", "v": "cim11", "expect": ["6A60"]}
{"q": "trouble de l'adaptation", "v": "cim10", "expect": ["F43.2"]}   # exclusion redirection
{"q": "f32.1", "v": "cim10", "expect": ["F32.1"]}                     # exact code
```

`scripts/eval.py` reports recall@1/5/10 and MRR. It is used to choose the dims, the hierarchy prefix, the BM25 weight and whether definitions help or add noise. Every ranking change has to report its numbers.

Numbers at dim 1024 when steps 5 and 6 were added (2026-12-13, 92 queries):

| Configuration | cim10 R@1 / R@5 / R@10 / MRR | cim11 R@1 / R@5 / R@10 / MRR |
|---|---|---|
| Semantic only (w 0) | 0.57 / 0.70 / 0.80 / 0.64 | 0.56 / 0.69 / 0.71 / 0.62 |
| Before: shortlist BM25, w 0.1 | 0.50 / 0.70 / 0.80 / 0.61 | 0.58 / 0.71 / 0.73 / 0.65 |
| Now: w 0.2, demote 0.1, lexical 50 | 0.55 / 0.75 / 0.80 / 0.62 | 0.60 / 0.73 / 0.81 / 0.67 |

Numbers at dim 1024, w 0.2, demote 0.1, lexical 50, when titles-only became the default (2026-12-24, 92 queries, `uv run scripts/eval.py --dims 1024 --bm25 0.2` and the same with `--full`, same bake for both):

| Mode | cim10 R@1 / R@5 / R@10 / MRR | cim11 R@1 / R@5 / R@10 / MRR |
|---|---|---|
| Titles only (new default) | 0.50 / 0.61 / 0.70 / 0.56 | 0.54 / 0.69 / 0.71 / 0.59 |
| Full (`title_only=0`, `--full`) | 0.52 / 0.68 / 0.80 / 0.60 | 0.60 / 0.75 / 0.81 / 0.67 |

Titles-only costs recall on the hand-written set (cim10 R@5 0.61 against 0.68 in full mode): lay wordings like "essoufflement" or "tentative de suicide" only exist as synonyms or inclusions, so without them the encoder lands on looser title matches. The full-mode row above also drifted a little from the 2026-12-13 numbers (the bake was redone since); the two 2026-12-24 rows share one bake, so their comparison is fair. The default was kept anyway by the author, with the full mode one untick away.

What is still missed is mostly paraphrased clinical descriptions ("entend des voix" lands on voice disorders, "lave ses mains cent fois par jour" on hand conditions): the encoder matches words, not the clinical picture, and no lexical step can fix that.

## Deployment

`docker/` as in justelesdocs: `web` (Caddy, read-only, non-root, CSP, rate limits) + `search` (Python, read-only, on `justeles-embed`). `deploy.sh` (zsh, VPS vars from env, ControlMaster, dirty-tree refusal, rsync, public hash check). The caddy_global / VPS reverse proxy needs a `cim.olicorne.org` entry, which the author adds.

## Implementation order (one or more commits each)

1. Scaffolding: LICENSE, README stubs, CLAUDE.md, ARCHITECTURE.md, `.githooks`, dependabot, `version.js` + changelog 0.1.0, theme, i18n, header/about.
2. `fetch_cim10_fr.py`, `fetch_who.py`, `fetch_mappings.py` (`run_icd_api.sh` for the optional local container).
3. `normalize_cim10.py`, `normalize_cim11.py` + tests (the modifier expansion and the exclusion target parsing are the fragile parts).
4. `rows.py` + `embed.py` + first bake + `eval.py` with a baseline.
5. `server/search.py` + tests, then `dev_server.py`.
6. Front: landing, results, code pages, tree, favourites, history, copy, mappings, neighbours.
7. SEO, agents, PWA, shortcuts, debug, DEV popup, tour + its tests.
8. Docker, Caddyfile, `deploy.sh`, analytics plumbing, README screenshot.

## Open risks

- **ICD-10 in French**: settled, French comes entirely from the ATIH ClaML (2025 edition). 78 codes exist only at the WHO (U13-U49 reserved codes, B18.00/.09/.10/.19): they are left out, since the site follows the French PMSI edition, and logged by `normalize_cim10.py` and `normalize_maps.py` (their WHO correspondences are dropped with them).
- **Licences**: ICD-11 is CC BY-ND 3.0 IGO (attribution, no derivatives: we display it unchanged and say so in About). ICD-10 WHO and ATIH reuse terms to check and cite in About and README.
- **The shared encoder's load**: every query goes to justelesRCP's encoder, shared with psychiathèque. The rate limits must stay tight for that reason.
