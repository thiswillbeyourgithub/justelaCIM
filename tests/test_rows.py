"""Tests for scripts/rows.py on hand-written records.

Written by Claude Code (Opus 5.5).
"""

from __future__ import annotations

from rows import MAX_DEFINITION, embed_text, make_rows


def rec10(code: str, path: list[str], fr: str, en: str | None = None, **fields) -> dict:
    """A minimal CIM-10 record as normalize_cim10.py writes it."""
    base = {
        "v": "cim10", "code": code, "kind": "category", "path": path,
        "title": {"fr": fr, "en": en}, "definition": {"fr": None, "en": None},
        "inclusions": {"fr": [], "en": []}, "exclusions": {"fr": [], "en": []},
    }
    base.update(fields)
    return base


def tree10() -> list[dict]:
    return [
        rec10("V", [], "Troubles mentaux", kind="chapter"),
        rec10("F30-F39", ["V"], "Troubles de l'humeur", kind="block"),
        rec10("F32", ["V", "F30-F39"], "Épisodes dépressifs", "Depressive episode",
              inclusions={"fr": [{"text": "dépression réactionnelle", "refs": []}], "en": []},
              exclusions={"fr": [{"text": "trouble (de) : adaptation", "refs": [{"label": "F43.2", "code": "F43.2"}]},
                                 {"text": "certains états", "refs": [{"label": "X", "code": None}]}],
                          "en": [{"text": "adjustment disorder", "refs": []}]}),
        rec10("F43.2", ["V", "F40-F48", "F43"], "Troubles de l'adaptation",
              inclusions={"fr": [{"text": "Choc culturel", "refs": []}, {"text": "choc culturel", "refs": []}],
                          "en": []}),
    ]


def test_exclusion_row_is_owned_by_target():
    rows = list(make_rows(tree10()))
    excl = [r for r in rows if r["kind"] == "exclusion"]
    # The context is the TARGET's title, so the bare fragment is read as the concept it redirects to.
    assert excl == [{"owner": "F43.2", "via": "F32", "lang": "fr", "kind": "exclusion",
                     "text": "trouble (de) : adaptation", "context": "Troubles de l'adaptation"}]
    # The excluding code gets no row from it, and the unresolved one is not embedded.
    assert not any(r["owner"] == "F32" and "adaptation" in r["text"] for r in rows)


def test_title_context_is_two_nearest_ancestors_and_dedup_is_accent_case_insensitive():
    rows = [r for r in make_rows(tree10()) if r["owner"] == "F43.2" and r["lang"] == "fr" and not r["via"]]
    # F40-F48 and F43 are not records in this tiny tree: the context only uses known ancestors.
    assert [r["text"] for r in rows] == ["Troubles de l'adaptation", "Choc culturel"]
    assert [r["context"] for r in rows] == ["", "Troubles de l'adaptation"]  # no known ancestor
    f32 = next(r for r in make_rows(tree10()) if r["owner"] == "F32" and r["lang"] == "fr")
    assert f32["context"] == "Troubles mentaux > Troubles de l'humeur"
    assert embed_text(f32) == "Troubles mentaux > Troubles de l'humeur | Épisodes dépressifs"


def test_missing_language_has_no_title_row_but_context_falls_back():
    rows = [r for r in make_rows(tree10()) if r["lang"] == "en"]
    assert {r["owner"] for r in rows} == {"F32"}
    assert rows[0]["context"] == "Troubles mentaux > Troubles de l'humeur"  # French fallback


def test_long_definition_is_cut_on_a_word():
    words = "mot " * 1000
    rec = rec10("A00", [], "Choléra", definition={"fr": words.strip(), "en": None})
    definition = next(r for r in make_rows([rec]) if r["kind"] == "definition")
    assert len(definition["text"]) <= MAX_DEFINITION + 2
    assert definition["text"].endswith("mot …")


def test_cim11_rows_use_ids_and_skip_windows():
    def rec11(eid: str, kind: str, title: str, **fields) -> dict:
        base = {"v": "cim11", "id": eid, "code": "", "kind": kind, "path": [],
                "title": {"fr": title, "en": title}, "definition": {"fr": None, "en": None},
                "synonyms": {"fr": [], "en": []}, "inclusions": {"fr": [], "en": []},
                "exclusions": {"fr": [], "en": []}}
        base.update(fields)
        return base

    records = [
        rec11("1", "category", "Épisode dépressif unique", synonyms={"fr": ["dépression unipolaire"], "en": []},
              exclusions={"fr": [{"text": "Trouble de l'adaptation", "refs": ["2"]}], "en": []}),
        rec11("2", "category", "Trouble de l'adaptation"),
        rec11("3", "window", "Tumeurs du système nerveux"),
    ]
    rows = list(make_rows(records))
    assert {r["owner"] for r in rows} == {"1", "2"}
    assert {"owner": "1", "via": None, "lang": "fr", "kind": "synonym", "text": "dépression unipolaire",
            "context": "Épisode dépressif unique"} in rows
    assert any(r["owner"] == "2" and r["via"] == "1" and r["kind"] == "exclusion" for r in rows)


def test_other_context_modes():
    def ctx(mode: str, owner: str, kind: str) -> str:
        return next(r["context"] for r in make_rows(tree10(), context=mode) if r["owner"] == owner
                    and r["lang"] == "fr" and r["kind"] == kind)

    path = "Troubles mentaux > Troubles de l'humeur"
    assert ctx("owner", "F32", "synonym") == "Épisodes dépressifs"
    assert ctx("path", "F32", "synonym") == path
    assert ctx("path", "F43.2", "exclusion") == ""
    assert ctx("both", "F32", "synonym") == f"{path} > Épisodes dépressifs"
    assert ctx("both", "F32", "title") == path
    assert ctx("none", "F32", "title") == ""
