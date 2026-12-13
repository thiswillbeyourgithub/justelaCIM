# /// script
# requires-python = ">=3.11"
# dependencies = ["click", "loguru"]
# ///
"""Turn the ATIH ClaML (French) and the WHO dump (English) into one record per CIM-10 code.

Inputs (see fetch_cim10_fr.py and fetch_who.py):

- `data/raw/atih/cim10fr_claml.xml`: the reference. Every code of the site comes
  from here, with its French title, definition, inclusions, exclusions, notes
  and modifiers.
- `data/raw/who/icd10_2019_en.jsonl`: the English titles and notes, merged in by
  code. Codes the ATIH added (e.g. F32.10, six characters) have no English
  version; the site then shows the French text.

Output: `dist/work/cim10.jsonl`, one record per chapter, block and category, in
the order of the printed classification:

    {"v": "cim10", "code": "F32", "kind": "category", "usage": None,
     "parent": "F30-F39", "path": ["V", "F30-F39"], "children": ["F32.0", ...],
     "title": {"fr": "Épisodes dépressifs", "en": "Depressive episode"},
     "definition": {"fr": "Dans les épisodes typiques ...", "en": "In typical ..."},
     "inclusions": {"fr": [{"text": "épisodes isolés de : dépression : psychogène", "refs": []}, ...],
                    "en": [{"text": "single episodes of: psychogenic depression", "refs": []}, ...]},
     "exclusions": {"fr": [{"text": "trouble (de) : dépressif récurrent",
                            "refs": [{"label": "F33.-", "code": "F33"}]}, ...],
                    "en": [{"text": "recurrent depressive disorder", "refs": []}, ...]},
     "notes": {"fr": [...], "en": [...]},
     "modifiers": [],  # see below
     "from_modifier": False, "frenchspecific": False, "in_who": True, "pmsi": None}

Every text item has the same shape, `{"text", "refs"}`: `text` is the label with
its bracketed code references taken out (so it can be embedded as plain
language), `refs` are those references, resolved to a code of the
classification when possible (`code` is None otherwise). For an exclusion, the
resolved refs are the codes it redirects to: the row "trouble dépressif
récurrent" will rank F33, labelled "à distinguer de F32" (see DESIGN.md).

The English exclusions of the WHO API carry no code, and the two languages do
not list the same items in the same order, so the FR and EN lists are kept
side by side instead of being zipped.

Modifiers: ClaML describes some extra characters once and attaches them to the
codes they extend, instead of listing every code. Two cases (details in
`parse_claml`):

- a 4th character on a three-character code (E10 + ".1" = E10.1 "avec
  acidocétose", F10 + ".2" = F10.2 "syndrome de dépendance") is expanded into
  real codes, flagged `"from_modifier": True`. They are standard WHO codes and
  must be searchable;
- an extra 5th or 6th character (the "localisation" of M00-M25: M00.0 + "1" =
  M00.01) is NOT expanded, that would add thousands of near-identical codes.
  It is kept on the code as a table:

    "modifiers": [{"title": "Les subdivisions suivantes ... localisation ...",
                   "options": [{"code": "0", "label": "Sièges multiples"}, ...]}]

An option whose composed code already exists as a real class is dropped, and
a modifier with no option left is dropped.

PMSI restrictions (`pmsi`) stay None until the ATIH publishes the file again.

Usage::

    uv run scripts/normalize_cim10.py

Written by Claude Code (Opus 5.5).
"""

from __future__ import annotations

import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import click
from loguru import logger

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fetch_who import dump_path  # noqa: E402
from lib.common import RAW, WORK, squash_spaces, write_jsonl  # noqa: E402

CLAML = RAW / "atih" / "cim10fr_claml.xml"
WHO_DUMP = dump_path(tree="icd10", lang="en")
OUT = WORK / "cim10.jsonl"

# One CIM-10 code: a letter, two digits, then optionally a dot and up to three
# more characters (F32, F32.1, F32.10, S72.000). Blocks are two codes joined by
# a hyphen (F30-F39).
CODE = r"[A-Z]\d{2}(?:\.\d{1,3})?"
CODE_RE = re.compile(CODE)
RANGE_RE = re.compile(rf"({CODE})\s*[-–]\s*({CODE})")

# ClaML rubric kinds that become free-text notes on the code page. They are
# shown, not embedded: they are instructions to coders ("utiliser, au besoin,
# un code supplémentaire ..."), not ways of naming the disease.
NOTE_KINDS = {"note", "coding-hint", "text", "introduction", "footnote"}
USAGE_MARK = {"dagger": "†", "aster": "*"}


# --------------------------------------------------------------------------
# Labels
# --------------------------------------------------------------------------


def label_parts(label: ET.Element) -> tuple[str, list[dict]]:
    """Flatten a ClaML <Label> into plain text plus its code references.

    A label mixes text with <Fragment> (pieces of an indented list, read in
    sequence), <Para>, <Term class="tab"/> and <Reference> (a code in brackets).
    The references are pulled out of the text, so

        <Fragment type="list">trouble (de) :</Fragment>
        <Fragment type="list">dépressif récurrent<Reference code="F33">F33.-</Reference></Fragment>

    gives ("trouble (de) : dépressif récurrent", [{"label": "F33.-", "code_attr": "F33", ...}]).

    Parameters
    ----------
    label : ET.Element
        The <Label> element.

    Returns
    -------
    tuple[str, list[dict]]
        The text, and the raw references as dicts with keys `label` (as
        printed, with † or * when the reference has a usage), `code_attr`
        (the `code` attribute or None) and `usage`.
    """
    pieces: list[str] = []
    refs: list[dict] = []

    def walk(el: ET.Element) -> None:
        if el.text:
            pieces.append(el.text)
        for child in el:
            if child.tag == "Reference":
                shown = squash_spaces(child.text or "")
                mark = USAGE_MARK.get(child.get("usage") or "", "")
                if mark and not shown.endswith(mark):
                    shown += mark
                refs.append({"label": shown, "code_attr": child.get("code"), "usage": child.get("usage")})
            else:
                walk(child)
                # Fragments, paragraphs and tab stops are separate words when printed.
                pieces.append(" ")
            if child.tail:
                pieces.append(child.tail)

    walk(label)
    return squash_spaces("".join(pieces)), refs


def resolve_ref(*, label: str, code_attr: str | None, known: set[str], ancestors: dict[str, list[str]]) -> str | None:
    """Find the class a printed reference points to.

    Tried in order, on concrete cases of the ATIH file:

    1. the printed text is a class: "F43.2", "F33.-" (the ".-" means "any
       subdivision of F33", so F33), "A17.0†";
    2. it starts with a range: "F10-F19 avec le quatrième caractère .7" is the
       block F10-F19. A range that is not a block ("J00-J22" spans three blocks)
       goes to the smallest class holding both ends (chapter X here), which is
       honest rather than precise;
    3. it starts with a code: "F91.- associé à ...";
    4. the `code` attribute (the ATIH sets it on some references);
    5. a code that only exists with a modifier ("M00.05") falls back to its
       longest known prefix (M00.0).

    Returns
    -------
    str or None
        The code, or None (e.g. "[Voir subdivisions en tête du groupe E10–E14]").
    """
    text = label.replace("†", "").replace("*", "").strip()
    text = re.sub(r"\.-$", "", text)
    if text in known:
        return text
    rng = RANGE_RE.match(text)
    if rng:
        block = f"{rng.group(1)}-{rng.group(2)}"
        if block in known:
            return block
        start, end = rng.group(1), rng.group(2)
        if start in known and end in known:
            end_line = set(ancestors[end]) | {end}
            for cand in [start, *reversed(ancestors[start])]:
                if cand in end_line:
                    return cand
    first = CODE_RE.match(text)
    candidates = [first.group(0)] if first else []
    if code_attr:
        candidates.append(code_attr)
    for cand in candidates:
        if cand in known:
            return cand
    for cand in candidates:
        while "." in cand and len(cand) > 4:
            cand = cand[:-1].rstrip(".")
            if cand in known:
                return cand
    return None


# --------------------------------------------------------------------------
# ClaML
# --------------------------------------------------------------------------


def empty_record(*, code: str, kind: str, parent: str | None) -> dict:
    """A record with every field present and empty, so consumers never test for keys."""
    return {
        "v": "cim10",
        "code": code,
        "kind": kind,
        "usage": None,
        "parent": parent,
        "path": [],
        "children": [],
        "title": {"fr": None, "en": None},
        "definition": {"fr": None, "en": None},
        "inclusions": {"fr": [], "en": []},
        "exclusions": {"fr": [], "en": []},
        "notes": {"fr": [], "en": []},
        "modifiers": [],
        "from_modifier": False,
        "frenchspecific": False,
        "in_who": False,
        "pmsi": None,
    }


def read_rubrics(el: ET.Element, rec: dict) -> None:
    """Fill the French text fields of `rec` from the <Rubric> children of `el`.

    Used for both <Class> and <ModifierClass>, which carry the same rubrics.
    References stay raw here (`code_attr`), they are resolved once every code
    is known.

    A definition that starts with "Les subdivisions suivantes" is a list of
    optional extra characters printed inside the definition (F10.0 lists its
    5th characters "0 sans complication, 1 avec traumatismes ..."). It is moved
    to the notes: shown on the page, but kept out of the definition that gets
    embedded, where it would only add noise.
    """
    definitions: list[str] = []
    for rub in el.findall("Rubric"):
        kind = rub.get("kind")
        for lab in rub.findall("Label"):
            text, refs = label_parts(lab)
            item = {"text": text, "refs": refs}
            if kind == "preferred":
                rec["title"]["fr"] = text
            elif kind == "definition" and text.startswith("Les subdivisions suivantes"):
                rec["notes"]["fr"].append({"kind": "text", **item})
            elif kind == "definition":
                definitions.append(text)
            elif kind == "inclusion":
                rec["inclusions"]["fr"].append(item)
            elif kind == "exclusion":
                rec["exclusions"]["fr"].append(item)
            elif kind in NOTE_KINDS:
                rec["notes"]["fr"].append({"kind": kind, **item})
    rec["definition"]["fr"] = " ".join(definitions) or None


def compose(*, code: str, suffix: str) -> str:
    """Append a modifier character to a code.

    ("E10", ".1") -> "E10.1", ("W00", "0") -> "W00.0", ("M00.0", "1") -> "M00.01".
    """
    if suffix.startswith(".") or "." in code:
        return code + suffix
    return f"{code}.{suffix}"


def join_title(*, parent: str, option: str) -> str:
    """Title of a code built from a modifier, in the WHO style "parent : option".

    The option's capital is lowered unless it starts an acronym:
    ("Diabète sucré de type 1", "Avec acidocétose") -> "Diabète sucré de type 1 : avec acidocétose".
    """
    if len(option) > 1 and option[1].islower():
        option = option[0].lower() + option[1:]
    return f"{parent} : {option}"


def parse_claml(path: Path) -> list[dict]:
    """Parse the ATIH ClaML into French records, in document order.

    Modifiers (see the module docstring) are applied with this rule: a
    <ModifiedBy> on a class applies to the leaves under it (to itself when it
    is a leaf), except below an <ExcludeModifier> for the same modifier. So the
    4th character of block E10-E14 reaches E10 ... E14, and the place of
    occurrence of chapter XX skips X60 (which excludes it). Then, per leaf:

    - on a three-character code, the options become real codes: E10 + ".1"
      gives E10.1, "Diabète sucré de type 1 : avec acidocétose". These are
      standard WHO codes that the ATIH file only describes through the
      modifier, and they must be searchable;
    - on a longer code, the options stay a table on the code (M00.0 + "1",
      the optional 5th character "localisation").

    Parameters
    ----------
    path : Path
        The ClaML XML file.

    Returns
    -------
    list[dict]
        One record per class and per expanded code, French fields filled,
        English empty.
    """
    root = ET.parse(path).getroot()

    # Modifiers first: classes refer to them by code.
    modifier_titles: dict[str, str] = {}
    for mod in root.iter("Modifier"):
        texts = [label_parts(lab)[0] for rub in mod.findall("Rubric") for lab in rub.findall("Label")]
        modifier_titles[mod.get("code")] = " ".join(t for t in texts if t)
    modifier_options: dict[str, list[dict]] = {}
    for opt in root.iter("ModifierClass"):
        suffix = (opt.get("code") or "").strip()
        rec = empty_record(code=suffix, kind="category", parent=None)
        read_rubrics(opt, rec)
        # The file holds a few placeholder entries (code ".0 ", label
        # "ModifierClass.0") that are not real options.
        if not rec["title"]["fr"] or rec["title"]["fr"].startswith("ModifierClass"):
            continue
        modifier_options.setdefault(opt.get("modifier"), []).append(rec)

    records: list[dict] = []
    declared: dict[str, list[str]] = {}
    excluded: dict[str, set[str]] = {}
    for cls in root.iter("Class"):
        code = cls.get("code")
        sup = cls.find("SuperClass")
        rec = empty_record(code=code, kind=cls.get("kind"), parent=sup.get("code") if sup is not None else None)
        rec["usage"] = cls.get("usage")
        rec["children"] = [s.get("code") for s in cls.findall("SubClass")]
        rec["frenchspecific"] = any(
            m.get("name") == "frenchspecific" and m.get("value") == "true" for m in cls.findall("Meta")
        )
        read_rubrics(cls, rec)
        declared[code] = [m.get("code") for m in cls.findall("ModifiedBy")]
        excluded[code] = {m.get("code") for m in cls.findall("ExcludeModifier")}
        records.append(rec)
    by_code = {r["code"]: r for r in records}

    # A few <SubClass> point to codes the file never defines (G82.9 in 2025).
    # They are dropped, so the tree only links to pages that exist.
    for rec in records:
        dangling = [c for c in rec["children"] if c not in by_code]
        if dangling:
            logger.warning(f"{rec['code']}: subclasses without a class, dropped: {dangling}")
            rec["children"] = [c for c in rec["children"] if c in by_code]

    # Spread each declared modifier down, honouring exclusions. A 4th-character
    # modifier (its code ends in "_4", or its options read ".0", ".1") stops at
    # the three-character codes, even those with children: N00-N08 gives N01 its
    # N01.0 ... N01.9 although the ATIH also lists N01.70 under N01. Any other
    # modifier goes down to the leaves.
    effective: dict[str, list[str]] = {}

    def is_fourth(mod: str) -> bool:
        return mod.endswith("_4") or any(o["code"].startswith(".") for o in modifier_options.get(mod, []))

    def spread(code: str, mod: str) -> None:
        if mod in excluded[code]:
            return
        rec = by_code[code]
        at_target = (rec["kind"] == "category" and len(code) == 3) if is_fourth(mod) else not rec["children"]
        if at_target:
            if mod not in effective.setdefault(code, []):
                effective[code].append(mod)
            return
        for child in rec["children"]:
            spread(child, mod)

    for rec in records:
        for mod in declared[rec["code"]]:
            spread(rec["code"], mod)

    # Apply: expand on three-character codes, table elsewhere. The new records
    # are inserted right after their parent so the document order still reads
    # like the printed classification.
    known = set(by_code)
    out: list[dict] = []
    for rec in records:
        out.append(rec)
        for mod in effective.get(rec["code"], []):
            options = [o for o in modifier_options.get(mod, []) if compose(code=rec["code"], suffix=o["code"]) not in known]
            if not options:
                continue
            if len(rec["code"]) == 3:
                created: dict[str, dict] = {}
                for opt in options:
                    new = json.loads(json.dumps(opt))  # deep copy: one option serves many codes
                    new["code"] = compose(code=rec["code"], suffix=opt["code"])
                    new["parent"] = rec["code"]
                    new["from_modifier"] = True
                    new["title"]["fr"] = join_title(parent=rec["title"]["fr"], option=opt["title"]["fr"])
                    known.add(new["code"])
                    created[new["code"]] = new
                    out.append(new)
                # Children the ATIH defined directly under the three-character
                # code move under the new 4th-character code they extend:
                # N01.70 goes from N01 to N01.7.
                kept = []
                for child in rec["children"]:
                    if child[:5] in created:
                        by_code[child]["parent"] = child[:5]
                        created[child[:5]]["children"].append(child)
                    else:
                        kept.append(child)
                rec["children"] = kept + list(created)
            else:
                rec["modifiers"].append(
                    {"title": modifier_titles.get(mod, ""),
                     "options": [{"code": o["code"], "label": o["title"]["fr"]} for o in options]}
                )
    records = out
    by_code = {r["code"]: r for r in records}

    # Last pass, once every code is known: ancestor paths and resolved references.
    ancestors: dict[str, list[str]] = {}
    for rec in records:
        line, cur = [], rec["parent"]
        while cur is not None:
            line.append(cur)
            cur = by_code[cur]["parent"] if cur in by_code else None
        ancestors[rec["code"]] = list(reversed(line))
    for rec in records:
        rec["path"] = ancestors[rec["code"]]
        for field in ("inclusions", "exclusions", "notes"):
            for item in rec[field]["fr"]:
                item["refs"] = [
                    {
                        "label": ref["label"],
                        "code": resolve_ref(
                            label=ref["label"], code_attr=ref["code_attr"], known=known, ancestors=ancestors
                        ),
                    }
                    for ref in item["refs"]
                ]
    return records


# --------------------------------------------------------------------------
# WHO English
# --------------------------------------------------------------------------


def load_who(path: Path) -> dict[str, dict]:
    """Read the WHO dump into code -> English fields.

    Returns
    -------
    dict[str, dict]
        Keys `title`, `definition`, `inclusions`, `exclusions`, `notes`, with
        the same item shape as the French side (refs always empty: the WHO
        labels carry no code links).
    """

    def items(entries: list[dict]) -> list[dict]:
        return [{"text": squash_spaces(e["label"]["@value"]), "refs": []} for e in entries or []]

    out: dict[str, dict] = {}
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            data = json.loads(line)["data"]
            code = data.get("code")
            if not code:  # the release root
                continue
            out[code] = {
                "title": squash_spaces(data["title"]["@value"]),
                "definition": squash_spaces(data["definition"]["@value"]) if "definition" in data else None,
                "inclusions": items(data.get("inclusion")),
                "exclusions": items(data.get("exclusion")),
                "notes": [{"kind": "note", **i} for i in items(data.get("note"))]
                + [{"kind": "coding-hint", **i} for i in items(data.get("codingHint"))],
            }
    return out


def merge_who(*, records: list[dict], who: dict[str, dict]) -> list[str]:
    """Copy the English fields onto the French records, in place.

    Returns
    -------
    list[str]
        WHO codes with no ATIH record. They are not added: the site follows the
        French PMSI edition, and these are mostly WHO updates the ATIH has not
        adopted (logged so they can be reviewed).
    """
    codes = set()
    for rec in records:
        codes.add(rec["code"])
        en = who.get(rec["code"])
        if en is None:
            continue
        rec["in_who"] = True
        rec["title"]["en"] = en["title"]
        rec["definition"]["en"] = en["definition"]
        for field in ("inclusions", "exclusions", "notes"):
            rec[field]["en"] = en[field]
    return sorted(set(who) - codes)


@click.command()
@click.option("--claml", type=click.Path(path_type=Path, exists=True), default=CLAML, show_default=True)
@click.option("--who", "who_path", type=click.Path(path_type=Path, exists=True), default=WHO_DUMP, show_default=True)
@click.option("--out", type=click.Path(path_type=Path), default=OUT, show_default=True)
def main(*, claml: Path, who_path: Path, out: Path) -> None:
    """Build dist/work/cim10.jsonl from the ClaML and the WHO dump."""
    records = parse_claml(claml)
    who_only = merge_who(records=records, who=load_who(who_path))

    kinds: dict[str, int] = {}
    for rec in records:
        kinds[rec["kind"]] = kinds.get(rec["kind"], 0) + 1
    excl = [i for r in records for i in r["exclusions"]["fr"]]
    unresolved = [i for i in excl if i["refs"] and not all(ref["code"] for ref in i["refs"])]
    logger.info(f"{len(records)} records {kinds}")
    logger.info(f"{sum(r['in_who'] for r in records)} with English from the WHO, "
                f"{sum(r['frenchspecific'] for r in records)} flagged frenchspecific")
    logger.info(f"{len(excl)} FR exclusions, {sum(bool(i['refs']) for i in excl)} with a code, "
                f"{len(unresolved)} with a reference that did not resolve")
    for item in unresolved[:10]:
        logger.debug(f"unresolved: {item}")
    logger.info(f"{sum(r['from_modifier'] for r in records)} codes expanded from a 4th-character modifier, "
                f"{sum(bool(r['modifiers']) for r in records)} codes with an extra-character table")
    if who_only:
        logger.warning(f"{len(who_only)} WHO codes not in the ATIH file, e.g. {who_only[:12]}")
    n = write_jsonl(out, records)
    logger.info(f"wrote {n} records to {out}")


if __name__ == "__main__":
    main()
