"""Tests of scripts/normalize_cim10.py on a tiny hand-written ClaML.

The fixture mimics, in a few classes, every ATIH construct the normalizer has
to handle: list fragments, references with and without a `code` attribute, a
range that is not a block, a 4th-character modifier on a block (expanded into
codes, with a direct child re-parented), a 5th-character modifier (kept as a
table), an excluded modifier, a placeholder option and a dangling subclass.

Run with `uv run --with pytest --with click --with loguru pytest tests/`.

Written by Claude Code (Opus 5.5).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import normalize_cim10 as n

CLAML = """<?xml version="1.0" encoding="UTF-8"?>
<ClaML version="2.0.0">
  <Modifier code="S04E10_4"><SubClass code=".0"/><SubClass code=".1"/></Modifier>
  <ModifierClass code=".0" modifier="S04E10_4">
    <Rubric kind="preferred"><Label xml:lang="fr">Avec coma</Label></Rubric>
  </ModifierClass>
  <ModifierClass code=".1" modifier="S04E10_4">
    <Rubric kind="preferred"><Label xml:lang="fr">Avec acidocétose</Label></Rubric>
    <Rubric kind="inclusion"><Label xml:lang="fr">acidose diabétique</Label></Rubric>
  </ModifierClass>
  <ModifierClass code=".0 " modifier="S04E10_4">
    <Rubric kind="preferred"><Label xml:lang="fr">ModifierClass.0</Label></Rubric>
  </ModifierClass>
  <Modifier code="S13M00_5">
    <Rubric kind="text"><Label xml:lang="fr">Localisation</Label></Rubric>
  </Modifier>
  <ModifierClass code="0" modifier="S13M00_5">
    <Rubric kind="preferred"><Label xml:lang="fr">Sièges multiples</Label></Rubric>
  </ModifierClass>
  <ModifierClass code="1" modifier="S13M00_5">
    <Rubric kind="preferred"><Label xml:lang="fr">Région scapulaire</Label></Rubric>
  </ModifierClass>

  <Class code="IV" kind="chapter">
    <SubClass code="E10-E14"/>
    <Rubric kind="preferred"><Label xml:lang="fr">Maladies endocriniennes</Label></Rubric>
  </Class>
  <Class code="E10-E14" kind="block">
    <SuperClass code="IV"/><SubClass code="E10"/><SubClass code="E11"/>
    <ModifiedBy code="S04E10_4"/>
    <Rubric kind="preferred"><Label xml:lang="fr">Diabète sucré</Label></Rubric>
  </Class>
  <Class code="E10" kind="category">
    <SuperClass code="E10-E14"/><SubClass code="E10.10"/><SubClass code="E10.99"/>
    <Rubric kind="preferred"><Label xml:lang="fr">Diabète sucré de type 1</Label></Rubric>
  </Class>
  <Class code="E10.10" kind="category">
    <Meta name="frenchspecific" value="true"/>
    <SuperClass code="E10"/>
    <Rubric kind="preferred"><Label xml:lang="fr">Diabète de type 1 avec acidocétose, sans coma</Label></Rubric>
  </Class>
  <Class code="E11" kind="category">
    <SuperClass code="E10-E14"/>
    <ExcludeModifier code="S04E10_4"/>
    <Rubric kind="preferred"><Label xml:lang="fr">Diabète sucré de type 2</Label></Rubric>
  </Class>

  <Class code="V" kind="chapter">
    <SubClass code="F30-F39"/>
    <Rubric kind="preferred"><Label xml:lang="fr">Troubles mentaux</Label></Rubric>
  </Class>
  <Class code="F30-F39" kind="block">
    <SuperClass code="V"/><SubClass code="F32"/><SubClass code="F33"/><SubClass code="F34"/>
    <Rubric kind="preferred"><Label xml:lang="fr">Troubles de l'humeur</Label></Rubric>
  </Class>
  <Class code="F32" kind="category">
    <SuperClass code="F30-F39"/>
    <Rubric kind="preferred"><Label xml:lang="fr">Épisodes dépressifs</Label></Rubric>
    <Rubric kind="definition"><Label xml:lang="fr">Abaissement de l'humeur.</Label></Rubric>
    <Rubric kind="inclusion"><Label xml:lang="fr">
      <Fragment type="list">épisodes isolés de :</Fragment>
      <Fragment type="list">réaction dépressive</Fragment>
    </Label></Rubric>
    <Rubric kind="exclusion"><Label xml:lang="fr">
      <Fragment type="list">trouble (de) :</Fragment>
      <Fragment type="list">dépressif récurrent<Reference class="in brackets" code="F33">F33.-</Reference></Fragment>
    </Label></Rubric>
    <Rubric kind="exclusion"><Label xml:lang="fr">humeur instable<Reference class="in brackets">F33-F34</Reference></Label></Rubric>
    <Rubric kind="exclusion"><Label xml:lang="fr">diabète<Reference class="in brackets" usage="dagger">E10.1</Reference></Label></Rubric>
  </Class>
  <Class code="F33" kind="category">
    <SuperClass code="F30-F39"/>
    <Rubric kind="preferred"><Label xml:lang="fr">Trouble dépressif récurrent</Label></Rubric>
  </Class>
  <Class code="F34" kind="category">
    <SuperClass code="F30-F39"/>
    <Rubric kind="preferred"><Label xml:lang="fr">Troubles de l'humeur persistants</Label></Rubric>
  </Class>

  <Class code="XIII" kind="chapter">
    <SubClass code="M00"/>
    <Rubric kind="preferred"><Label xml:lang="fr">Maladies ostéoarticulaires</Label></Rubric>
  </Class>
  <Class code="M00" kind="category">
    <SuperClass code="XIII"/><SubClass code="M00.0"/><SubClass code="M00.9"/>
    <Rubric kind="preferred"><Label xml:lang="fr">Arthrite à bactéries pyogènes</Label></Rubric>
  </Class>
  <Class code="M00.0" kind="category">
    <SuperClass code="M00"/>
    <ModifiedBy code="S13M00_5"/>
    <Rubric kind="preferred"><Label xml:lang="fr">Arthrite et polyarthrite à staphylocoques</Label></Rubric>
  </Class>
</ClaML>
"""

WHO = [
    {"code": "F32", "title": {"@value": "Depressive episode"},
     "exclusion": [{"label": {"@value": "recurrent depressive disorder"}}]},
    {"code": "E10.1", "title": {"@value": "Type 1 diabetes mellitus with ketoacidosis"}},
    {"code": "U99", "title": {"@value": "Only at the WHO"}},
]


@pytest.fixture(scope="module")
def records(tmp_path_factory: pytest.TempPathFactory) -> dict[str, dict]:
    """Parse the fixture once and merge the WHO side, keyed by code."""
    tmp = tmp_path_factory.mktemp("claml")
    claml = tmp / "claml.xml"
    claml.write_text(CLAML, encoding="utf-8")
    who = tmp / "who.jsonl"
    who.write_text("".join(json.dumps({"uri": "x", "data": d}) + "\n" for d in WHO), encoding="utf-8")
    recs = n.parse_claml(claml)
    n.merge_who(records=recs, who=n.load_who(who))
    return {r["code"]: r for r in recs}


def test_fragments_are_joined_and_references_pulled_out(records: dict[str, dict]) -> None:
    f32 = records["F32"]
    assert f32["inclusions"]["fr"] == [{"text": "épisodes isolés de : réaction dépressive", "refs": []}]
    first = f32["exclusions"]["fr"][0]
    assert first["text"] == "trouble (de) : dépressif récurrent"
    # "F33.-" means any subdivision of F33, so the redirection goes to F33.
    assert first["refs"] == [{"label": "F33.-", "code": "F33"}]


def test_range_that_is_not_a_block_goes_to_the_common_ancestor(records: dict[str, dict]) -> None:
    # F33-F34 is not a block of the fixture: the smallest class holding both is F30-F39.
    assert records["F32"]["exclusions"]["fr"][1]["refs"] == [{"label": "F33-F34", "code": "F30-F39"}]


def test_dagger_reference_shows_its_mark_and_resolves_to_an_expanded_code(records: dict[str, dict]) -> None:
    assert records["F32"]["exclusions"]["fr"][2]["refs"] == [{"label": "E10.1†", "code": "E10.1"}]


def test_fourth_character_modifier_on_a_block_becomes_real_codes(records: dict[str, dict]) -> None:
    e101 = records["E10.1"]
    assert e101["from_modifier"] is True
    assert e101["parent"] == "E10"
    assert e101["path"] == ["IV", "E10-E14", "E10"]
    assert e101["title"]["fr"] == "Diabète sucré de type 1 : avec acidocétose"
    assert e101["inclusions"]["fr"] == [{"text": "acidose diabétique", "refs": []}]
    # The placeholder option ".0 " / "ModifierClass.0" is not a code.
    assert records["E10"]["children"] == ["E10.0", "E10.1"]


def test_child_defined_under_the_three_character_code_is_reparented(records: dict[str, dict]) -> None:
    # The ATIH lists E10.10 under E10; once E10.1 exists it belongs there.
    assert records["E10.10"]["parent"] == "E10.1"
    assert records["E10.1"]["children"] == ["E10.10"]
    assert records["E10.10"]["path"] == ["IV", "E10-E14", "E10", "E10.1"]


def test_dangling_subclass_is_dropped(records: dict[str, dict]) -> None:
    assert "E10.99" not in records
    assert "E10.99" not in records["E10.1"]["children"] + records["E10"]["children"]


def test_excluded_modifier_does_not_apply(records: dict[str, dict]) -> None:
    assert "E11.1" not in records
    assert records["E11"]["children"] == []


def test_fifth_character_modifier_stays_a_table(records: dict[str, dict]) -> None:
    assert "M00.01" not in records
    assert records["M00.0"]["modifiers"] == [
        {"title": "Localisation",
         "options": [{"code": "0", "label": "Sièges multiples"}, {"code": "1", "label": "Région scapulaire"}]}
    ]


def test_who_english_is_merged_by_code(records: dict[str, dict]) -> None:
    assert records["F32"]["title"] == {"fr": "Épisodes dépressifs", "en": "Depressive episode"}
    assert records["F32"]["exclusions"]["en"] == [{"text": "recurrent depressive disorder", "refs": []}]
    assert records["E10.1"]["in_who"] is True
    # An ATIH-only code has no English: the site falls back to French.
    assert records["E10.10"]["in_who"] is False
    assert records["E10.10"]["frenchspecific"] is True
    assert records["E10.10"]["title"]["en"] is None


@pytest.mark.parametrize(
    ("label", "code_attr", "expected"),
    [
        ("F33.-", None, "F33"),
        ("F30-F39 avec le quatrième caractère .7", None, "F30-F39"),
        ("F32.05", None, "F32"),  # unknown subdivision: longest known prefix
        ("[Voir subdivisions en tête du groupe E10–E14]", "S04E10_4", None),
    ],
)
def test_resolve_ref(records: dict[str, dict], label: str, code_attr: str | None, expected: str | None) -> None:
    ancestors = {c: r["path"] for c, r in records.items()}
    assert n.resolve_ref(label=label, code_attr=code_attr, known=set(records), ancestors=ancestors) == expected


def test_compose_and_title() -> None:
    assert n.compose(code="E10", suffix=".1") == "E10.1"
    assert n.compose(code="W00", suffix="0") == "W00.0"
    assert n.compose(code="M00.0", suffix="1") == "M00.01"
    assert n.join_title(parent="Diabète", option="Avec coma") == "Diabète : avec coma"
    assert n.join_title(parent="Infection", option="VIH") == "Infection : VIH"
