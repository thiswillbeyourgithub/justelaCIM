# 0.3.1 (2026-12-24)

## Changed

- Search now matches the codes' titles only by default: synonym, inclusion, definition and exclusion rows no longer raise a code. The "Titles only" and "Group by category" options moved into a collapsed "Advanced" panel under the search box, left-aligned; untick "Titles only" there to get the full mode back. Both choices are remembered.
  - La recherche ne retient plus que les titres des codes par défaut : les synonymes, inclusions, définitions et exclusions ne font plus remonter un code. Les options « Titres seulement » et « Regrouper par catégorie » sont déplacées dans un panneau « Avancé » replié sous le champ de recherche, aligné à gauche ; décochez « Titres seulement » pour retrouver le mode complet. Les deux choix sont mémorisés.
- The search API defaults to titles only too: pass `title_only=0` for the full mode.
  - L'API de recherche utilise aussi les titres seuls par défaut : passez `title_only=0` pour le mode complet.
