# /// script
# requires-python = ">=3.11"
# dependencies = ["click", "loguru"]
# ///
"""Cut the normalized records into embeddable rows.

Input: `dist/work/cim10.jsonl` and `cim11.jsonl`. Output:
`dist/work/rows_cim10.jsonl` and `rows_cim11.jsonl`, one row per
(code, language, piece of text)::

    {"row": 81234, "owner": "6A70", "via": None, "lang": "fr", "kind": "synonym",
     "text": "dépression unipolaire, épisode unique",
     "context": "Trouble dépressif, épisode unique"}

`owner` is the code for CIM-10 ("F32.1", "F30-F39", "V") and the
linearization id for CIM-11 ("578635574", see `normalize_cim11.py`). The search
max-pools rows per owner, so one precise synonym is enough to raise its code.

What becomes a row, and why
---------------------------
- `title`: every chapter, block and code, in each language that has one.
- `synonym`: CIM-10 inclusions ("Réaction de deuil" under F43.2), CIM-11 index
  terms and inclusions. They are how people actually phrase a diagnosis.
- `definition`: the WHO definition (CIM-10 has few, CIM-11 many), cut at
  `MAX_DEFINITION` characters: the opening sentences carry the meaning, and the
  long tails would cost bake time for little recall.
- `exclusion`: the "redirection" rows. F32 excludes "trouble (de) : adaptation
  (F43.2)"; that text becomes a row **owned by the target F43.2** with
  `via="F32"`, so a query "trouble de l'adaptation" raises F43.2 and the page
  shows "à distinguer de : F32". F32 itself gets nothing from it. Exclusions
  without a resolvable target are not embedded (still shown on the page). The
  WHO ICD-10 English exclusions carry no code, so CIM-10 exclusion rows exist
  in French only.

Not embedded: notes, coding hints, 5th-character tables, CIM-11 grouping
windows (they only gather cross references), postcoordination axes.

`context` is what the encoder reads before the text (see `context_for`). By
default ("owner") it is the owner's own title on every row but the title row,
which gets the titles of its two nearest ancestors instead. So the exclusion
fragment "os du nez" is embedded as "Fracture des os du crâne et de la face |
os du nez", and the title "Autres" under "Troubles anxieux" is not "Autres"
under "Fractures". Without it, such short fragments sat close to every query
and crowded out the right codes. eval.py on the 40 CIM-10 queries, dim 1024,
no BM25 (2026-12-13)::

    context   R@1   R@5   R@10  MRR   characters embedded
    path      0.42  0.62  0.80  0.53  7.1 M   (ancestors on own rows)
    owner     0.57  0.70  0.80  0.65  6.3 M   (the default)
    both      0.50  0.82  0.85  0.63  8.8 M   (ancestors > owner title)
    none      0.45  0.70  0.78  0.57  2.4 M

`embed_text` joins context and text; it is what `embed.py` feeds the encoder,
while the BM25 rescoring only looks at `text`.

Usage::

    uv run scripts/rows.py [--context owner|path|both|none]

Written by Claude Code (Opus 5.5).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Iterator

import click
from loguru import logger

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib.common import LANGS, VERSIONS, WORK, fold, read_jsonl, write_jsonl  # noqa: E402

MAX_DEFINITION = 1500
CONTEXT_DEPTH = 2
SEPARATOR = " | "
# What goes before the text of a row (see `context_for`). The default is the one
# eval.py measured best; the others stay selectable to re-run that comparison.
CONTEXT_MODES = ("path", "owner", "both", "none")
DEFAULT_CONTEXT = "owner"


def embed_text(row: dict) -> str:
    """Return the string the encoder sees for a row: "context | text", or the text alone.

    Exclusion rows have no context on purpose: their text already names the
    target concept, and the excluding code's hierarchy would point the vector
    at the wrong place.
    """
    return f"{row['context']}{SEPARATOR}{row['text']}" if row["context"] else row["text"]


def ref_targets(item: dict) -> list[str]:
    """Return the owner keys an exclusion item points to.

    CIM-10 refs are `{"label": "F33.-", "code": "F33"}` (code None when the
    reference did not resolve); CIM-11 refs are plain linearization ids.
    """
    out = []
    for ref in item["refs"]:
        target = ref.get("code") if isinstance(ref, dict) else ref
        if target:
            out.append(target)
    return out


def title_in(rec: dict, lang: str) -> str | None:
    """Title in `lang`, falling back to the other language (78 CIM-10 codes are English only)."""
    return rec["title"].get(lang) or next((rec["title"][l] for l in LANGS if rec["title"].get(l)), None)


def context_for(*, rec: dict, lang: str, kind: str, mode: str, by_key: dict) -> str:
    """The context prefix of a row of `kind` owned by `rec`, in `lang`.

    For F43.2 ("Troubles de l'adaptation", under "Troubles mentaux >
    Troubles névrotiques...") and its synonym row "Choc culturel":

    - "path":  "Troubles mentaux > Troubles névrotiques..." on own rows, nothing
      on exclusion rows (their text names the concept already);
    - "owner": the owner's title ("Troubles de l'adaptation") on every row but the
      title row, which keeps the path. A bare "os du nez" exclusion row thus
      becomes "Os du crâne et de la face | os du nez", which stops such short
      fragments from matching any query;
    - "both":  path then owner title on every row but the title row;
    - "none":  no context at all.
    """
    if mode == "none":
        return ""
    ancestors = [by_key[a] for a in rec["path"][-CONTEXT_DEPTH:] if a in by_key]
    path = " > ".join(t for a in ancestors if (t := title_in(a, lang)))
    if kind == "title" or mode == "path":
        return "" if kind == "exclusion" else path
    own = title_in(rec, lang) or ""
    return own if mode == "owner" else " > ".join(x for x in (path, own) if x)


def make_rows(records: list[dict], *, context: str = DEFAULT_CONTEXT) -> Iterator[dict]:
    """Yield the rows of one classification, without `row` numbers.

    Parameters
    ----------
    records : list[dict]
        Records of `cim10.jsonl` or `cim11.jsonl`.
    context : str
        One of `CONTEXT_MODES`, see `context_for`.

    Yields
    ------
    dict
        `{"owner", "via", "lang", "kind", "text", "context"}`, deduplicated per
        (owner, via, lang) on the folded text, so "Choc culturel" listed twice
        is embedded once.
    """
    key_of = (lambda r: r["id"]) if records and records[0]["v"] == "cim11" else (lambda r: r["code"])
    by_key = {key_of(r): r for r in records}
    seen: set[tuple] = set()

    def row(*, owner: str, via: str | None, lang: str, kind: str, text: str | None, context: str):
        if not text:
            return None
        sig = (owner, via, lang, fold(text))
        if sig in seen:
            return None
        seen.add(sig)
        return {"owner": owner, "via": via, "lang": lang, "kind": kind, "text": text, "context": context}

    for rec in records:
        if rec["kind"] == "window":
            continue
        key = key_of(rec)
        for lang in LANGS:
            pieces = [("title", rec["title"].get(lang))]
            pieces += [("synonym", s) for s in rec.get("synonyms", {}).get(lang, [])]
            pieces += [("synonym", i["text"]) for i in rec["inclusions"][lang]]
            definition = rec["definition"].get(lang)
            if definition and len(definition) > MAX_DEFINITION:
                definition = definition[:MAX_DEFINITION].rsplit(" ", 1)[0] + " …"
            pieces.append(("definition", definition))
            for kind, text in pieces:
                ctx = context_for(rec=rec, lang=lang, kind=kind, mode=context, by_key=by_key)
                if r := row(owner=key, via=None, lang=lang, kind=kind, text=text, context=ctx):
                    yield r
            for item in rec["exclusions"][lang]:
                for target in ref_targets(item):
                    if target in by_key and target != key:
                        ctx = context_for(rec=by_key[target], lang=lang, kind="exclusion", mode=context, by_key=by_key)
                        if r := row(owner=target, via=key, lang=lang, kind="exclusion", text=item["text"], context=ctx):
                            yield r


@click.command()
@click.option("--context", type=click.Choice(CONTEXT_MODES), default=DEFAULT_CONTEXT, show_default=True,
              help="Context prefix of each row, see context_for.")
def main(*, context: str) -> None:
    """Build dist/work/rows_<v>.jsonl for both classifications."""
    for v in VERSIONS:
        source = WORK / f"{v}.jsonl"
        if not source.exists():
            # Lets one classification move on while the other is still being fetched.
            logger.warning(f"{v}: {source} missing (run normalize_{v}.py), skipped")
            continue
        records = list(read_jsonl(source))
        rows = [{"row": n, **r} for n, r in enumerate(make_rows(records, context=context))]
        counts: dict[str, int] = {}
        for r in rows:
            counts[f"{r['lang']}/{r['kind']}"] = counts.get(f"{r['lang']}/{r['kind']}", 0) + 1
        chars = sum(len(embed_text(r)) for r in rows)
        logger.info(f"{v}: {len(rows)} rows from {len(records)} records, {chars / 1e6:.1f} M characters, "
                    f"{dict(sorted(counts.items()))}")
        write_jsonl(WORK / f"rows_{v}.jsonl", rows)


if __name__ == "__main__":
    main()
