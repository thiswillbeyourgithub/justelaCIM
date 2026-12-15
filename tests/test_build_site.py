"""Tests for scripts/lib/site.py (page rendering) and the strings table it reads.

The records are hand-written in the shape normalize_cim10.py / normalize_cim11.py
write, with only the fields the renderers read.

Written by Claude Code (Opus 5.5).
"""

from __future__ import annotations

import json

import pytest

from lib.site import (
    STRINGS_FILE, Site, Strings, Version, bi, code_main, code_markdown, code_description,
    esc, head, md_escape, ref_pairs, subtree_depth, subtree_html,
)


def rec(v: str, key: str, kind: str, path: list[str], children: list[str], fr: str, en: str | None = None,
        **fields) -> dict:
    """A minimal record. CIM-10 keys are codes, CIM-11 keys are linearization ids."""
    base = {"v": v, "kind": kind, "path": path, "children": children, "title": {"fr": fr, "en": en}}
    if v == "cim10":
        base["code"] = key
    else:
        base["id"] = key
        base["code"] = fields.pop("code", None)
    base.update(fields)
    return base


@pytest.fixture(scope="module")
def strings() -> Strings:
    return Strings()


@pytest.fixture()
def site(strings: Strings) -> Site:
    cim10 = Version.from_records("cim10", [
        rec("cim10", "V", "chapter", [], ["F30-F39"], "Troubles mentaux", "Mental disorders"),
        rec("cim10", "F30-F39", "block", ["V"], ["F32"], "Troubles de l'humeur", "Mood disorders"),
        rec("cim10", "F32", "category", ["V", "F30-F39"], ["F32.1"], "Épisodes dépressifs", "Depressive episode",
            exclusions={"fr": [{"text": "trouble de l'adaptation", "refs": [{"label": "F43.2", "code": "F43.2"},
                                                                             {"label": "Z99", "code": None}]}],
                        "en": [{"text": "adjustment disorder", "refs": []}]}),
        rec("cim10", "F32.1", "category", ["V", "F30-F39", "F32"], [], "Épisode dépressif moyen",
            "Moderate depressive episode", frenchspecific=True),
        rec("cim10", "F43.2", "category", ["V"], [], "Troubles de l'adaptation", None),
    ], maps={"F32.1": [{"to": "111", "primary": False}, {"to": "222", "primary": True}]},
        neighbours={"F32.1": {"same": [["F43.2", 0.81]], "other": [["222", 0.9], ["missing", 0.5]]}})
    cim11 = Version.from_records("cim11", [
        rec("cim11", "6", "chapter", [], ["111"], "Troubles mentaux", "Mental disorders", code=None),
        rec("cim11", "111", "category", ["6"], ["222"], "Épisode dépressif", "Depressive episode", code="6A70",
            postcoord=[{"axis": "hasSeverity", "required": True, "multiple": "NotAllowed", "values": ["222"]},
                       {"axis": "someNewAxis", "values": []}]),
        rec("cim11", "222", "category", ["6", "111"], [], "Épisode dépressif moyen", "Moderate depressive episode",
            code="6A70.1"),
    ])
    return Site(versions={"cim10": cim10, "cim11": cim11}, strings=strings)


def test_strings_have_both_languages_and_cover_every_axis_and_example():
    data = json.loads(STRINGS_FILE.read_text(encoding="utf-8"))
    assert set(data["fr"]) == set(data["en"])
    assert all(data["fr"][k] and data["en"][k] for k in data["fr"])
    assert set(data["axes"]["fr"]) == set(data["axes"]["en"])
    # Same examples in both languages, same versions, so the landing page lines up.
    assert [v for _, v in data["examples"]["fr"]] == [v for _, v in data["examples"]["en"]]


def test_bi_writes_one_text_when_languages_agree_or_one_is_missing():
    assert bi("Choléra", "Cholera") == '<span lang="fr">Choléra</span><span lang="en">Cholera</span>'
    assert bi("Kuru", "Kuru") == "Kuru"
    assert bi("Code ATIH", None) == "Code ATIH"
    assert bi(None, None) == ""
    assert bi("a < b", None) == "a &lt; b"
    assert esc('say "hi" l\'été') == "say &quot;hi&quot; l'été"


def test_strings_fill_slots(strings: Strings):
    filled = strings.fill('<p>{{t:about}}</p><input {{a:placeholder:search_placeholder}}>')
    assert "{{" not in filled
    assert 'data-i18n-placeholder="search_placeholder"' in filled
    with pytest.raises(KeyError):
        strings.fill("{{t:no_such_key}}")


def test_ref_pairs_drop_unresolved_refs(site: Site):
    cim10, cim11 = site.versions["cim10"], site.versions["cim11"]
    assert ref_pairs(cim10, [{"label": "F43.2", "code": "F43.2"}, {"label": "Z99", "code": None}]) == [("F43.2", "F43.2")]
    # CIM-11 refs are bare ids, labelled with their code, else the French title.
    assert ref_pairs(cim11, ["222", "6", "nope"]) == [("6A70.1", "222"), ("Troubles mentaux", "6")]


def test_subtree_is_pruned_to_the_budget_but_keeps_direct_children(site: Site):
    cim10 = site.versions["cim10"]
    assert subtree_depth(cim10, "V") == 3
    assert subtree_depth(cim10, "V", budget=2) == 2
    assert subtree_depth(cim10, "V", budget=0) == 1  # at least the direct children
    assert subtree_depth(cim10, "F32.1") == 0
    pruned = subtree_html(cim10, "V", 1)
    assert "<details>" not in pruned and " …" in pruned  # cut node marked, links to its own page
    full = subtree_html(cim10, "V", 3)
    assert full.count("<details>") == 2 and 'href="/cim10/F32.1"' in full


def test_code_page_html(site: Site):
    cim10 = site.versions["cim10"]
    page = code_main(site, cim10, "F32.1")
    assert '<h1><span class="c">F32.1</span>' in page
    assert 'href="/cim10/F32"' in page  # breadcrumb
    assert 'data-copy="F32.1"' in page
    # WHO mapping: the primary target first, with its pill.
    assert page.index('href="/cim11/6A70.1"') < page.index('href="/cim11/6A70"')
    # Neighbours: unknown keys dropped, scores shown.
    assert '<span class="score">0.81</span>' in page and "missing" not in page
    f32 = code_main(site, cim10, "F32")
    assert 'class="ref" href="/cim10/F43.2"' in f32 and "Z99" not in f32
    assert '<ul lang="fr">' in f32 and '<ul lang="en">' in f32


def test_postcoord_labels_unknown_axes(site: Site):
    page = code_main(site, site.versions["cim11"], "111")
    assert "some new axis" in page
    assert "someNewAxis" in site.strings.unknown_axes


def test_code_markdown(site: Site):
    md = code_markdown(site, site.versions["cim10"], "F32.1")
    assert md.startswith("# F32.1 Épisode dépressif moyen\n\nEnglish: Moderate depressive episode\n")
    assert "cite the author in full: Olivier Cornelis" in md
    assert "(https://cim.olicorne.org/cim11/6A70.1.md) (primary)" in md
    assert "(similarity 0.81)" in md
    assert "\n\n\n" not in md and md.endswith("\n") and not md.endswith("\n\n")
    # A bracket or a star in a title must not open Markdown markup.
    assert md_escape("[a] *b*") == "\\[a\\] \\*b\\*"


def test_description_is_cut_on_a_word(site: Site, strings: Strings):
    cim10 = site.versions["cim10"]
    cim10.records["F32.1"]["definition"] = {"fr": "mot " * 100, "en": None}
    desc = code_description(cim10, "F32.1", strings)
    assert len(desc) <= 155 and desc.endswith("mot…")


def test_jsonld_cannot_close_the_script_element():
    out = head("/x", "t", "d", jsonld={"name": "</script><script>alert(1)"})
    assert "</script><script>" not in out.split('application/ld+json">', 1)[1].rsplit("</script>", 1)[0]


def test_header_search_defaults_to_cim10(strings: Strings):
    """Pages outside a classification (home, About, 404) search CIM-10, the site's default."""
    from build_site import Layout

    html = Layout(strings).page(title="t", description="d", head_html="", main="")
    assert '<input type="hidden" name="v" value="cim10">' in html
