#!/usr/bin/env python3
"""Offline check for lowlightvideoenhancer.com. Run from the repo root:
python3 scripts/check_i18n_seo.py [path/to/site]
Returns 1 on errors. Uses only the Python 3.9+ standard library.
"""
import argparse
from collections import Counter, defaultdict
from html.parser import HTMLParser
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET

ORIGIN = "https://lowlightvideoenhancer.com"
# hreflang -> (canonical path, document language, switcher text).
# /pt/ serves all Portuguese readers, with copy written in Brazilian Portuguese.
LANGUAGES = {
    "en": ("/", "en", "English"),
    "ja": ("/ja/", "ja", "日本語"),
    "es": ("/es/", "es", "Español"),
    "pt": ("/pt/", "pt-BR", "Português"),
    "de": ("/de/", "de", "Deutsch"),
    "fr": ("/fr/", "fr", "Français"),
}
PATHS = {code: spec[0] for code, spec in LANGUAGES.items()}
URLS = {code: ORIGIN + path for code, path in PATHS.items()}
ALTERNATES = {**URLS, "x-default": URLS["en"]}
# English-only documents are not translations of the landing page.
DOCUMENTS = {"/privacy/": True, "/support/": True, "/guide/": False}  # has switchers
SM = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
XHTML = "{http://www.w3.org/1999/xhtml}"


def check_links(where, links, expected, errors):
    """Compare against the entire expected set, including self and return links."""
    counts = Counter()
    for link in links:
        code = link.get("hreflang", "")
        counts[code] += 1
        if code not in expected:
            errors.append(f"{where}: unexpected hreflang={code!r}")
        elif link.get("href") != expected[code]:
            errors.append(f"{where}: {code} href={link.get('href')!r}, expected {expected[code]}")
    missing = [code for code in expected if not counts[code]]
    if missing:
        errors.append(f"{where}: missing {', '.join(missing)}")
    for code, count in counts.items():
        if count > 1:
            errors.append(f"{where}: duplicate {code!r} ({count} links)")


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.langs, self.canonicals, self.alternates = [], [], []
        self.section = self.nav = self.anchor = None
        self.menus = defaultdict(list)
        self.problems = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("head", "header", "footer", "body", "main"):
            self.section = tag
        elif tag == "html":
            self.langs.append(a.get("lang"))
        elif tag == "link":
            rel = (a.get("rel") or "").lower().split()
            if "canonical" in rel or "hreflang" in a:
                if self.section != "head":
                    self.problems.append(f"line {self.getpos()[0]}: SEO link outside head")
                if "canonical" in rel:
                    self.canonicals.append(a.get("href"))
                if "hreflang" in a:
                    if rel != ["alternate"] or "media" in a:
                        self.problems.append(f"line {self.getpos()[0]}: invalid alternate")
                    self.alternates.append(a)
        elif tag == "nav" and "langs" in (a.get("class") or "").split():
            self.nav = []
            self.menus[self.section].append(self.nav)
        elif tag == "a" and self.nav is not None:
            self.anchor = dict(a, text="")
            self.nav.append(self.anchor)

    def handle_data(self, data):
        if self.anchor is not None:
            self.anchor["text"] += data

    def handle_endtag(self, tag):
        if tag == self.section:
            self.section = None
        if tag == "nav":
            self.nav = None
        if tag in ("nav", "a"):
            self.anchor = None


def check_html(root, path, code, errors):
    name = path.lstrip("/") + "index.html"
    page = Page()
    try:
        page.feed((root / name).read_text(encoding="utf-8"))
        page.close()
    except (OSError, ValueError) as exc:
        errors.append(f"{name}: {exc}")
        return
    errors.extend(f"{name}: {issue}" for issue in page.problems)
    lang = LANGUAGES[code][1] if code else "en"
    if page.langs != [lang]:
        errors.append(f"{name}: html lang expected {lang}, got {page.langs}")
    if page.canonicals != [ORIGIN + path]:
        errors.append(f"{name}: expected one canonical {ORIGIN + path}, got {page.canonicals}")
    check_links(name + " head", page.alternates, ALTERNATES if code else {}, errors)
    expected_sections = {"header", "footer"} if code or DOCUMENTS[path] else set()
    if set(page.menus) != expected_sections:
        errors.append(f"{name}: expected menus in {sorted(expected_sections)}, got {list(page.menus)}")
    for section, menus in page.menus.items():
        where = f"{name} {section}"
        if len(menus) != 1:
            errors.append(f"{where}: expected one language menu, got {len(menus)}")
        for links in menus:
            check_links(where, links, PATHS, errors)
            current = []
            for link in links:
                key = link.get("hreflang")
                if key in LANGUAGES and link["text"].strip() != LANGUAGES[key][2]:
                    errors.append(f"{where}: wrong label for {key}")
                if "aria-current" in link:
                    if link["aria-current"] not in ("true", "page"):
                        errors.append(f"{where}: invalid aria-current for {key}")
                    current.append(key)
            if current != ([code] if code else []):
                errors.append(f"{where}: aria-current expected {code}, got {current}")


def check_sitemap(root, errors):
    try:
        tree = ET.parse(root / "sitemap.xml").getroot()
    except (OSError, ET.ParseError, LookupError, ValueError) as exc:
        errors.append(f"sitemap.xml: {exc}")
        return
    if tree.tag != SM + "urlset":
        errors.append("sitemap.xml: invalid urlset namespace")
    counts = Counter()
    for node in tree.findall(SM + "url"):
        loc = (node.findtext(SM + "loc") or "").strip()
        where = f"sitemap.xml {loc}"
        if not loc or len(node.findall(SM + "loc")) != 1:
            errors.append(f"{where}: expected one nonempty loc")
        counts[loc] += 1
        links = []
        for child in node:
            if child.tag.rsplit("}", 1)[-1] == "link":
                if child.tag != XHTML + "link" or child.get("rel") != "alternate":
                    errors.append(f"{where}: invalid xhtml:link namespace or rel")
                links.append(child.attrib)
        check_links(where, links, ALTERNATES if loc in URLS.values() else {}, errors)
    for url in sorted(set(URLS.values()) | {ORIGIN + path for path in DOCUMENTS} | set(counts)):
        if counts[url] != 1:
            errors.append(f"sitemap.xml: expected one loc for {url}, got {counts[url]}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, nargs="?", default=Path.cwd())
    root = parser.parse_args().root
    errors = []
    for file in sorted(root.glob("*/index.html")):
        folder = file.parent.name
        if re.fullmatch(r"[a-z]{2}(?:-[a-zA-Z]{2,4})*", folder) and f"/{folder}/" not in PATHS.values():
            errors.append(f"{folder}/index.html: unregistered locale, update LANGUAGES")
    for code, path in PATHS.items():
        check_html(root, path, code, errors)
    for path in DOCUMENTS:
        check_html(root, path, None, errors)
    check_sitemap(root, errors)
    if errors:
        for message in errors:
            print("ERROR", message, file=sys.stderr)
        print(f"FAIL: {len(errors)} issue(s)", file=sys.stderr)
        return 1
    print(f"OK: {len(PATHS)} languages, {len(DOCUMENTS)} documents, sitemap.xml")
    return 0


if __name__ == "__main__":
    sys.exit(main())
