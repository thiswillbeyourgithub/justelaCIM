"""Tests for scripts/normalize_cim11.py on a tiny pair of WHO dumps.

The fixture mimics the WHO API JSON-LD: a release root, one chapter, one block
without a code, a category with a residual "unspecified" child, an exclusion
pointing into the linearization, one pointing only to the Foundation, index
terms and a postcoordination axis.

Written by Claude Code (Opus 5.5).
"""

from __future__ import annotations

import json
from pathlib import Path

from normalize_cim11 import build_records, dangling_refs, entity_id, paragraphs, read_dump

MMS = "http://id.who.int/icd/release/11/2026-01/mms"


def lv(lang: str, text: str) -> dict:
    """A JSON-LD language value as the WHO sends it."""
    return {"@language": lang, "@value": text}


def dump(lang: str) -> dict[str, dict]:
    """Return id -> entity for one language (structure identical in both)."""
    fr = lang == "fr"
    t = (lambda f, e: lv(lang, f if fr else e))
    entities = {
        MMS: {"title": t("CIM-11", "ICD-11"), "child": [f"{MMS}/334423054"]},
        f"{MMS}/334423054": {
            "code": "06", "classKind": "chapter", "title": t("Troubles mentaux", "Mental disorders"),
            "parent": [MMS], "child": [f"{MMS}/76398729"],
        },
        f"{MMS}/76398729": {
            "code": "", "classKind": "block", "blockId": "BlockL1-6A6", "codeRange": "6A60-6A8Z",
            "title": t("Troubles de l'humeur", "Mood disorders"),
            "parent": [f"{MMS}/334423054"], "child": [f"{MMS}/578635574"],
        },
        f"{MMS}/578635574": {
            "code": "6A70", "classKind": "category",
            "title": t("Épisode dépressif unique", "Single episode depressive disorder"),
            "definition": t("Premier paragraphe.\r\nSecond   paragraphe.", "First.\r\nSecond."),
            "indexTerm": [
                {"label": t("Épisode dépressif unique", "Single episode depressive disorder")},
                {"label": t("dépression unipolaire, épisode unique", "unipolar depression, single episode")},
                {"label": t("Episode depressif unique", "single episode depressive disorder")},
            ],
            "exclusion": [
                {"label": t("Trouble de l'adaptation", "Adjustment disorder"),
                 "foundationReference": "http://id.who.int/icd/entity/264310751",
                 "linearizationReference": f"{MMS}/264310751"},
                {"label": t("Deuil", "Bereavement"),
                 "foundationReference": "http://id.who.int/icd/entity/1"},
            ],
            "codingNote": t("Ajouter un code de sévérité.", "Add a severity code."),
            "postcoordinationScale": [{
                "axisName": "http://id.who.int/icd/schema/associatedWith",
                "requiredPostcoordination": "false", "allowMultipleValues": "AllowAlways",
                "scaleEntity": [f"{MMS}/822487798"],
            }],
            "parent": [f"{MMS}/76398729"], "child": [f"{MMS}/578635574/unspecified"],
        },
        f"{MMS}/578635574/unspecified": {
            "code": "6A70.Z", "classKind": "category",
            "title": t("Épisode dépressif unique, sans précision", "Single episode depressive disorder, unspecified"),
            "parent": [f"{MMS}/578635574"],
        },
    }
    return {entity_id(uri): data for uri, data in entities.items()}


def records() -> dict[str, dict]:
    return {r["id"]: r for r in build_records(dumps={"fr": dump("fr"), "en": dump("en")})}


def test_entity_id():
    assert entity_id(MMS) == ""
    assert entity_id(f"{MMS}/578635574/other") == "578635574/other"
    assert entity_id("https://id.who.int/icd/release/11/2027-01/mms/42") == "42"


def test_tree_order_and_paths():
    recs = build_records(dumps={"fr": dump("fr"), "en": dump("en")})
    assert [r["code"] for r in recs] == ["06", "", "6A70", "6A70.Z"]
    z = recs[-1]
    assert z["path"] == ["334423054", "76398729", "578635574"]
    assert z["parent"] == "578635574"
    assert z["residual"] == "unspecified"
    assert recs[0]["parent"] is None


def test_block_keeps_range_without_code():
    block = records()["76398729"]
    assert block["kind"] == "block"
    assert block["code"] == ""
    assert block["code_range"] == "6A60-6A8Z"
    assert block["title"] == {"fr": "Troubles de l'humeur", "en": "Mood disorders"}


def test_synonyms_drop_title_and_accent_duplicates():
    rec = records()["578635574"]
    # The title and its unaccented twin are dropped, the real synonym is kept.
    assert rec["synonyms"]["fr"] == ["dépression unipolaire, épisode unique"]
    assert rec["synonyms"]["en"] == ["unipolar depression, single episode"]


def test_exclusions_point_to_linearization_ids():
    excl = records()["578635574"]["exclusions"]["fr"]
    assert excl == [
        {"text": "Trouble de l'adaptation", "refs": ["264310751"]},
        {"text": "Deuil", "refs": []},  # Foundation-only target: text kept, no link
    ]


def test_definition_keeps_paragraphs():
    rec = records()["578635574"]
    assert rec["definition"]["fr"] == "Premier paragraphe.\nSecond paragraphe."
    assert paragraphs(None) is None


def test_notes_and_postcoord():
    rec = records()["578635574"]
    assert rec["notes"]["en"] == [{"kind": "coding", "text": "Add a severity code.", "refs": []}]
    assert rec["postcoord"] == [
        {"axis": "associatedWith", "required": False, "multiple": "AllowAlways", "values": ["822487798"]}
    ]


def test_dangling_refs_lists_targets_outside_dump():
    dangling = dangling_refs(build_records(dumps={"fr": dump("fr"), "en": dump("en")}))
    assert ("578635574", "264310751") in dangling
    assert ("578635574", "822487798") in dangling


def test_missing_french_entity_falls_back_to_none(tmp_path: Path):
    fr = dump("fr")
    del fr["578635574/unspecified"]
    rec = {r["id"]: r for r in build_records(dumps={"fr": fr, "en": dump("en")})}["578635574/unspecified"]
    assert rec["title"]["fr"] is None
    assert rec["title"]["en"] == "Single episode depressive disorder, unspecified"
    assert rec["synonyms"]["fr"] == []


def test_read_dump_skips_torn_line(tmp_path: Path):
    path = tmp_path / "d.jsonl"
    lines = [json.dumps({"uri": f"{MMS}/1", "data": {"code": "1A00"}}), '{"uri": "torn']
    path.write_text("\n".join(lines))
    assert read_dump(path) == {"1": {"code": "1A00"}}
