# -*- coding: utf-8 -*-
"""Stamp one canonical footer into every hand-written page.

The site sets .nojekyll, so there are no server-side includes: every footer is
literal HTML in the page. Left to hand-editing they drift, and they had --
/comments/ was missing its Guestbook link, /support/ its Support link,
license.html and /editions/first-edition/ had no route back to the book at all,
and the contact address appeared on four pages out of twelve for no reason.

Four of the six links -- Books, Paintings, Guestbook, Support -- are also tabs in
the bottom bar on a phone, where they sit under the reader's thumb the whole time.
They are marked class="foot-link is-tab" and the stylesheet hides just those below
761px, so a phone footer reads "(c) 2026 Amir Arasteh . License . Telegram" and
the desktop footer is unchanged.

This script owns the footer for the twelve hand-written pages. The 111 generated
Opening pages and the generated /sedaha/languages/ page get the same footer by
importing footer_html() from here, so `python build_read_pages.py` cannot
silently revert them.

    python sync_footers.py           rewrite
    python sync_footers.py --check   report drift, change nothing

After changing anything here, run build_read_pages.py too so the generated
pages pick the change up.
"""
import argparse
import io
import re
import sys
from pathlib import Path

SITE = Path(__file__).resolve().parent
EMAIL = "amirarasteh.art@gmail.com"

# On a phone the app shell puts these same destinations under the thumb, one tap
# away, so repeating them in the footer is furniture. Derived from the tab set,
# not typed again: adding a tab there retires its footer link here by itself.
from sync_appnav import SHELL, TABS  # noqa: E402 - a data import, and it imports nothing back
TAB_KEYS = {key for key, *_rest in TABS}

# The canonical set, in reading order. Keys are what a page passes to `omit`
# when the link would point at the page you are already on.
LINKS = [
    ("books",     "/sedaha/",      "Books"),
    # back to the index, like the nav tab: a second gallery exists now
    ("paintings", "/paintings/",      "Paintings"),
    ("guestbook", "/comments/",    "Guestbook"),
    ("support",   "/support/",     "Support"),
    ("license",   "/license.html", "License"),
    # everyone who helped (author 2026-11-23); the books point here instead of naming reviewers
    ("thanks",    "/thanks/",      "Thanks"),
    ("about",     "/about/",       "About"),
    ("telegram",  "https://t.me/Sounds_AmirArasteh", "Telegram"),
    # the paintings' own account (author 2026-12-07)
    ("instagram", "https://www.instagram.com/arasteh.art/", "Instagram"),
]

# The painting is a CSS background, not an <img>, so that the dark variant follows
# the reader's own theme choice and not only the system's: the theme switch works by
# re-pointing the stylesheet's dark media rule, which a <picture media=...> ignores.
# The link already names itself, so nothing is lost by the image having no alt.
LOGO = """    <a class="foot-logo" href="/" aria-label="Arasteh, home"></a>
"""


def footer_html(omit: str = "", logo: bool = True, panel: bool = False,
                lang: str = "en") -> str:
    """The whole <footer> element, indented to sit at column 0 of a page body.

    omit  -- key of the one link to leave out, because it points at this page
    logo  -- False only on the homepage, which the logo would link to itself
    panel -- the homepage wraps its footer in .foot-panel to sit on the hero
    lang  -- a language with a shell of its own (sync_appnav.SHELL) gets the footer
             in its own words; any other keeps the English one
    """
    words = SHELL.get(lang, {})
    pad = "      " if panel else "    "
    shown = [(key, href, words.get("tabs", {}).get(key) or words.get(key) or label)
             for key, href, label in LINKS if key != omit]

    # Each link carries its own leading separator, so hiding a link on phones
    # takes its "&middot;" with it and the line never opens with a stray dot.
    # The address moves to its own line: six links plus an email wrap badly.
    lines = ['%s<span class="foot-link%s"> &middot; <a href="%s">%s</a></span>'
             % (pad, " is-tab" if key in TAB_KEYS else "", href, label)
             for key, href, label in shown]
    lines.append('%s<br>%s <a href="mailto:%s">%s</a>'
                 % (pad, words.get("contact", "Contact:"), EMAIL, EMAIL))
    body = "\n".join(lines) + "\n"

    copyright_line = words.get("copyright", "&copy; 2026 Amir Arasteh")
    inner = (LOGO.replace('"Arasteh, home"', '"%s"' % words["logo"]) if words else LOGO) \
        if logo else ""
    if panel:
        inner += ('    <div class="foot-panel">\n'
                  '      ' + copyright_line + '\n'
                  + body + "    </div>\n")
    else:
        inner += "    " + copyright_line + "\n" + body

    # English on every page whose language has no shell of its own, including the
    # 111 that are not in English: say so, so a screen reader announces it in an
    # English voice. See the same note in sync_appnav.
    if words:
        return ('<footer class="site-footer" lang="%s" dir="%s">\n' % (lang, words["dir"])
                + '  <div class="container">\n' + inner + '  </div>\n</footer>')
    return ('<footer class="site-footer" lang="en" dir="ltr">\n'
            '  <div class="container">\n'
            + inner +
            '  </div>\n'
            '</footer>')


# Hand-written pages only. /sedaha/languages/ and the 111 Opening pages are
# generated -- listing them here would fight build_read_pages.py.
# /sedaha/read/ (English), /read/fa/ and /read/da/ ARE hand-written.
PAGES = [
    ("index.html",                        dict(logo=False, panel=True)),
    ("404.html",                          dict()),
    ("license.html",                      dict(omit="license")),
    ("support/index.html",                dict(omit="support")),
    ("thanks/index.html",                 dict(omit="thanks")),
    ("about/index.html",                  dict(omit="about")),
    ("comments/index.html",               dict(omit="guestbook")),
    # the footer's Paintings link points at the index again, so it is the INDEX
    # that omits it as a self-link; each gallery keeps it as the way back up
    ("paintings/index.html",              dict(omit="paintings")),
    ("paintings/sounds/index.html",       dict()),
    ("paintings/boteh-jegheh/index.html", dict()),
    ("sedaha/index.html",                 dict(omit="books")),
    ("editions/first-edition/index.html", dict()),
    ("sedaha/read/index.html",            dict()),
    ("sedaha/read/fa/index.html",         dict(lang="fa")),   # Persian shell
    ("sedaha/read/da/index.html",         dict()),
]

# attributes are allowed: the footer carries lang="en" dir="ltr" now, and anchoring
# on the closing ">" meant this could stamp a page once and never find it again.
# Same trap as sync_appnav's skip-link pattern. Never anchor on a tag's ">".
FOOTER_RE = re.compile(r'<footer class="site-footer"[^>]*>.*?</footer>', re.S)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true",
                    help="report pages whose footer is out of date, change nothing")
    args = ap.parse_args()

    stale, written, missing = [], [], []

    for rel, opts in PAGES:
        path = SITE / rel
        if not path.exists():
            missing.append(rel)
            continue
        html = io.open(path, encoding="utf-8").read()
        if not FOOTER_RE.search(html):
            missing.append(rel + "  (no <footer class=\"site-footer\">)")
            continue
        want = footer_html(**opts)
        new = FOOTER_RE.sub(lambda _m: want, html, count=1)
        if new == html:
            continue
        if args.check:
            stale.append(rel)
        else:
            io.open(path, "w", encoding="utf-8", newline="").write(new)
            written.append(rel)

    for rel in missing:
        print("[warn] skipped %s" % rel)

    if args.check:
        for rel in stale:
            print("[stale] %s" % rel)
        print("[%s] %d hand-written pages, %d out of date"
              % ("drift" if stale else "ok", len(PAGES) - len(missing), len(stale)))
        return 1 if stale else 0

    for rel in written:
        print("[write] %s" % rel)
    print("[ok] %d hand-written pages, %d rewritten"
          % (len(PAGES) - len(missing), len(written)))
    if written:
        print("       now run: python build_read_pages.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
