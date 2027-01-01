#!/usr/bin/env python3
"""Permanent checks for the ryxapp.com site.

Run from the repository root:  python3 scripts/check-site.py
Standard library only. The last line reads PASS or FAIL with the number of checks.

1. No em dash in any tracked text file, as the character or as an HTML entity.
2. No page loads anything from another site (stylesheets, preconnects,
   scripts, images, @import or url() in CSS). Ordinary links are fine.
3. Every page has html lang en-GB, exactly one h1 and a non-empty title.
4. Every internal link (href starting with /) points to a file that exists.
5. Every .woff2 under fonts is used by styles.css, and every font url in
   styles.css exists.
6. The two email logos under images/email exist, are PNG files with the
   agreed SHA-256 values, and are not used by any page (they are for emails only).
7. Apple's Smart App Banner tag, with the right app number, is on the home
   page and the VoiceOver page, once each, and on no other page.
8. Both store badges are on those two pages, once each, App Store first, with
   the right link, picture and alt text, opening in the same tab.
9. The JSON-LD on every page parses, and its questions are the visible ones,
   in the same order.
10. The VoiceOver page is in the sitemap.
11. None of the words ADHD, hands-free or driving is on the home page, the
    VoiceOver page or in llms.txt.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
from html.parser import HTMLParser
from urllib.parse import urlsplit

ROOT = os.getcwd()
TEXT_EXT = (".html", ".txt", ".xml", ".css", ".md", ".json")
EM_DASH = "\u2014"
EM_DASH_ENTITIES = ("&mdash;", "&#8212;", "&#x2014;")
OWN_HOSTS = ("ryxapp.com", "www.ryxapp.com")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
EMAIL_LOGOS = {
    "images/email/ryx-email-logo.png":
        "e3c480da9faf715ba97c49cf6225d2ce0ee0d6478f9f57804c13fcb64428dd71",
    "images/email/leeam-email-logo.png":
        "64d07908450eae22dcea14b96c47fe2fecef9560b0e91fd33361ed5c9deb55fa",
}
VOICEOVER_PAGE = "voiceover-calendar.html"
STORE_PAGES = ("index.html", VOICEOVER_PAGE)
APP_BANNER = "app-id=6795092612"
# The link, the picture and the alt text of each badge, in the order shown.
BADGES = [
    ("https://apps.apple.com/app/id6795092612",
     "/images/badges/app-store-badge.svg", "Download on the App Store"),
    ("https://play.google.com/store/apps/details?id=com.ryx.app",
     "/images/badges/google-play-badge.png", "Get it on Google Play"),
]
BANNED_WORDS = ("ADHD", "hands-free", "driving")

checks = 0
failures = []


def check(ok, message):
    global checks
    checks += 1
    if not ok:
        failures.append(message)


def list_files():
    try:
        out = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
            cwd=ROOT, capture_output=True, text=True, check=True).stdout
        files = [f for f in out.splitlines() if f and os.path.exists(os.path.join(ROOT, f))]
        if files:
            return sorted(set(files))
    except (OSError, subprocess.CalledProcessError):
        pass
    found = []
    for base, dirs, names in os.walk(ROOT):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d != "node_modules"]
        for n in names:
            found.append(os.path.relpath(os.path.join(base, n), ROOT))
    return sorted(found)


def read(path):
    with open(os.path.join(ROOT, path), encoding="utf-8") as fh:
        return fh.read()


def is_external(url):
    url = url.strip()
    if url.startswith("//"):
        url = "https:" + url
    parts = urlsplit(url)
    if parts.scheme in ("http", "https"):
        return parts.hostname not in OWN_HOSTS
    return parts.scheme not in ("", "data")


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lang = None
        self.h1 = 0
        self.in_title = False
        self.title = ""
        self.loads = []
        self.hrefs = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "html":
            self.lang = a.get("lang")
        elif tag == "h1":
            self.h1 += 1
        elif tag == "title":
            self.in_title = True
        if tag == "link":
            rel = (a.get("rel") or "").lower().split()
            if any(r in rel for r in ("stylesheet", "preconnect", "preload", "dns-prefetch", "modulepreload", "icon", "apple-touch-icon", "manifest")):
                self.loads.append(("link " + " ".join(rel), a.get("href") or ""))
        if tag in ("script", "img", "iframe", "audio", "video", "source", "embed") and a.get("src"):
            self.loads.append((tag + " src", a.get("src")))
        if tag == "img" and a.get("srcset"):
            for part in a["srcset"].split(","):
                if part.strip():
                    self.loads.append(("img srcset", part.strip().split()[0]))
        if a.get("style") and "url(" in a["style"]:
            for u in re.findall(r"url\(\s*['\"]?([^'\")]+)", a["style"]):
                self.loads.append(("style url", u))
        if a.get("href") is not None and tag in ("a", "link", "area"):
            self.hrefs.append(a["href"])

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False

    def handle_data(self, data):
        if self.in_title:
            self.title += data


class StoreParser(HTMLParser):
    """The app banner tags, the linked badges, the JSON-LD and the questions."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.banners = []
        self.badges = []
        self.targets = []
        self.json_ld = []
        self.questions = []
        self.link = None
        self.in_json = False
        self.in_summary = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "meta" and (a.get("name") or "").lower() == "apple-itunes-app":
            self.banners.append(a.get("content"))
        elif tag == "a":
            self.link = a
        elif tag == "img" and "/badges/" in (a.get("src") or ""):
            link = self.link or {}
            self.badges.append((link.get("href"), a.get("src"), a.get("alt")))
            self.targets.append(link.get("target"))
        elif tag == "script" and a.get("type") == "application/ld+json":
            self.in_json = True
            self.json_ld.append("")
        elif tag == "summary":
            self.in_summary = True
            self.questions.append("")

    def handle_endtag(self, tag):
        if tag == "a":
            self.link = None
        elif tag == "script":
            self.in_json = False
        elif tag == "summary":
            self.in_summary = False

    def handle_data(self, data):
        if self.in_json:
            self.json_ld[-1] += data
        elif self.in_summary:
            self.questions[-1] += data


def json_questions(node):
    """Every question name in the JSON-LD, in order."""
    if isinstance(node, list):
        return [q for n in node for q in json_questions(n)]
    if not isinstance(node, dict):
        return []
    own = [node.get("name")] if node.get("@type") == "Question" else []
    return own + [q for n in node.values() for q in json_questions(n)]


def internal_target(href):
    path = urlsplit(href).path
    if path == "" or path.endswith("/"):
        path = path + "index.html"
    return path.lstrip("/")


def main():
    files = list_files()
    text_files = [f for f in files if f.lower().endswith(TEXT_EXT)]
    pages = [f for f in files if f.lower().endswith(".html")]

    # 1. No em dash anywhere.
    for f in text_files:
        t = read(f)
        n = t.count(EM_DASH) + sum(t.lower().count(e) for e in EM_DASH_ENTITIES)
        check(n == 0, "em dash: %s has %d" % (f, n))

    # 2. Nothing loaded from another site.
    for f in pages:
        p = PageParser()
        p.feed(read(f))
        bad = [kind + " " + url for kind, url in p.loads if is_external(url)]
        check(not bad, "outside load: %s loads %s" % (f, "; ".join(bad)))
        # inline style blocks
        styles = re.findall(r"<style[^>]*>(.*?)</style>", read(f), re.S | re.I)
        css_urls = []
        for s in styles:
            css_urls += re.findall(r"@import\s+(?:url\()?\s*['\"]?([^'\")\s;]+)", s)
            css_urls += re.findall(r"url\(\s*['\"]?([^'\")]+)", s)
        bad = [u for u in css_urls if is_external(u)]
        check(not bad, "outside load: %s inline style uses %s" % (f, "; ".join(bad)))
    for f in [x for x in files if x.lower().endswith(".css")]:
        t = read(f)
        urls = re.findall(r"@import\s+(?:url\()?\s*['\"]?([^'\")\s;]+)", t)
        urls += re.findall(r"url\(\s*['\"]?([^'\")]+)", t)
        bad = [u for u in urls if is_external(u)]
        check(not bad, "outside load: %s uses %s" % (f, "; ".join(bad)))

    # 3 and 4. Page basics and internal links.
    for f in pages:
        p = PageParser()
        p.feed(read(f))
        check(p.lang == "en-GB", "lang: %s has lang %r" % (f, p.lang))
        check(p.h1 == 1, "h1: %s has %d h1 elements" % (f, p.h1))
        check(p.title.strip() != "", "title: %s has an empty title" % f)
        for href in p.hrefs:
            if href.startswith("/") and not href.startswith("//"):
                target = internal_target(href)
                check(os.path.isfile(os.path.join(ROOT, target)),
                      "internal link: %s links to %s, but %s does not exist" % (f, href, target))

    # 5. Fonts.
    css = read("styles.css") if os.path.exists(os.path.join(ROOT, "styles.css")) else ""
    font_urls = re.findall(r"url\(\s*['\"]?([^'\")]+\.woff2?)['\"]?\s*\)", css)
    for u in font_urls:
        target = internal_target(u) if u.startswith("/") else u
        check(os.path.isfile(os.path.join(ROOT, target)), "font: styles.css uses %s, which does not exist" % u)
    font_files = []
    if os.path.isdir(os.path.join(ROOT, "fonts")):
        font_files = sorted(n for n in os.listdir(os.path.join(ROOT, "fonts")) if n.lower().endswith(".woff2"))
    used = {os.path.basename(urlsplit(u).path) for u in font_urls}
    for n in font_files:
        check(n in used, "font: fonts/%s is not used by styles.css" % n)

    # 6. The two email logos.
    for path, want in EMAIL_LOGOS.items():
        full = os.path.join(ROOT, path)
        exists = os.path.isfile(full)
        check(exists, "email logo: %s does not exist" % path)
        data = b""
        if exists:
            with open(full, "rb") as fh:
                data = fh.read()
        check(exists and data.startswith(PNG_SIGNATURE),
              "email logo: %s does not start with the PNG signature" % path)
        got = hashlib.sha256(data).hexdigest() if exists else "missing"
        check(got == want, "email logo: %s has SHA-256 %s, expected %s" % (path, got, want))
        name = os.path.basename(path)
        users = [f for f in text_files if name in read(f)]
        check(not users, "email logo: %s is referenced by %s" % (path, ", ".join(users)))

    # 7, 8 and 9. The app banner, the store badges and the JSON-LD.
    for f in sorted(set(pages) | set(STORE_PAGES)):
        p = StoreParser()
        if f in pages:
            p.feed(read(f))
        want = [APP_BANNER] if f in STORE_PAGES else []
        check(p.banners == want, "app banner: %s has %r, expected %r" % (f, p.banners, want))
        if f in STORE_PAGES:
            check(p.badges == BADGES, "store badges: %s has %r" % (f, p.badges))
            check(p.badges and not any(p.targets), "store badges: %s has none, or one opens a new tab" % f)
        try:
            data = [json.loads(block) for block in p.json_ld]
            check(True, "")
        except ValueError as err:
            data = []
            check(False, "JSON-LD: %s does not parse: %s" % (f, err))
        check(json_questions(data) == [q.strip() for q in p.questions],
              "JSON-LD: the questions in %s are not the visible ones" % f)
    for _, src, _ in BADGES:
        check(os.path.isfile(os.path.join(ROOT, src.lstrip("/"))), "store badges: %s does not exist" % src)

    # 10. The VoiceOver page is in the sitemap.
    sitemap = read("sitemap.xml") if "sitemap.xml" in files else ""
    check(sitemap.count("<loc>https://ryxapp.com/%s</loc>" % VOICEOVER_PAGE) == 1,
          "sitemap: %s is not listed once" % VOICEOVER_PAGE)

    # 11. Words our marketing rules keep off these pages.
    for f in STORE_PAGES + ("llms.txt",):
        t = read(f).lower() if f in files else None
        for w in BANNED_WORDS:
            check(t is not None and w.lower() not in t,
                  "word: %s %s" % (f, "does not exist" if t is None else "says " + w))

    for m in failures:
        print("FAIL  " + m)
    if failures:
        print("FAIL: %d of %d checks failed" % (len(failures), checks))
        return 1
    print("PASS: %d checks" % checks)
    return 0


if __name__ == "__main__":
    sys.exit(main())
