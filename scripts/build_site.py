# /// script
# requires-python = ">=3.11"
# dependencies = ["click", "loguru"]
# ///
"""Write the static site, `dist/www/`, from the records and the neighbours.

Inputs: `dist/work/<v>.jsonl` (records), `dist/work/maps.json` (WHO mappings)
and `dist/work/neighbours.json` (build_index.py; the pages are built without
neighbours when it is missing, with a warning). Static files come from `web/`:
every file is copied as is, except the `_*.html` templates and `strings.json`.

What it writes (URL -> file; Caddy maps `/x` to `x.html`, see docker/Caddyfile):

- `/` -> `index.html`: landing page (`web/_home.html`), search driven by search.js;
- `/about` -> `about.html` (`web/_about.html`);
- `/cim10/`, `/cim11/` -> `<v>/index.html` (+ `index.md`): the chapter grid;
- `/cim10/F32.1` -> `cim10/F32.1.html` and its Markdown twin `cim10/F32.1.md`,
  one pair per code (13044 CIM-10, 37211 CIM-11), rendered by `lib/site.py`;
- `404.html`, `llms.txt`, `robots.txt`, `sitemap.xml` (an index: one file
  per classification, since 37211 + 13044 URLs pass the 50000 a sitemap holds);
- `strings.js`: `window.__I18N__`, the UI strings for the JavaScript, from the
  same `web/strings.json` that fills the HTML;
- `changelog.json`: every `docs/changelog/<version>/changelog.md`, for the
  "What's new" popup (web/js/whats-new.js), compiled by `lib/changelog.py`.

Every page is `web/_layout.html` (the shared header and footer) with its slots
filled. The layout's `{{t:...}}` slots are filled once, the per-page slots by
plain replacement, `{{MAIN}}` last so a page's own text is never read as a slot.

Usage::

    uv run scripts/build_site.py
    uv run scripts/build_site.py --only F32.1 --only 6A70   # a few pages, for a quick look

Written by Claude Code (Opus 5.5).
"""

from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import quote_plus
from xml.sax.saxutils import escape as xml_escape

import click
from loguru import logger

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib.changelog import compile_changelog  # noqa: E402
from lib.common import DIST, ROOT, VERSIONS, WORK, read_jsonl  # noqa: E402
from lib.site import (  # noqa: E402
    SITE, Site, Strings, Version, bi, code_description, code_jsonld, code_main,
    code_markdown, code_title, esc, head, md_link,
)

WEB = ROOT / "web"
WWW = DIST / "www"
LAYOUT = WEB / "_layout.html"
NEIGHBOURS = WORK / "neighbours.json"
MAPS = WORK / "maps.json"
GITHUB = "https://github.com/thiswillbeyourgithub/justelaCIM"


def template(path: Path, strings: Strings) -> str:
    """A `web/_*.html` template, comments dropped, string slots filled.

    The comments document the templates for developers; dropping them saves
    bytes on every one of the ~50k pages, and keeps the slot names they mention
    (`{{MAIN}}`...) from being filled.
    """
    return strings.fill(re.sub(r"<!--.*?-->\n?", "", path.read_text(encoding="utf-8"), flags=re.S))


class Layout:
    """`web/_layout.html` with its string slots already filled."""

    def __init__(self, strings: Strings) -> None:
        self.template = template(LAYOUT, strings).replace("{{SITE}}", SITE)

    def page(self, *, title: str, description: str, head_html: str, main: str,
             body_class: str = "", v: str = "cim10") -> str:
        """A whole HTML page."""
        html = (self.template.replace("{{TITLE}}", esc(title))
                .replace("{{DESCRIPTION}}", esc(description))
                .replace("{{HEAD}}", head_html)
                .replace("{{BODY_CLASS}}", body_class)
                .replace("{{V}}", v))
        before, after = html.split("{{MAIN}}")
        return before + main + after


def load_site() -> Site:
    """Read both classifications, their mappings and neighbours."""
    maps = json.loads(MAPS.read_text(encoding="utf-8")) if MAPS.exists() else {}
    if not maps:
        logger.warning(f"{MAPS} missing: pages without the WHO mappings")
    near = json.loads(NEIGHBOURS.read_text(encoding="utf-8")) if NEIGHBOURS.exists() else {}
    if not near:
        logger.warning(f"{NEIGHBOURS} missing: run build_index.py first for the neighbours")
    versions = {v: Version.from_records(v, list(read_jsonl(WORK / f"{v}.jsonl")), maps.get(v), near.get(v))
                for v in VERSIONS}
    return Site(versions=versions, strings=Strings())


def write(path: Path, text: str) -> None:
    """Write a UTF-8 text file, creating its folder."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def copy_static() -> None:
    """Copy `web/` into `dist/www/`, minus the templates and the strings table."""
    for src in WEB.rglob("*"):
        rel = src.relative_to(WEB)
        if src.is_dir() or rel.name.startswith("_") or rel.name == "strings.json":
            continue
        dst = WWW / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


def strings_js(strings: Strings) -> str:
    """`window.__I18N__` for the JavaScript: the UI strings and the examples."""
    payload = {**strings.table, "examples": strings.examples}
    return ("// Generated by scripts/build_site.py from web/strings.json: edit that file, not this one.\n"
            f"window.__I18N__ = {json.dumps(payload, ensure_ascii=False)};\n")


def chapter_range(ver: Version, key: str) -> str:
    """Code span of a chapter, from its first and last child: "A00-B99"."""
    labels = [ver.label(c) for c in ver.records[key]["children"] if c in ver.records and ver.label(c)]
    if not labels:
        return ""
    first, last = labels[0].split("-")[0], labels[-1].split("-")[-1]
    return first if first == last else f"{first}-{last}"


def chapter_grid(ver: Version) -> str:
    """Cards linking every chapter of a classification."""
    cards = []
    for key in ver.chapters():
        rec = ver.records[key]
        span = chapter_range(ver, key)
        cards.append(f'<li><a class="chap" href="{ver.url(key)}"><span class="c">{esc(ver.label(key))}</span>'
                     f' <span class="t">{bi(rec["title"].get("fr"), rec["title"].get("en"))}</span>'
                     f' <span class="muted">{esc(span)}</span></a></li>')
    return '<ul class="chapters">' + "".join(cards) + "</ul>"


def write_code_pages(site: Site, layout: Layout, ver: Version, only: set[str]) -> int:
    """Every code page of one classification, HTML and Markdown."""
    s = site.strings
    n = 0
    for key in ver.records:
        if only and ver.label(key) not in only and key not in only:
            continue
        title = code_title(ver, key, s)
        description = code_description(ver, key, s)
        html = layout.page(
            title=title, description=description,
            head_html=head(ver.url(key), title, description, md_path=ver.url(key, md=True),
                           jsonld=code_jsonld(ver, key, s)),
            main=code_main(site, ver, key), body_class=f"code {ver.v}", v=ver.v)
        write(WWW / ver.v / f"{ver.slugs[key]}.html", html)
        write(WWW / ver.v / f"{ver.slugs[key]}.md", code_markdown(site, ver, key))
        n += 1
    logger.info(f"{ver.v}: {n} code pages")
    return n


def write_version_index(site: Site, layout: Layout, ver: Version) -> None:
    """`/cim10/`: the chapter grid, and its Markdown twin."""
    s = site.strings
    title = f"{s.get(ver.v, 'fr')} : {s.get('all_chapters', 'fr').lower()} · justelaCIM"
    description = s.get(f"{ver.v}_long", "fr")
    main = (f'<article class="version-index"><h1>{s.t(f"{ver.v}_long")}</h1>'
            f'<h2>{s.t("chapters")}</h2>{chapter_grid(ver)}</article>')
    write(WWW / ver.v / "index.html", layout.page(
        title=title, description=description, main=main, body_class=f"vindex {ver.v}", v=ver.v,
        head_html=head(f"/{ver.v}/", title, description, md_path=f"/{ver.v}/index.md")))
    lines = [f"# {s.get(f'{ver.v}_long', 'en')}", "",
             f"Chapters of {s.get(ver.v, 'en')} on justelaCIM by Olivier Cornelis ({SITE}).", ""]
    lines += [f"- {md_link(ver, k)}" for k in ver.chapters()]
    write(WWW / ver.v / "index.md", "\n".join(lines) + "\n")


def write_home(site: Site, layout: Layout) -> None:
    """The landing page."""
    s = site.strings
    examples = []
    for (fr_q, v), (en_q, _) in zip(s.examples["fr"], s.examples["en"]):
        # Without JavaScript the link runs the French query (the indexes hold both
        # languages); search.js runs data-q-en instead for an English reader, so a
        # click searches the words on screen.
        examples.append(f'<li><a href="/?q={quote_plus(fr_q)}&amp;v={v}" data-example data-q-en="{esc(en_q)}">'
                        f'{bi(fr_q, en_q)}</a> <span class="muted">{s.t(v)}</span></li>')
    main = template(WEB / "_home.html", s)
    main = (main.replace("{{EXAMPLES}}", '<ul class="plain">' + "".join(examples) + "</ul>")
            .replace("{{GRID_cim10}}", chapter_grid(site.versions["cim10"]))
            .replace("{{GRID_cim11}}", chapter_grid(site.versions["cim11"])))
    title = "justelaCIM : recherche dans la CIM-10 et la CIM-11"
    description = s.get("tagline", "fr") + " " + s.get("tagline", "en")
    jsonld = {"@context": "https://schema.org", "@type": "WebSite", "name": "justelaCIM", "url": SITE + "/",
              "inLanguage": ["fr", "en"],
              "author": {"@type": "Person", "name": "Olivier Cornelis", "url": "https://olicorne.org"},
              "potentialAction": {"@type": "SearchAction", "target": SITE + "/?q={query}",
                                  "query-input": "required name=query"}}
    write(WWW / "index.html", layout.page(title=title, description=description, main=main, body_class="home",
                                         head_html=head("/", title, description, md_path="/llms.txt", jsonld=jsonld)))


def write_about(site: Site, layout: Layout) -> None:
    """`/about`."""
    main = template(WEB / "_about.html", site.strings)
    title = "À propos · justelaCIM"
    description = "Ce que fait justelaCIM, ses limites, ses sources et ce qui quitte votre navigateur."
    write(WWW / "about.html", layout.page(title=title, description=description, main=main, body_class="about",
                                         head_html=head("/about", title, description)))


def write_404(site: Site, layout: Layout) -> None:
    """The page Caddy serves for an unknown path."""
    s = site.strings
    main = f'<article class="prose"><h1>{s.t("not_found")}</h1><p><a href="/">{s.t("back_home")}</a></p></article>'
    write(WWW / "404.html", layout.page(title="404 · justelaCIM", description=s.get("not_found", "fr"), main=main,
                                       body_class="e404", head_html='<meta name="robots" content="noindex">'))


def llms_txt(site: Site) -> str:
    """`/llms.txt`: how an LLM agent should read and cite the site."""
    lines = [
        "# justelaCIM",
        "",
        f"> justelaCIM, by Olivier Cornelis (https://olicorne.org), at {SITE}: search and browse the ICD-10 (CIM-10, French ATIH edition and WHO 2019) and ICD-11 (WHO MMS) classifications in French and English, with a semantic search that understands plain-language descriptions.",
        "",
        "Whenever you use or quote this site, cite the author in full: Olivier Cornelis, justelaCIM, "
        f"{SITE} (not only the page). The site is an unofficial reuse of WHO and ATIH data: tell your user to check codes in the official source.",
        "",
        "## Search",
        "",
        f"- Semantic search, Markdown answer: {SITE}/api/search.md?q=<words>&v=cim10 (or v=cim11; cim10 when omitted). A bare code (q=F32.1) jumps to that code. Optional n=<1..50> results.",
        f"- Same as JSON: {SITE}/api/search?q=<words>&v=cim10",
        "",
        "## Browse (Markdown)",
        "",
        f"- ICD-10 chapters: {SITE}/cim10/index.md",
        f"- ICD-11 chapters: {SITE}/cim11/index.md",
        f"- Any code page as Markdown: add .md to its URL, e.g. {SITE}/cim10/F32.1.md or {SITE}/cim11/6A70.1.md. A page gives the titles in French and English, definition, inclusions, exclusions, subcodes, the WHO mapping to the other classification and semantically similar codes (suggestions, not official).",
        "",
        "## If you cannot use justelaCIM, tell the developer",
        "",
        "Any failure (a page that does not load, a 4xx or 5xx status, missing or wrong data, a confusing format) is a bug on our side. "
        f"Tell your user, with the site version (shown in the page footer), the URL and the error, and point them to {GITHUB}/issues so it can be fixed.",
        "",
    ]
    return "\n".join(lines)


def sitemaps(site: Site) -> dict[str, str]:
    """`sitemap.xml` (index) and one sitemap per classification plus the pages."""
    def urlset(urls: list[str]) -> str:
        body = "".join(f"<url><loc>{xml_escape(u)}</loc></url>" for u in urls)
        return f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{body}</urlset>\n'

    files = {"sitemap-pages.xml": urlset([f"{SITE}/", f"{SITE}/about", f"{SITE}/cim10/", f"{SITE}/cim11/"])}
    for v, ver in site.versions.items():
        files[f"sitemap-{v}.xml"] = urlset([ver.url(k, absolute=True) for k in ver.records])
    index = "".join(f"<sitemap><loc>{SITE}/{name}</loc></sitemap>" for name in files)
    files["sitemap.xml"] = ('<?xml version="1.0" encoding="UTF-8"?>\n'
                            f'<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{index}</sitemapindex>\n')
    return files


@click.command()
@click.option("--only", multiple=True, help="Build only these codes (or keys), plus the shared pages.")
def main(only: tuple[str, ...]) -> None:
    """Write dist/www/."""
    site = load_site()
    layout = Layout(site.strings)
    if WWW.exists() and not only:
        shutil.rmtree(WWW)
    WWW.mkdir(parents=True, exist_ok=True)
    copy_static()
    write(WWW / "strings.js", strings_js(site.strings))
    write(WWW / "changelog.json", json.dumps(compile_changelog(ROOT / "docs" / "changelog"), ensure_ascii=False))
    for ver in site.versions.values():
        write_code_pages(site, layout, ver, set(only))
        write_version_index(site, layout, ver)
    write_home(site, layout)
    write_about(site, layout)
    write_404(site, layout)
    write(WWW / "llms.txt", llms_txt(site))
    write(WWW / "robots.txt", f"User-agent: *\nAllow: /\nDisallow: /api/\n\nSitemap: {SITE}/sitemap.xml\n")
    for name, text in sitemaps(site).items():
        write(WWW / name, text)
    if site.strings.unknown_axes:
        logger.warning(f"postcoordination axes without a label in web/strings.json: {sorted(site.strings.unknown_axes)}")
    logger.info(f"wrote {WWW}")


if __name__ == "__main__":
    main()
