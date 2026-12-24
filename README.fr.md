# justelaCIM

[English version](README.md)

Cherchez dans la CIM-10 et la CIM-11 avec vos propres mots. Tapez « ne dort plus et parle très vite » ou « feels down all the time » et obtenez des codes classés par proximité de sens, pas seulement par mots-clés. Chaque code a sa page statique : intitulés français et anglais, définition, inclusions, exclusions (avec un lien vers l'endroit où le concept exclu est codé), sous-codes, correspondance officielle CIM-10 <-> CIM-11 de l'OMS et codes proches par le sens. Servi sur [cim.olicorne.org](https://cim.olicorne.org), par [Olivier Cornelis](https://olicorne.org).

C'est un site frère de [justelesRCP](https://justelesrcp.olicorne.org) et de [psychiathèque](https://psychiatheque.olicorne.org), dont il reprend l'apparence et l'encodeur de texte (jina-embeddings-v5-text-small) : aucun second modèle ne tourne sur le serveur.

![Résultats de recherche pour « déprimé » en CIM-11](docs/screenshot.png)

Réalisé avec [Claude Code](https://claude.com/claude-code) (Opus 5.5) et Mistral Vibe.

## Démarrage rapide (en local)

Il vous faut [uv](https://docs.astral.sh/uv/), node (seulement pour les tests JS), un [compte gratuit à l'API ICD de l'OMS](https://icd.who.int/icdapi) et une copie de [justelesRCP](https://github.com/thiswillbeyourgithub/justelesRCP) à côté de celle-ci (`../justelesRCP`), dont `src/onnx_embed.py` est l'encodeur.

```sh
# 1. Identifiants OMS, ignorés par git
printf 'ICD_CLIENT_ID=...\nICD_CLIENT_SECRET=...\n' > .env

# 2. Télécharger les sources (data/raw/, ignoré par git)
uv run scripts/fetch_cim10_fr.py              # CIM-10 FR à usage PMSI de l'ATIH, ClaML
uv run scripts/fetch_who.py icd10 --lang en   # CIM-10 2019 de l'OMS, intitulés anglais
uv run scripts/fetch_who.py icd11 --lang fr   # CIM-11 MMS de l'OMS
uv run scripts/fetch_who.py icd11 --lang en
uv run scripts/fetch_mappings.py              # tables de correspondance 10 <-> 11 de l'OMS

# 3. Normaliser et découper en lignes (dist/work/)
uv run scripts/normalize_cim10.py
uv run scripts/normalize_cim11.py
uv run scripts/normalize_maps.py
uv run scripts/rows.py

# 4. Vectoriser (data/vectors/bakes_ignore_backups/, hors des sauvegardes). Le CPU
#    fonctionne mais prend des heures ; sur un GPU NVIDIA :
uv run --with nvidia-cudnn-cu12 --with nvidia-cublas-cu12 --with nvidia-cuda-runtime-cu12 \
  --with nvidia-cufft-cu12 --with nvidia-curand-cu12 scripts/embed.py --gpu --weights model.onnx

# 5. Construire l'index de recherche et le site statique
uv run scripts/build_index.py                 # dist/index/ + dist/work/neighbours.json
uv run scripts/build_site.py                  # dist/www/ (environ 100 000 fichiers)
```

Chaque étape est conditionnée par une empreinte du contenu : la relancer sans changement ne coûte presque rien.

Servez ensuite le site comme en production, dans trois terminaux :

```sh
# l'encodeur : le service d'embedding de justelesRCP, ou tout serveur qui parle son format sur 8461
INDEX_DIR=$PWD/dist/index EMBED_URL=http://127.0.0.1:8461 uv run server/search.py   # port 8653
uv run scripts/dev_server.py                                                        # http://127.0.0.1:8474
```

`scripts/dev_server.py` lit `docker/Caddyfile` et en applique les règles (URL sans extension, jumeaux Markdown pour les agents, en-têtes, CSP, pages 404), et transmet `/api/search` au service. Sans le service de recherche, les pages, l'arborescence et les pages de code fonctionnent toujours. Seul le champ de recherche échoue, avec un bandeau rouge.

## Utilisation

- **Recherche** : tapez une description en français ou en anglais, choisissez CIM-10 ou CIM-11 (CIM-10 par défaut dans les deux langues ; un lien de recherche nomme toujours sa classification). Un code (`F32.1`, `f321`, `6A70`) amène d'abord à ce code. Par défaut, seuls les titres des codes sont retenus ; chaque résultat indique sur quel texte il a été trouvé quand ce n'est pas le titre (« trouvé via synonyme ou inclusion : Déprimé SAI », en mode complet). Une exclusion amène au code vers lequel elle renvoie, affiché comme « à distinguer de ». Les résultats sont regroupés par défaut sous leur catégorie (F41.0 et F41.2 sous F41, catégories classées par leur meilleur résultat, codes dans l'ordre de la classification). Le panneau « Avancé » replié sous le champ de recherche contient deux choix mémorisés : « Regrouper par catégorie » (décochez pour le classement à plat) et « Titres seulement » (décochez pour retenir aussi les synonymes, inclusions et définitions).
- **Navigation** : `/cim10/` et `/cim11/` listent les chapitres, et chaque page de code montre sa sous-arborescence. L'arborescence est en HTML pur, elle fonctionne donc sans JS.
- **Pages de code** : copiez le code en un clic, mettez-le en favori avec l'étoile (les favoris restent dans votre navigateur), suivez la correspondance OMS vers l'autre version, ou regardez les codes proches, marqués comme suggestions.
- **Page d'accueil** : favoris, recherches récentes, exemples de requêtes et grille des chapitres.
- **Liens** : la recherche, la version et le code ouvert sont dans l'URL, donc chaque vue se partage par un lien.
- **Options** : raccourcis clavier activables (pied de page), visite guidée (`?tour=1`, ou depuis À propos), et `?debug=1` pour une console à l'écran (eruda).
- **Assistants IA** : [`/llms.txt`](https://cim.olicorne.org/llms.txt), un jumeau Markdown de chaque page (`Accept: text/markdown`, ou tout User-Agent d'agent connu, curl compris), et `/api/search.md?q=...&v=cim10` (ou `v=cim11` ; CIM-10 si absent). L'API ne retient que les titres par défaut ; ajoutez `&title_only=0` pour le mode complet (synonymes, inclusions, définitions).

## Vie privée

Identique à la page À propos (`web/_about.html`) :

- Le texte que vous cherchez est envoyé au serveur, qui le transforme en vecteur et le compare aux codes. Il n'est ni enregistré ni journalisé : le journal d'accès de Caddy retire le paramètre `q`, et le service de recherche ne journalise jamais les requêtes.
- Les favoris, l'historique de recherche, les choix de regroupement et de titres seulement, le thème et la langue restent dans votre navigateur (localStorage) et ne sont jamais envoyés.
- Mesure d'audience sans cookie par une instance umami auto-hébergée (pages vues et quelques clics, jamais le texte de vos recherches). Elle est désactivée quand `ANALYTICS_URL` est vide.

## Déploiement

Le VPS fait tourner deux conteneurs durcis définis dans `docker/` (non root, lecture seule, `cap_drop: ALL`, `no-new-privileges`, plafonds mémoire, healthchecks) :

- `justelacim` : Caddy avec un module de limitation de débit. Il sert `dist/www/`, envoie la CSP et les en-têtes de sécurité, limite `/api/*` par IP et le transmet au service de recherche. Il écoute sur `127.0.0.1:8654`, et le TLS est terminé par le reverse proxy de l'hôte.
- `justelacim-search` : `server/search.py` avec `dist/index/`. Il est sur le réseau compose et sur le réseau externe `justeles-embed`, où il joint l'encodeur de justelesRCP (`EMBED_URL`, par défaut `http://justelesrcp-embed:8461`).

```sh
VPS_USERNAME=... VPS_IP=... VPS_PORT=... ./deploy.sh            # reconstruit d'abord dist/www
VPS_USERNAME=... VPS_IP=... VPS_PORT=... ./deploy.sh --no-build
VPS_USERNAME=... VPS_IP=... VPS_PORT=... ./deploy.sh --rebuild-web   # après une mise à jour de Caddy ou du plugin
```

`deploy.sh` refuse un dépôt modifié ou des fichiers de conflit Syncthing. Il envoie par rsync `docker/`, `server/`, `dist/index/` et `dist/www/` dans `~/docker/justelacim`, crée `docker/.env` depuis `env.example` et le réseau `justeles-embed` s'ils manquent, reconstruit l'image `search` et relance les conteneurs, attend les deux healthchecks, puis compare les fichiers publics aux fichiers locaux et lance deux recherches. L'image `web` (Caddy avec le plugin caddy-ratelimit, compilé par xcaddy) n'est pas reconstruite lors d'un déploiement ordinaire, car cette compilation prend plusieurs minutes sur le VPS et peut échouer sur un simple aléa réseau : le premier déploiement réutilise `justelesrcp-web`, construite avec la même recette, et `--rebuild-web` force la reconstruction. Chaque réglage est documenté dans [`docker/env.example`](docker/env.example).

## Tests

```sh
uv run --with pytest --with click --with loguru --with numpy --with snowballstemmer pytest -q tests/
node --test tests/js/*.test.mjs
python scripts/check_js.py          # variables libres dans le JS du site (il n'y a pas de linter)
uv run scripts/tour_walk.py         # parcours headless de la visite guidée, avec dev_server.py lancé
```

`.githooks/pre-push` lance les trois premiers, et refuse de pousser autre chose que `main` vers `main`. Activez-le une fois par copie avec `git config core.hooksPath .githooks`.

## Organisation du code

```
scripts/   chaîne de construction (PEP 723, uv run), serveur de dev, parcours de la visite, vérificateur JS
server/    le service de recherche et son classement (HTTP de la stdlib + numpy)
web/       front statique : gabarits, CSS, modules JS sans framework, icônes, police et eruda embarquées
docker/    Dockerfiles, compose, Caddyfile, entrypoint, env.example
tests/     pytest (tests/*.py) et node --test (tests/js/)
eval/      requêtes écrites à la main avec leurs codes attendus, pour scripts/eval.py
docs/      notes de version par version, capture d'écran du README
```

Chaque fichier est décrit dans [ARCHITECTURE.md](ARCHITECTURE.md) (en anglais), et les choix de conception dans [DESIGN.md](DESIGN.md).

## Limites connues

<details>
<summary>Détails</summary>

- **Ce n'est pas un outil officiel.** Il n'est affilié ni à l'OMS ni à l'ATIH. Les codes proches et les correspondances « suggestion » sont calculés et peuvent être faux : vérifiez toujours un code dans la source officielle.
- **Les tableaux cliniques paraphrasés sont encore manqués.** Des requêtes comme « entend des voix » tombent sur les troubles de la voix, et « lave ses mains cent fois par jour » sur les affections de la main. L'encodeur rapproche des mots, pas un tableau clinique. Sur 92 requêtes écrites à la main, la CIM-11 obtient R@1 0,60 et R@10 0,81, la CIM-10 R@1 0,55 et R@10 0,80 (voir DESIGN.md, « Evaluation »).
- **78 codes CIM-10 propres à l'OMS sont exclus**, puisque le site suit l'édition française PMSI. Ce sont les codes réservés U13-U49 et B18.00/.09/.10/.19.
- **Les restrictions PMSI** (pastilles comme « interdit en diagnostic principal ») ne sont pas encore affichées. Elles attendent le fichier de restrictions de l'ATIH.
- **La postcoordination est en lecture seule.** Les axes sont listés, mais il n'y a pas d'outil de construction de groupes de codes.
- **Installable, pas hors ligne.** Le site a un manifeste web mais pas de service worker, car la recherche a besoin du serveur.
- **Site volumineux.** Le site statique fait environ 100 000 fichiers (856 Mo, deux pages par code), et l'index 374 Mo sur disque.

</details>

## Crédits

- CIM-11 MMS et CIM-10 2019 : Organisation mondiale de la santé, via l'API ICD de l'OMS. La CIM-11 est sous licence CC BY-ND 3.0 IGO et affichée sans modification.
- CIM-10 FR à usage PMSI : Agence technique de l'information sur l'hospitalisation (ATIH).
- L'encodeur : [jina-embeddings-v5-text-small-retrieval](https://huggingface.co/jinaai/jina-embeddings-v5-text-small-retrieval), servi par justelesRCP.
- La police : [Atkinson Hyperlegible Next](https://www.brailleinstitute.org/freefont/) (Braille Institute, SIL OFL 1.1).
- [eruda](https://github.com/liriliri/eruda) (MIT), pour `?debug=1`.
- Le moteur de la visite guidée vient de [neurarium](https://github.com/thiswillbeyourgithub/neurarium).

Licence : [AGPL v3](LICENSE).
