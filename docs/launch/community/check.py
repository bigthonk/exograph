#!/usr/bin/env python3
"""Check the early-tester pages: their links, and the form they fill in.

    python3 docs/launch/community/check.py          # offline, against this checkout
    python3 docs/launch/community/check.py --live   # also asks the public addresses

It needs only Python 3.9, uses no account and changes nothing.
"""

import json
import pathlib
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[2]
REPO = "https://github.com/bigthonk/exograph"
API = "https://api.github.com/repos/bigthonk/exograph"
PRIVATE = REPO + "/security/advisories/new"
NEW_ISSUE = REPO + "/issues/new"
PRIVACY = "before-you-post.md"
# What a tester reads. Each has to name the private route, and the privacy page if it is
# another one.
PUBLIC = ("welcome.md", "feedback.md", "first-contribution.md", PRIVACY)
# GitHub sends a signed-out reader to its sign-in page for these.
SIGN_IN = (NEW_ISSUE, PRIVATE)
LINK = re.compile(r"\[(?:[^\[\]]|\[[^\[\]]*\])+\]\(([^()\s]+)\)")
FENCE = re.compile(r"^(```+)[^\n]*\n(.*?)^\1[ \t]*$", re.S | re.M)


def links(text):
    """The targets of the links in a page, without its code."""
    return LINK.findall(re.sub(r"`[^`\n]*`", "code", FENCE.sub("", text)))


def anchors(text):
    """The ids that GitHub gives to the headings of a page."""
    seen, out = {}, set()
    for heading in re.findall(r"^#{1,6} +(.+?) *$", FENCE.sub("", text), re.M):
        heading = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading).replace("`", "")
        slug = re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")
        count = seen.get(slug, 0)
        seen[slug] = count + 1
        out.add(f"{slug}-{count}" if count else slug)
    return out


def local(page, target):
    """The file and anchor a target names in this checkout, or None for another address."""
    for prefix in (REPO + "/blob/main/", REPO + "/tree/main/"):
        if target.startswith(prefix):
            path, _, anchor = target[len(prefix):].partition("#")
            return ROOT / path, anchor
    if target.startswith(REPO + "#"):
        return ROOT / "README.md", target.partition("#")[2]
    if re.match(r"[a-z][a-z0-9+.-]*:", target):
        return None
    path, _, anchor = target.partition("#")
    return (page.parent / path if path else page), anchor


def form(text):
    """The questions printed in feedback.md."""
    blocks = [body for body in re.findall(r"^```markdown\n(.*?)^```$", text, re.S | re.M)]
    return blocks[0] if len(blocks) == 1 else None


def offline(folder=HERE):
    problems = []
    pages = sorted(folder.glob("*.md"))
    for page in pages:
        text = page.read_text(encoding="utf-8")
        targets = links(text)
        for target in targets:
            found = local(page, target)
            if found is None:
                if not target.startswith("https://"):
                    problems.append(f"{page.name}: not an https address: {target}")
                continue
            path, anchor = found
            if not path.exists():
                problems.append(f"{page.name}: no such file: {target}")
            elif anchor and (path.suffix != ".md"
                             or anchor not in anchors(path.read_text(encoding="utf-8"))):
                problems.append(f"{page.name}: no such heading: {target}")
        if page.name in PUBLIC:
            if PRIVATE not in targets:
                problems.append(f"{page.name}: does not link to the private report")
            if page.name != PRIVACY and not any(
                    t.partition("#")[0].endswith(PRIVACY) for t in targets):
                problems.append(f"{page.name}: does not link to {PRIVACY}")
        if page.name == "welcome.md":
            # GitHub resolves a relative link in an issue against the issue's own address.
            problems += [f"welcome.md: a relative link breaks in an issue: {t}"
                         for t in targets if not t.startswith("https://")]
        if page.name == "feedback.md":
            problems += feedback(text, targets)
        if page.name == "triage.md" and not labels(text):
            problems.append("triage.md: expected a table of labels, each name in backticks")
    missing = set(PUBLIC) - {page.name for page in pages}
    return problems + [f"{name}: missing" for name in sorted(missing)]


def feedback(text, targets):
    asked = form(text)
    if asked is None:
        return ["feedback.md: expected one block of questions"]
    filled = [t for t in targets if t.startswith(NEW_ISSUE + "?")]
    if len(filled) != 1:
        return ["feedback.md: expected one link that fills in the form"]
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(filled[0]).query)
    problems = []
    if query.get("body") != [asked]:
        problems.append("feedback.md: the link fills in other questions than the page prints")
    if set(query) != {"title", "body"}:
        # Anything else, such as labels, needs rights a tester does not have.
        problems.append("feedback.md: the link may set only the title and the body")
    if len(filled[0]) > 4000:
        problems.append("feedback.md: the link is too long to rely on")
    return problems


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def get(url):
    """Status, new address and body of one request, without following a redirect."""
    request = urllib.request.Request(url, headers={"User-Agent": "exograph-link-check"})
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=30) as answer:
            return answer.status, "", answer.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        with error:
            return error.code, error.headers.get("Location") or "", ""


def live(folder=HERE, get=get):
    """The public addresses, as someone sees them who is not signed in."""
    problems = []
    addresses = {}
    for page in sorted(folder.glob("*.md")):
        for target in links(page.read_text(encoding="utf-8")):
            if target.startswith("https://"):
                addresses.setdefault(target.partition("#")[0], page.name)
    for url, page in sorted(addresses.items()):
        status, to, _ = get(url)
        if url.partition("?")[0] in SIGN_IN:
            if status != 302 or not to.startswith("https://github.com/login?"):
                problems.append(f"{page}: {status}, expected the sign-in page: {url}")
        elif status != 200:
            problems.append(f"{page}: {status}: {url}")

    status, _, body = get(REPO + "/security")
    if status != 200 or "Report a vulnerability" not in body:
        problems.append("the security page does not offer a private report")

    status, _, body = get(API)
    if status != 200:
        problems.append(f"{status}: could not read the repository's settings")
    else:
        settings = json.loads(body)
        if settings["has_discussions"]:
            problems.append("Discussions is on, but welcome.md says that it is off")
        if not settings["has_issues"]:
            problems.append("Issues is off, and the pages send people there")

    status, _, body = get(API + "/labels?per_page=100")
    if status != 200:
        problems.append(f"{status}: could not read the labels")
    else:
        known = {label["name"] for label in json.loads(body)}
        used = set(labels((folder / "triage.md").read_text(encoding="utf-8")) or ())
        problems += [f"triage.md: no such label: {name}" for name in sorted(used - known)]
    return problems


def labels(text):
    """The labels in the table of triage.md, or None if a row does not name one."""
    rows = text.partition("| Label |")[2].partition("\n\n")[0].splitlines()[2:]
    names = [re.match(r"\| `([^`]+)` \|", row) for row in rows]
    return [name.group(1) for name in names] if rows and all(names) else None


def main(args):
    if args not in ([], ["--live"]):
        print(__doc__, file=sys.stderr)
        return 2
    problems = offline() + (live() if args else [])
    for problem in problems:
        print(problem)
    if not problems:
        print("OK: " + ("pages, public addresses, settings and labels" if args else "pages"))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
