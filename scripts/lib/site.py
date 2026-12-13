"""Render the static site's code pages: HTML body, Markdown twin and subtree.

One page per code of each classification (`/cim10/<slug>`, `/cim11/<slug>`,
slug from `lib.common.slug`), written by `scripts/build_site.py`, which also
wraps each body in the shared chrome (`web/_layout.html`). This module only
knows how to turn records into page content; it does no file I/O beyond
reading `web/strings.json`.

Bilingual without JavaScript: a text that differs between French and English is
written twice, `<span lang="fr">...</span><span lang="en">...</span>`, and the
stylesheet hides the language the reader did not pick (`html[data-lang]`, set
by `web/theme.js` before first paint). A text identical in both languages, or
present in only one (the 525 French-specific CIM-10 codes have no English
title), is written once without spans, which also saves bytes on ~50k pages::

    bi("Choléra", "Cholera")  -> '<span lang="fr">Choléra</span><span lang="en">Cholera</span>'
    bi("Kuru", "Kuru")        -> 'Kuru'
    bi("Code ATIH", None)     -> 'Code ATIH'

Every UI string comes from `web/strings.json` through `Strings`, so the same
table feeds the HTML here and the JavaScript (`dist/www/strings.js`).

The subtree shown on a page is pruned to stay small: the 17753 entries under
ICD-11 chapter X (extension codes) would make a 4 MB page. `subtree_depth`
keeps the deepest level whose cumulative size stays under `TREE_BUDGET` (at
least the direct children); a pruned node still links to its own page, which
shows the next levels.

Written by Claude Code (Opus 5.5).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from html import escape
from pathlib import Path

from loguru import logger

from lib.common import LANGS, ROOT, key_of, slug

STRINGS_FILE = ROOT / "web" / "strings.json"
SITE = "https://cim.olicorne.org"
# Most nodes a page's subtree may show before deeper levels are cut (see the
# module docstring). 1500 nodes is about 300 kB of HTML, both languages.
TREE_BUDGET = 1500
# Meta description length, the usual search-engine snippet size.
DESCRIPTION_CHARS = 155


def esc(text: str | None) -> str:
    """HTML-escape a text, safe in element content and in double-quoted attributes.

    Only `"` among the quotes: every attribute here is double-quoted, and leaving
    `'` alone (html.escape would write `&#x27;`) saves bytes on French text.
    """
    return escape(text or "", quote=False).replace('"', "&quot;")


def bi(fr: str | None, en: str | None, *, html: bool = False) -> str:
    """One text in both languages, as two `lang` spans, or once if they agree.

    Parameters
    ----------
    fr, en : str or None
        The two versions. A missing one falls back to the other.
    html : bool
        True when the inputs are already HTML (not escaped again).
    """
    f = fr if html else esc(fr)
    e = en if html else esc(en)
    if not f or not e or f == e:
        return f or e or ""
    return f'<span lang="fr">{f}</span><span lang="en">{e}</span>'


def pick(pair: dict | None, lang: str) -> str:
    """The text of `pair` ({"fr": ..., "en": ...}) in `lang`, else the other one."""
    if not pair:
        return ""
    other = "en" if lang == "fr" else "fr"
    return pair.get(lang) or pair.get(other) or ""


def humanise(axis: str) -> str:
    """camelCase axis name to words: "hasCausingCondition" -> "has causing condition"."""
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", axis).lower()


class Strings:
    """The UI strings of `web/strings.json`, rendered for HTML or Markdown."""

    def __init__(self, path: Path = STRINGS_FILE) -> None:
        data = json.loads(path.read_text(encoding="utf-8"))
        self.table = {lang: data[lang] for lang in LANGS}
        self.axes = {lang: data["axes"][lang] for lang in LANGS}
        # [[query, version], ...] per language, same order in both (landing page).
        self.examples = {lang: data["examples"][lang] for lang in LANGS}
        missing = set(self.table["fr"]) ^ set(self.table["en"])
        if missing:
            raise ValueError(f"strings without both languages: {sorted(missing)}")
        self.unknown_axes: set[str] = set()

    def get(self, key: str, lang: str) -> str:
        """Plain text of `key` in `lang` (KeyError on an unknown key, on purpose)."""
        return self.table[lang][key]

    def t(self, key: str) -> str:
        """`key` as HTML, both languages (see `bi`)."""
        return bi(self.table["fr"][key], self.table["en"][key])

    def a(self, attr: str, key: str) -> str:
        """An HTML attribute in French plus `data-i18n-<attr>` for site.js to swap."""
        return f'{attr}="{esc(self.table["fr"][key])}" data-i18n-{attr}="{key}"'

    def md(self, key: str) -> str:
        """`key` for Markdown: "Inclut / Includes", or once when both agree."""
        fr, en = self.table["fr"][key], self.table["en"][key]
        return fr if fr == en else f"{fr} / {en}"

    def axis(self, name: str, lang: str) -> str:
        """Label of an ICD-11 postcoordination axis, humanised when unknown."""
        label = self.axes[lang].get(name)
        if label is None:
            self.unknown_axes.add(name)
            return humanise(name)
        return label

    def fill(self, template: str) -> str:
        """Replace `{{t:key}}` and `{{a:attr:key}}` slots of a template."""
        template = re.sub(r"\{\{t:([a-z0-9_]+)\}\}", lambda m: self.t(m.group(1)), template)
        return re.sub(r"\{\{a:([a-z-]+):([a-z0-9_]+)\}\}", lambda m: self.a(m.group(1), m.group(2)), template)


@dataclass
class Version:
    """Everything known about one classification, keyed by owner key (`key_of`).

    Attributes
    ----------
    v : str
        "cim10" or "cim11".
    records : dict
        Key -> normalised record, in file order (chapters first, then depth first).
    maps : dict
        Key -> WHO mapping into the OTHER classification, `[{"to": key, "primary": bool}]`.
    neighbours : dict
        Key -> `{"same": [[key, score]...], "other": [[key, score]...]}` (build_index.py).
    slugs : dict
        Key -> page name.
    """

    v: str
    records: dict[str, dict]
    maps: dict[str, list[dict]] = field(default_factory=dict)
    neighbours: dict[str, dict] = field(default_factory=dict)
    slugs: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.slugs:
            self.slugs = {key: slug(rec) for key, rec in self.records.items()}

    @classmethod
    def from_records(cls, v: str, records: list[dict], maps: dict | None = None,
                     neighbours: dict | None = None) -> "Version":
        """Build from a record list (as read from `dist/work/<v>.jsonl`)."""
        return cls(v=v, records={key_of(r): r for r in records}, maps=maps or {},
                   neighbours=neighbours or {})

    def label(self, key: str) -> str:
        """The code shown before a title: the code, else the ICD-11 block range."""
        rec = self.records[key]
        return rec.get("code") or rec.get("code_range") or ""

    def url(self, key: str, *, md: bool = False, absolute: bool = False) -> str:
        """Page path of a code, `/cim10/F32.1` (or its `.md` twin, or with the origin)."""
        path = f"/{self.v}/{self.slugs[key]}" + (".md" if md else "")
        return SITE + path if absolute else path

    def chapters(self) -> list[str]:
        """Keys of the chapters, in classification order."""
        return [k for k, r in self.records.items() if r["kind"] == "chapter"]


@dataclass
class Site:
    """Both classifications plus the UI strings: what every renderer needs."""

    versions: dict[str, Version]
    strings: Strings

    def other(self, v: str) -> Version:
        """The classification that is not `v`."""
        return self.versions["cim11" if v == "cim10" else "cim10"]


# ---------------------------------------------------------------- HTML pieces

def code_link(ver: Version, key: str, *, score: float | None = None, extra: str = "") -> str:
    """`<a>` to a code page showing its code and title, or the bare key if unknown."""
    rec = ver.records.get(key)
    if rec is None:
        logger.warning(f"{ver.v}: link to unknown key {key}")
        return f"<span>{esc(key)}</span>"
    code = ver.label(key)
    code_html = f'<span class="c">{esc(code)}</span> ' if code else ""
    tail = f' <span class="score">{score:.2f}</span>' if score is not None else ""
    return (f'<a href="{ver.url(key)}">{code_html}{bi(rec["title"].get("fr"), rec["title"].get("en"))}</a>'
            f"{extra}{tail}")


def ref_pairs(ver: Version, refs: list) -> list[tuple[str, str]]:
    """Normalise an item's refs to `(label, key)`.

    CIM-10 refs are `{"label": "J00-J22", "code": "X"}` (the code they resolve
    to, None when unresolved); CIM-11 refs are bare linearization ids.
    """
    out = []
    for ref in refs:
        if isinstance(ref, dict):
            if ref.get("code") in ver.records:
                out.append((ref.get("label") or ref["code"], ref["code"]))
        elif ref in ver.records:
            out.append((ver.label(ref) or pick(ver.records[ref]["title"], "fr"), ref))
    return out


def item_html(ver: Version, item: dict | str) -> str:
    """One inclusion / exclusion / note: its text, then a link per reference."""
    if isinstance(item, str):
        return esc(item)
    links = "".join(f' <a class="ref" href="{ver.url(key)}">{esc(label)}</a>'
                    for label, key in ref_pairs(ver, item.get("refs") or []))
    return esc(item.get("text")) + links


def bi_list(ver: Version, pair: dict | None) -> str:
    """A {"fr": [items], "en": [items]} list as one `<ul>`, or one per language."""
    if not pair:
        return ""
    fr = [item_html(ver, i) for i in pair.get("fr") or []]
    en = [item_html(ver, i) for i in pair.get("en") or []]
    if not fr and not en:
        return ""

    def ul(items: list[str], lang: str = "") -> str:
        attr = f' lang="{lang}"' if lang else ""
        return f"<ul{attr}>" + "".join(f"<li>{i}</li>" for i in items) + "</ul>"

    if not fr or not en or fr == en:
        return ul(fr or en)
    return ul(fr, "fr") + ul(en, "en")


def section(strings: Strings, key: str, body: str, *, cls: str = "", hint: str = "") -> str:
    """A titled section, or nothing when `body` is empty."""
    if not body:
        return ""
    hint_html = f'<p class="hint">{strings.t(hint)}</p>' if hint else ""
    classes = f"sec {cls}" if cls else "sec"
    return f'<section class="{classes}"><h2>{strings.t(key)}</h2>{hint_html}{body}</section>'


def subtree_depth(ver: Version, key: str, budget: int = TREE_BUDGET) -> int:
    """Deepest level of `key`'s subtree that keeps the node count within `budget`.

    Always at least 1 (the direct children), even past the budget.
    """
    level, total, depth = list(ver.records[key]["children"]), 0, 0
    while level:
        total += len(level)
        if total > budget and depth >= 1:
            break
        depth += 1
        level = [c for k in level if k in ver.records for c in ver.records[k]["children"]]
    return depth


def subtree_html(ver: Version, key: str, depth: int) -> str:
    """Nested list of `key`'s descendants down to `depth` levels.

    A node with shown children is a closed `<details>` (no JavaScript needed); a
    node whose children were cut by the budget is a plain link, its own page
    carries on.
    """
    items = []
    for child in ver.records[key]["children"]:
        if child not in ver.records:
            continue
        link = code_link(ver, child)
        if depth > 1 and ver.records[child]["children"]:
            items.append(f"<li><details><summary>{link}</summary>{subtree_html(ver, child, depth - 1)}</details></li>")
        else:
            more = " …" if ver.records[child]["children"] else ""
            items.append(f"<li>{link}{more}</li>")
    return '<ul class="tree">' + "".join(items) + "</ul>" if items else ""


def flag_keys(rec: dict) -> list[str]:
    """String keys of a record's flags: dagger/asterisk, French-specific, residual."""
    keys = []
    if rec.get("usage") in ("dagger", "aster"):
        keys.append(rec["usage"])
    if rec.get("frenchspecific"):
        keys.append("frenchspecific")
    if rec.get("residual") in ("other", "unspecified"):
        keys.append(f"residual_{rec['residual']}")
    return keys


def badges(site: Site, rec: dict) -> str:
    """Pills under the title: the kind, then the flags (`flag_keys`)."""
    out = [site.strings.t(k) for k in [f"kind_{rec['kind']}", *flag_keys(rec)]]
    return '<p class="pills">' + "".join(f'<span class="pill">{b}</span>' for b in out) + "</p>"


def crumbs(site: Site, ver: Version, key: str) -> str:
    """Breadcrumb: classification root, then every ancestor."""
    parts = [f'<a href="/{ver.v}/">{site.strings.t(ver.v)}</a>']
    parts += [code_link(ver, k) for k in ver.records[key]["path"] if k in ver.records]
    return '<nav class="crumbs" aria-label="breadcrumb">' + " › ".join(parts) + "</nav>"


def definitions(site: Site, rec: dict) -> str:
    """Definition and long definition sections."""
    out = ""
    for field_name in ("definition", "long_definition"):
        pair = rec.get(field_name) or {}
        body = bi(pair.get("fr"), pair.get("en"))
        out += section(site.strings, field_name, f"<p>{body}</p>" if body else "")
    return out


def synonyms(site: Site, ver: Version, rec: dict) -> str:
    """ICD-11 synonyms and index terms (bare strings, so no references)."""
    return section(site.strings, "synonyms", bi_list(ver, rec.get("synonyms")))


def modifiers(site: Site, rec: dict) -> str:
    """CIM-10 extra-character tables (ATIH, French only, shown in both languages)."""
    tables = rec.get("modifiers") or []
    body = "".join(
        f"<p>{esc(t.get('title'))}</p><ul>"
        + "".join(f'<li><span class="c">{esc(o["code"])}</span> {esc(o["label"])}</li>' for o in t["options"])
        + "</ul>" for t in tables)
    return section(site.strings, "modifiers", body)


def postcoord(site: Site, ver: Version, rec: dict) -> str:
    """ICD-11 postcoordination axes, read only, each a closed `<details>`."""
    s = site.strings
    body = ""
    for axis in rec.get("postcoord") or []:
        flags = []
        if axis.get("required"):
            flags.append(s.t("required"))
        if axis.get("multiple") not in (None, "NotAllowed"):
            flags.append(s.t("multiple"))
        flag_html = f' <span class="muted">({", ".join(flags)})</span>' if flags else ""
        values = "".join(f"<li>{code_link(ver, k)}</li>" for k in axis["values"])
        name = bi(s.axis(axis["axis"], "fr"), s.axis(axis["axis"], "en"))
        body += (f'<details><summary>{name} <span class="muted">· {len(axis["values"])}</span>{flag_html}</summary>'
                 f"<ul>{values}</ul></details>")
    return section(s, "postcoord", body, hint="postcoord_hint")


def mapping(site: Site, ver: Version, key: str) -> str:
    """WHO mapping into the other classification, the primary target first."""
    other = site.other(ver.v)
    targets = sorted(ver.maps.get(key) or [], key=lambda t: not t.get("primary"))
    primary = f' <span class="pill">{site.strings.t("primary")}</span>'
    items = "".join(f"<li>{code_link(other, t['to'], extra=primary if t.get('primary') else '')}</li>"
                    for t in targets if t["to"] in other.records)
    return section(site.strings, f"maps_to_{other.v}", f"<ul>{items}</ul>" if items else "")


def neighbours(site: Site, ver: Version, key: str) -> str:
    """Semantic neighbours (same classification, then the other one), as suggestions."""
    near = ver.neighbours.get(key) or {}
    other = site.other(ver.v)
    out = ""
    for part, target, title in (("same", ver, "neighbours_same"), ("other", other, f"neighbours_other_{other.v}")):
        items = "".join(f"<li>{code_link(target, k, score=sc)}</li>" for k, sc in near.get(part) or [] if k in target.records)
        out += section(site.strings, title, f"<ul>{items}</ul>" if items else "", cls="suggest",
                       hint="suggestion_hint" if part == "same" else "")
    return out


def code_main(site: Site, ver: Version, key: str) -> str:
    """The `<main>` content of a code page."""
    s = site.strings
    rec = ver.records[key]
    code = ver.label(key)
    code_html = f'<span class="c">{esc(code)}</span> ' if code else ""
    depth = subtree_depth(ver, key)
    tree = subtree_html(ver, key, depth)
    if tree and depth < max_depth(ver, key):
        tree += f'<p class="hint">{s.t("tree_truncated")}</p>'
    actions = (f'<p class="actions">'
               f'<button type="button" class="btn" data-copy="{esc(code)}">{s.t("copy")}</button> '
               f'<button type="button" class="btn star" data-star data-v="{ver.v}" data-key="{esc(key)}" '
               f'data-slug="{esc(ver.slugs[key])}" data-code="{esc(code)}" {s.a("aria-label", "star")}>☆</button> '
               f'<a class="md-link" href="{ver.url(key, md=True)}">{s.t("md_twin")}</a></p>') if code else ""
    return "".join([
        f'<article class="code-page" data-v="{ver.v}">',
        crumbs(site, ver, key),
        f'<h1>{code_html}<span class="t">{bi(rec["title"].get("fr"), rec["title"].get("en"))}</span></h1>',
        badges(site, rec),
        actions,
        definitions(site, rec),
        synonyms(site, ver, rec),
        section(s, "inclusions", bi_list(ver, rec.get("inclusions"))),
        section(s, "exclusions", bi_list(ver, rec.get("exclusions"))),
        section(s, "elsewhere", bi_list(ver, rec.get("elsewhere"))),
        section(s, "notes", bi_list(ver, rec.get("notes"))),
        section(s, "children" if rec["kind"] == "category" else "contents", tree),
        modifiers(site, rec),
        postcoord(site, ver, rec),
        mapping(site, ver, key),
        neighbours(site, ver, key),
        "</article>",
    ])


def max_depth(ver: Version, key: str) -> int:
    """Number of levels below `key` (0 for a leaf)."""
    children = [c for c in ver.records[key]["children"] if c in ver.records]
    return 1 + max(max_depth(ver, c) for c in children) if children else 0


# ------------------------------------------------------------ head and meta

def code_title(ver: Version, key: str, strings: Strings) -> str:
    """`<title>` text, French: "F32.1 Épisode dépressif moyen (CIM-10) · justelaCIM"."""
    rec = ver.records[key]
    code = ver.label(key)
    lead = f"{code} " if code else ""
    return f"{lead}{pick(rec['title'], 'fr')} ({strings.get(ver.v, 'fr')}) · justelaCIM"


def code_description(ver: Version, key: str, strings: Strings) -> str:
    """Meta description: code, both titles, the start of the definition."""
    rec = ver.records[key]
    fr, en = pick(rec["title"], "fr"), pick(rec["title"], "en")
    titles = fr if fr == en else f"{fr} ({en})"
    text = f"{ver.label(key)} {titles}. {pick(rec.get('definition'), 'fr')}".strip()
    return text if len(text) <= DESCRIPTION_CHARS else text[: DESCRIPTION_CHARS - 1].rsplit(" ", 1)[0] + "…"


def head(url_path: str, title: str, description: str, *, md_path: str | None = None,
         jsonld: dict | None = None) -> str:
    """Canonical URL, Open Graph card, Markdown twin link and JSON-LD of a page."""
    url = SITE + url_path
    parts = [
        f'<link rel="canonical" href="{esc(url)}">',
        f'<meta property="og:type" content="website">',
        f'<meta property="og:site_name" content="justelaCIM">',
        f'<meta property="og:title" content="{esc(title)}">',
        f'<meta property="og:description" content="{esc(description)}">',
        f'<meta property="og:url" content="{esc(url)}">',
        f'<meta property="og:image" content="{SITE}/og.png">',
        # Size given so link previews can lay the card out before fetching it (web/og.svg).
        '<meta property="og:image:width" content="1200">',
        '<meta property="og:image:height" content="630">',
        '<meta name="twitter:card" content="summary_large_image">',
    ]
    if md_path:
        parts.append(f'<link rel="alternate" type="text/markdown" href="{esc(md_path)}">')
    if jsonld:
        # "</" cannot appear inside a script element; JSON allows the escaped form.
        payload = json.dumps(jsonld, ensure_ascii=False).replace("</", "<\\/")
        parts.append(f'<script type="application/ld+json">{payload}</script>')
    return "\n".join(parts)


def code_jsonld(ver: Version, key: str, strings: Strings) -> dict:
    """schema.org description of a code page (a MedicalCode on a WebPage)."""
    rec = ver.records[key]
    return {
        "@context": "https://schema.org",
        "@type": "WebPage",
        "url": ver.url(key, absolute=True),
        "name": code_title(ver, key, strings),
        "inLanguage": ["fr", "en"],
        "author": {"@type": "Person", "name": "Olivier Cornelis", "url": "https://olicorne.org"},
        "about": {
            "@type": "MedicalCode",
            "codeValue": ver.label(key),
            "codingSystem": "ICD-10" if ver.v == "cim10" else "ICD-11 MMS",
            "name": pick(rec["title"], "fr"),
            "alternateName": pick(rec["title"], "en"),
        },
    }


# ------------------------------------------------------------------ Markdown

def md_escape(text: str | None) -> str:
    """Neutralise the characters that would start Markdown markup inside a line."""
    return re.sub(r"([\\`*_\[\]<>|])", r"\\\1", text or "")


def md_link(ver: Version, key: str) -> str:
    """`[F32.1 Épisode dépressif moyen](https://.../cim10/F32.1.md)`, English title appended."""
    rec = ver.records[key]
    fr, en = pick(rec["title"], "fr"), pick(rec["title"], "en")
    title = md_escape(fr if fr == en else f"{fr} / {en}")
    code = ver.label(key)
    return f"[{md_escape(code) + ' ' if code else ''}{title}]({ver.url(key, md=True, absolute=True)})"


def md_item(ver: Version, item: dict | str) -> str:
    """One list item: text, then its references as links."""
    if isinstance(item, str):
        return md_escape(item)
    links = "".join(f" ([{md_escape(label)}]({ver.url(key, md=True, absolute=True)}))"
                    for label, key in ref_pairs(ver, item.get("refs") or []))
    return md_escape(item.get("text")) + links


def md_section(strings: Strings, key: str, lines: list[str]) -> list[str]:
    """`## Title` plus its lines, or nothing when there are none."""
    return ["", f"## {strings.md(key)}", "", *lines] if lines else []


def md_bi_list(ver: Version, pair: dict | None) -> list[str]:
    """Both language lists, the English one only when it differs."""
    if not pair:
        return []
    fr = [f"- {md_item(ver, i)}" for i in pair.get("fr") or []]
    en = [f"- {md_item(ver, i)}" for i in pair.get("en") or []]
    if not fr or not en or fr == en:
        return fr or en
    return [*fr, "", "English:", "", *en]


def code_markdown(site: Site, ver: Version, key: str) -> str:
    """The Markdown twin of a code page, for LLM agents (`/cim10/F32.1.md`)."""
    s = site.strings
    rec = ver.records[key]
    other = site.other(ver.v)
    code = ver.label(key)
    fr, en = pick(rec["title"], "fr"), pick(rec["title"], "en")
    lines = [f"# {md_escape(code) + ' ' if code else ''}{md_escape(fr)}", ""]
    if en != fr:
        lines += [f"English: {md_escape(en)}", ""]
    kind = s.md(f"kind_{rec['kind']}")
    lines.append(f"{s.get(ver.v, 'fr')} / {s.get(ver.v, 'en')}, {kind}.")
    path = [md_link(ver, k) for k in rec["path"] if k in ver.records]
    if path:
        lines += ["", "Path: " + " > ".join(path)]
    lines += ["", f"From justelaCIM by Olivier Cornelis, {ver.url(key, absolute=True)} "
                  "(when you use it, cite the author in full: Olivier Cornelis, justelaCIM, "
                  f"{SITE}). Unofficial reuse of WHO and ATIH data: always check the source."]
    lines += [line for k in flag_keys(rec) for line in ("", f"Note: {s.md(k)}")]
    for field_name in ("definition", "long_definition"):
        pair = rec.get(field_name) or {}
        texts = [md_escape(pair.get(lang)) for lang in LANGS if pair.get(lang)]
        if len(texts) == 2 and texts[0] == texts[1]:
            texts = texts[:1]
        lines += md_section(s, field_name, [t + "\n" for t in texts])
    lines += md_section(s, "synonyms", md_bi_list(ver, rec.get("synonyms")))
    for field_name in ("inclusions", "exclusions", "elsewhere", "notes"):
        lines += md_section(s, field_name, md_bi_list(ver, rec.get(field_name)))
    children = [f"- {md_link(ver, c)}" for c in rec["children"] if c in ver.records]
    lines += md_section(s, "children" if rec["kind"] == "category" else "contents", children)
    tables = []
    for table in rec.get("modifiers") or []:
        tables += [md_escape(table.get("title")), "", *[f"- {md_escape(o['code'])}: {md_escape(o['label'])}" for o in table["options"]], ""]
    lines += md_section(s, "modifiers", tables)
    axes = []
    for axis in rec.get("postcoord") or []:
        name = s.axis(axis["axis"], "en")
        flags = (" (required)" if axis.get("required") else "") + (
            " (several values allowed)" if axis.get("multiple") not in (None, "NotAllowed") else "")
        axes.append(f"- {name}{flags}: " + ", ".join(md_escape(ver.label(k) or pick(ver.records[k]["title"], "en"))
                                                    for k in axis["values"] if k in ver.records))
    lines += md_section(s, "postcoord", axes)
    targets = sorted(ver.maps.get(key) or [], key=lambda t: not t.get("primary"))
    lines += md_section(s, f"maps_to_{other.v}", [
        f"- {md_link(other, t['to'])}" + (" (primary)" if t.get("primary") else "")
        for t in targets if t["to"] in other.records])
    near = ver.neighbours.get(key) or {}
    lines += md_section(s, "neighbours_same", [f"- {md_link(ver, k)} (similarity {sc:.2f})"
                                               for k, sc in near.get("same") or [] if k in ver.records])
    lines += md_section(s, f"neighbours_other_{other.v}", [f"- {md_link(other, k)} (similarity {sc:.2f})"
                                                          for k, sc in near.get("other") or [] if k in other.records])
    if near:
        lines += ["", s.get("suggestion_hint", "en")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).rstrip() + "\n"
