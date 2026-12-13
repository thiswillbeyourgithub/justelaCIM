# /// script
# requires-python = ">=3.11"
# dependencies = ["click", "loguru"]
# ///
"""Normalize ICD-11 MMS into one record per entity, French and English merged.

Input: the two WHO API dumps written by `fetch_who.py icd11 --lang fr|en`
(`data/raw/who/icd11_<release>_<lang>.jsonl`, one line `{"uri", "data"}` per
linearization entity). Output: `dist/work/cim11.jsonl`, in tree order.

Why records are keyed by an id and not by the code
---------------------------------------------------
In ICD-11, blocks ("BlockL1-6A7", "Troubles de l'humeur") and grouping windows
have no code, and the residual categories ("6A70.Y" other specified, "6A70.Z"
unspecified) have no Foundation entity of their own. Every entity, however, has
a stable linearization URI. The id is that URI minus the release prefix:

    http://id.who.int/icd/release/11/2026-01/mms/578635574             -> "578635574"   (6A70)
    http://id.who.int/icd/release/11/2026-01/mms/578635574/unspecified -> "578635574/unspecified" (6A70.Z)

The same id appears in the exclusion targets (`linearizationReference`) and in
the WHO mapping tables, so the three sources join on it without any lookup by
title. The site still uses the code in its URLs whenever there is one.

Record shape (texts are per language, `refs` are ids)::

    {"v": "cim11", "id": "1024740497", "code": "6A70.7", "kind": "category",
     "block_id": None, "code_range": None, "residual": None,     # "other" | "unspecified"
     "parent": "578635574", "path": ["334423054", ..., "578635574"], "children": [],
     "title": {"fr": "Épisode dépressif unique, actuellement en rémission complète", "en": ...},
     "definition": {"fr": ..., "en": ...}, "long_definition": {"fr": None, "en": None},
     "synonyms": {"fr": ["dépression unipolaire, épisode unique", ...], "en": [...]},
     "inclusions": {"fr": [{"text": ..., "refs": []}], "en": [...]},
     "exclusions": {"fr": [{"text": "Trouble de l'adaptation", "refs": ["264310751"]}], "en": [...]},
     "elsewhere": {"fr": [...], "en": [...]},       # children shown here but coded elsewhere
     "notes": {"fr": [{"kind": "coding", "text": ..., "refs": []}], "en": [...]},
     "postcoord": [{"axis": "associatedWith", "required": False, "multiple": "AllowAlways",
                    "values": ["822487798"]}]}

`kind` is chapter, block, category or window (a WHO "grouping window": a node
that gathers cross references, e.g. "Tumeurs du système nerveux" under chapter
08). `synonyms` are the WHO index terms minus the ones equal to the title. The
two dumps share one tree (same URIs, same children), so the structure is taken
from the English dump and the French one only adds text; any difference is
logged.

Usage::

    uv run scripts/normalize_cim11.py

Written by Claude Code (Opus 5.5).
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import click
from loguru import logger

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fetch_who import dump_path  # noqa: E402
from lib.common import LANGS, WORK, fold, squash_spaces, write_jsonl  # noqa: E402

OUT = WORK / "cim11.jsonl"

# Everything up to and including "/mms/" is the release prefix. It is matched
# loosely (any release) so that tests and a future release need no change.
ID_RE = re.compile(r"^https?://id\.who\.int/icd/release/11/[^/]+/mms/?")


def entity_id(uri: str) -> str:
    """Return the release-independent id of a linearization URI ("" for the root).

    Parameters
    ----------
    uri : str
        E.g. "http://id.who.int/icd/release/11/2026-01/mms/578635574/other".

    Returns
    -------
    str
        E.g. "578635574/other".
    """
    return ID_RE.sub("", uri)


def value(field: dict | None) -> str | None:
    """Return the text of a JSON-LD language value `{"@language", "@value"}`, spaces squashed."""
    if not field or not field.get("@value"):
        return None
    return squash_spaces(field["@value"])


def paragraphs(field: dict | None) -> str | None:
    """Like `value`, but keep paragraph breaks: WHO definitions use CRLF between paragraphs.

    A definition such as "Cette section permet ...\\r\\nPour vous guider ..." is
    shown as two paragraphs on the code page, so newlines survive as "\\n" while
    spaces inside a line are squashed.
    """
    if not field or not field.get("@value"):
        return None
    lines = (squash_spaces(line) for line in field["@value"].splitlines())
    return "\n".join(line for line in lines if line) or None


def labelled(entries: list[dict] | None) -> list[dict]:
    """Turn WHO `[{"label", "linearizationReference"?}]` lists into `[{"text", "refs"}]`.

    An exclusion whose target exists only in the Foundation (no
    `linearizationReference`) keeps its text and gets no ref: there is no MMS
    page to point to.
    """
    out = []
    for entry in entries or []:
        text = value(entry.get("label"))
        if not text:
            continue
        ref = entry.get("linearizationReference")
        out.append({"text": text, "refs": [entity_id(ref)] if ref else []})
    return out


def read_dump(path: Path) -> dict[str, dict]:
    """Read a WHO dump into id -> raw entity data.

    A torn last line (fetch interrupted mid-write) is skipped with a warning:
    `fetch_who.py` refetches it on its next run, and the counts in the log make
    the gap visible.
    """
    out: dict[str, dict] = {}
    with path.open(encoding="utf-8") as fh:
        for n, line in enumerate(fh, 1):
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                logger.warning(f"{path.name}:{n}: torn line skipped")
                continue
            out[entity_id(row["uri"])] = row["data"]
    return out


def text_fields(data: dict) -> dict:
    """Extract the language-dependent fields of one entity in one language."""
    title = value(data.get("title"))
    synonyms: list[str] = []
    seen = {fold(title)} if title else set()
    for term in data.get("indexTerm") or []:
        text = value(term.get("label"))
        # The first index term is usually the title itself; the others are the
        # synonyms worth embedding ("dépression unipolaire", "SAI" variants...).
        if text and fold(text) not in seen:
            seen.add(fold(text))
            synonyms.append(text)
    notes = []
    if note := paragraphs(data.get("codingNote")):
        notes.append({"kind": "coding", "text": note, "refs": []})
    return {
        "title": title,
        "definition": paragraphs(data.get("definition")),
        "long_definition": paragraphs(data.get("longDefinition")),
        "synonyms": synonyms,
        "inclusions": labelled(data.get("inclusion")),
        "exclusions": labelled(data.get("exclusion")),
        "elsewhere": labelled(data.get("foundationChildElsewhere")),
        "notes": notes,
    }


def postcoord(data: dict) -> list[dict]:
    """List the postcoordination axes allowed on an entity (read-only on the site).

    `axisName` is a schema URI such as "http://id.who.int/icd/schema/hasSeverity";
    only its last segment is kept. The WHO sends booleans as strings ("false").
    """
    out = []
    for scale in data.get("postcoordinationScale") or []:
        out.append({
            "axis": scale["axisName"].rsplit("/", 1)[-1],
            "required": str(scale.get("requiredPostcoordination")).lower() == "true",
            "multiple": scale.get("allowMultipleValues"),
            "values": [entity_id(uri) for uri in scale.get("scaleEntity") or []],
        })
    return out


def build_records(*, dumps: dict[str, dict[str, dict]]) -> list[dict]:
    """Merge the per-language dumps into records, in tree order.

    Parameters
    ----------
    dumps : dict[str, dict[str, dict]]
        Language -> (id -> raw entity), as returned by `read_dump`. English
        gives the structure (it must be present); the other languages add text.

    Returns
    -------
    list[dict]
        One record per entity except the release root, depth first, children
        in WHO order, so that the file reads like the WHO browser.
    """
    base = dumps["en"]
    for lang, dump in dumps.items():
        if lang != "en" and dump.keys() != base.keys():
            logger.warning(f"{lang} dump differs from en: {len(dump.keys() - base.keys())} extra, "
                           f"{len(base.keys() - dump.keys())} missing ids")

    records: list[dict] = []
    # Explicit stack rather than recursion: the tree is shallow, but an explicit
    # stack keeps the order obvious (children pushed reversed, popped in order).
    root_children = [entity_id(u) for u in base[""].get("child", [])]
    stack: list[tuple[str, list[str]]] = [(c, []) for c in reversed(root_children)]
    while stack:
        eid, path = stack.pop()
        data = base.get(eid)
        if data is None:
            logger.warning(f"child {eid} listed but absent from the en dump")
            continue
        children = [entity_id(u) for u in data.get("child", [])]
        rec = {
            "v": "cim11",
            "id": eid,
            "code": data.get("code") or "",
            "kind": data.get("classKind"),
            "block_id": data.get("blockId"),
            "code_range": data.get("codeRange"),
            "residual": eid.rsplit("/", 1)[1] if "/" in eid else None,
            "parent": path[-1] if path else None,
            "path": path,
            "children": [c for c in children if c in base],
        }
        per_lang = {lang: text_fields(dump[eid]) if eid in dump else None for lang, dump in dumps.items()}
        for field in ("title", "definition", "long_definition"):
            rec[field] = {lang: (per_lang.get(lang) or {}).get(field) for lang in LANGS}
        for field in ("synonyms", "inclusions", "exclusions", "elsewhere", "notes"):
            rec[field] = {lang: (per_lang.get(lang) or {}).get(field, []) for lang in LANGS}
        rec["postcoord"] = postcoord(data)
        records.append(rec)
        stack.extend((c, [*path, eid]) for c in reversed(children))
    return records


def dangling_refs(records: list[dict]) -> list[tuple[str, str]]:
    """Return (owner id, ref) pairs whose ref is not a record (exclusions, elsewhere, postcoord)."""
    ids = {r["id"] for r in records}
    out = []
    for rec in records:
        refs = [ref for f in ("exclusions", "inclusions", "elsewhere") for lang in LANGS
                for item in rec[f][lang] for ref in item["refs"]]
        refs += [v for axis in rec["postcoord"] for v in axis["values"]]
        out += [(rec["id"], ref) for ref in dict.fromkeys(refs) if ref not in ids]
    return out


@click.command()
@click.option("--release", default=None, help="ICD-11 release of the dumps (default: the one fetch_who.py fetches).")
@click.option("--out", type=click.Path(path_type=Path), default=OUT, show_default=True)
def main(*, release: str | None, out: Path) -> None:
    """Build dist/work/cim11.jsonl from the French and English WHO dumps."""
    dumps = {}
    for lang in LANGS:
        path = dump_path(tree="icd11", lang=lang, release=release)
        if not path.exists():
            raise SystemExit(f"{path} missing: run `uv run scripts/fetch_who.py icd11 --lang {lang}` first")
        dumps[lang] = read_dump(path)
        logger.info(f"{path.name}: {len(dumps[lang])} entities")
    records = build_records(dumps=dumps)

    kinds: dict[str, int] = {}
    for rec in records:
        kinds[rec["kind"]] = kinds.get(rec["kind"], 0) + 1
    logger.info(f"{len(records)} records {kinds}, {sum(bool(r['code']) for r in records)} with a code")
    for lang in LANGS:
        logger.info(f"{lang}: {sum(bool(r['title'][lang]) for r in records)} titles, "
                    f"{sum(bool(r['definition'][lang]) for r in records)} definitions, "
                    f"{sum(len(r['synonyms'][lang]) for r in records)} synonyms, "
                    f"{sum(len(r['exclusions'][lang]) for r in records)} exclusions")
    dangling = dangling_refs(records)
    if dangling:
        logger.warning(f"{len(dangling)} refs to ids outside the dump, e.g. {dangling[:5]}")
    n = write_jsonl(out, records)
    logger.info(f"wrote {n} records to {out}")


if __name__ == "__main__":
    main()
