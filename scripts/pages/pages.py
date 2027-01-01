#!/usr/bin/env python3
"""Build and check the export of site/ that is published at https://exograph.ai/.

    pages.py export REVISION DIR     write the public files of a commit's site/ to DIR
    pages.py compare DIR             say what DIR would change on the live site
    pages.py check DIR               serve DIR on this machine and check every address
    pages.py check DIR --live        check that https://exograph.ai/ serves exactly DIR

Standard library only. Exit status: 0 good, 1 a check failed, 2 could not run.
docs/launch/pages.md says how .github/workflows/pages.yml uses it.
"""

import argparse
import functools
import http.client
import http.server
import pathlib
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

BASE = "https://exograph.ai/"
# Where the site was once meant to be. No published file may name it.
OLD_HOST = "bigthonk.github.io"

# Files that must be in every export: the routes and the pictures other sites link to.
LAUNCH_PAGES = ("index.html", "atlas/index.html", "start/index.html", "mission/index.html")
REQUIRED = (
    *LAUNCH_PAGES,
    "robots.txt",
    "sitemap.xml",
    "demo/index.html",
    "scenarios/index.html",
    "favicon.svg",
    "social/card.png",
)
# Kept in the repository, not published. Tests and READMEs are left out by name (left_out).
SOURCE_ONLY = ("social/card.svg",)
# The kinds of file the site may publish. Any other kind stops the export, so that a new
# kind is a decision made here and not an accident.
TEXT = {".html", ".css", ".js", ".mjs", ".svg", ".json", ".txt", ".xml", ".md", ".vtt"}
BINARY = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".woff2", ".mp4"}
# Written by the export: the commit the published files came from.
REVISION = "revision.txt"

# Addresses that must lead to the site, and where each must end.
REDIRECTS = {
    "http://exograph.ai/": BASE,
    "http://www.exograph.ai/": BASE,
    "https://www.exograph.ai/": BASE,
    "https://www.exograph.ai/demo/": BASE + "demo/",
    "https://bigthonk.github.io/exograph/": BASE,
}


class Failure(Exception):
    """The command could not run."""


def git(repo, *args):
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True)
    if done.returncode != 0:
        raise Failure(f"git {args[0]}: {done.stderr.decode(errors='replace').strip()}")
    return done.stdout


# --- export ---------------------------------------------------------------------------


def left_out(path):
    """Whether a file of site/ is source or a test, which stay in the repository."""
    *folders, name = path.split("/")
    return (
        name == "README.md"
        or ".test." in name
        or any(folder == "tests" or folder.endswith("-tests") for folder in folders)
        or path in SOURCE_ONLY
    )


def entries(repo, commit):
    """(name under site/, mode, blob) of every file of a commit's site/."""
    listing = git(repo, "ls-tree", "-r", "-z", "--full-tree", commit, "--", "site/")
    for entry in listing.decode().split("\0")[:-1]:
        about, path = entry.split("\t", 1)
        mode, _, blob = about.split(" ")
        yield path.removeprefix("site/"), mode, blob


def add_analytics(path, depth):
    """Keep the source site offline. Only published HTML gets the loader and CSP exceptions."""
    html = path.read_text()
    prefix = '<meta http-equiv="Content-Security-Policy" content="'
    if prefix not in html:
        # The legacy demo has no policy in its standalone version.
        policy = "default-src 'none'; style-src 'self'; img-src 'self'; base-uri 'none'; form-action 'none'"
        html = html.replace("<head>", f'<head>\n{prefix}{policy}">', 1)
    start, policy = html.split(prefix, 1)
    policy, rest = policy.split('"', 1)
    rules = [rule for rule in policy.split("; ") if rule not in ("script-src 'self'", "connect-src 'none'")]
    rules.extend(["script-src 'self' https://cloud.umami.is/script.js",
                  "connect-src https://gateway.umami.is/api/send"])
    html = start + prefix + "; ".join(rules) + '"' + rest
    loader = '<script defer src="' + "../" * depth + 'analytics.js"></script>'
    path.write_text(html.replace("</head>", loader + "\n</head>", 1))


def export(repo, revision, out):
    """Write the public files of `revision`'s site/ to `out`; return (commit, problems).

    Everything is read from the commit, so nothing that is only in the working tree can
    get in. `out` must be new or empty, so nothing of an earlier export can stay.
    """
    commit = git(repo, "rev-parse", "--verify", f"{revision}^{{commit}}").decode().strip()
    out = pathlib.Path(out)
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise Failure(f"{out} is not an empty folder")
    out.mkdir(parents=True, exist_ok=True)
    problems = []
    for name, mode, blob in entries(repo, commit):
        path = f"site/{name}"
        if left_out(name):
            continue
        if mode not in ("100644", "100755"):
            problems.append(f"{path}: not a regular file")
        elif any(part.startswith(".") for part in name.split("/")):
            problems.append(f"{path}: hidden files are not published")
        elif pathlib.PurePosixPath(name).suffix not in TEXT | BINARY:
            problems.append(f"{path}: this kind of file is not in the list in scripts/pages/pages.py")
        elif name == REVISION:
            problems.append(f"{path}: the export writes this file itself")
        else:
            target = out / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(git(repo, "cat-file", "blob", blob))
    if (out / "analytics.js").is_file():
        for path in out.rglob("index.html"):
            add_analytics(path, len(path.relative_to(out).parts) - 1)
    (out / REVISION).write_text(commit + "\n")
    return commit, problems + inspect(out)


class Head(HTMLParser):
    """The full addresses a page gives for itself and for its picture."""

    def __init__(self, text):
        super().__init__()
        self.own, self.pictures = [], []
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = {name: value or "" for name, value in attrs}
        if tag == "link" and "canonical" in attrs.get("rel", "").lower().split():
            self.own.append(("canonical", attrs.get("href", "")))
        if tag == "meta":
            name = (attrs.get("property") or attrs.get("name") or "").lower()
            if name in ("og:url", "twitter:url"):
                self.own.append((name, attrs.get("content", "")))
            if name in ("og:image", "og:image:url", "og:image:secure_url", "twitter:image",
                        "twitter:image:src"):
                self.pictures.append((name, attrs.get("content", "")))


def address(name):
    """The public address of an exported file."""
    if name == "index.html" or name.endswith("/index.html"):
        name = name.removesuffix("index.html")
    return BASE + urllib.parse.quote(name)


def files(folder):
    folder = pathlib.Path(folder)
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())


def inspect(folder):
    """What is wrong with an export, as a list of sentences."""
    folder = pathlib.Path(folder)
    names = files(folder)
    problems = [f"{name}: missing from the export" for name in REQUIRED if name not in names]
    pictures = {address(name) for name in names}
    for name in names:
        if pathlib.PurePosixPath(name).suffix not in TEXT:
            continue
        try:
            text = (folder / name).read_text(encoding="utf-8")
        except UnicodeDecodeError:
            problems.append(f"{name}: not UTF-8 text")
            continue
        if OLD_HOST in text.lower():
            problems.append(f"{name}: names the old address {OLD_HOST}")
        if not name.endswith(".html"):
            continue
        head = Head(text)
        for what, url in head.own:
            if url != address(name):
                problems.append(f"{name}: {what} is {url!r}, not {address(name)}")
        for what, url in head.pictures:
            if url not in pictures:
                problems.append(f"{name}: {what} is {url!r}, which the export does not hold")
        if name in LAUNCH_PAGES:
            given = {what for what, _ in head.own + head.pictures}
            for what in ("canonical", "og:url", "og:image"):
                if what not in given:
                    problems.append(f"{name}: has no {what}")
    return problems


# --- the served site ------------------------------------------------------------------


def fetch(url):
    """(status, address after redirects, content type, body); status 0 means no answer."""
    request = urllib.request.Request(url, headers={"User-Agent": "exograph-pages-check"})
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:
            return answer.status, answer.geturl(), answer.headers.get_content_type(), answer.read()
    except urllib.error.HTTPError as error:
        with error:
            return error.code, error.geturl(), "", b""
    except (OSError, ValueError, http.client.HTTPException) as error:
        return 0, url, "", str(error).encode()


def said(status, body):
    return f"answered {status}" if status else f"gave no answer ({body.decode(errors='replace')})"


def look(folder, base, live, absent=()):
    """Fetch every address of the export under `base`; return what is wrong.

    `absent` names the files that must not be there.
    """
    folder = pathlib.Path(folder)
    names = files(folder)
    problems = []

    def expect(url, end, content=None, kind=None):
        status, final, found, body = fetch(url)
        if status != 200:
            problems.append(f"{url}: {said(status, body)}, expected 200")
        elif final != end:
            problems.append(f"{url}: ended at {final}, expected {end}")
        elif content is not None and body != content:
            problems.append(f"{url}: does not serve the exported file")
        elif kind and found != kind:
            problems.append(f"{url}: served as {found}, expected {kind}")

    for name in names:
        content = (folder / name).read_bytes()
        kind = "text/html" if name.endswith(".html") else None
        url = base + urllib.parse.quote(name)
        expect(url, url, content, kind)
        if name == "index.html" or name.endswith("/index.html"):
            route = url.removesuffix("index.html")
            expect(route, route, content, kind)
            if route != base:
                expect(route.removesuffix("/"), route, content, kind)
    for name in absent:
        url = base + urllib.parse.quote(name)
        status, _, _, body = fetch(url)
        if status != 404:
            problems.append(f"{url}: {said(status, body)}, expected 404")
    if live:
        for url, end in REDIRECTS.items():
            expect(url, end)
    return problems


def check_live(folder, wait, absent=(), pause=15):
    """Look until all is right or `wait` seconds are over: caches may keep files a while."""
    until = time.monotonic() + wait
    while True:
        problems = look(folder, BASE, live=True, absent=absent)
        if not problems or time.monotonic() >= until:
            return problems
        print(f"{len(problems)} not right yet, first: {problems[0]}", flush=True)
        time.sleep(pause)


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def check_local(folder, absent=()):
    handler = functools.partial(Quiet, directory=str(folder))
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            return look(folder, f"http://127.0.0.1:{server.server_port}/", live=False, absent=absent)
        finally:
            server.shutdown()


def compare(repo, folder, base=BASE):
    """Lines that say how the export differs from what `base` serves now."""
    lines = []
    status, _, _, body = fetch(base + REVISION)
    try:
        if status != 200:
            raise Failure(f"{base}{REVISION} {said(status, body)}")
        public = {name for name, _, _ in entries(repo, body.decode().strip()) if not left_out(name)}
        lines += [f"removed  {name}" for name in sorted(public.difference(files(folder)))]
    except (Failure, ValueError) as error:
        lines.append(f"unknown  which files would be removed ({error})")
    for name in files(folder):
        status, _, _, body = fetch(base + urllib.parse.quote(name))
        if status == 404:
            lines.append(f"new      {name}")
        elif status != 200:
            lines.append(f"unknown  {name} ({said(status, body)})")
        elif body != (pathlib.Path(folder) / name).read_bytes():
            lines.append(f"changed  {name}")
        else:
            lines.append(f"same     {name}")
    return lines


# --- command line ---------------------------------------------------------------------


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("export", help="write a commit's public files to a new folder")
    one.add_argument("revision")
    one.add_argument("dir")
    one = commands.add_parser("compare", help="say what an export would change on the live site")
    one.add_argument("dir")
    one = commands.add_parser("check", help="check an export as it is served")
    one.add_argument("dir")
    one.add_argument("--live", action="store_true", help=f"look at {BASE}, not at a local server")
    one.add_argument("--wait", type=int, default=0, metavar="SECONDS",
                     help="with --live, how long to wait for it to become right")
    args = parser.parse_args(argv)
    try:
        if args.command == "export":
            commit, problems = export(".", args.revision, args.dir)
            good = f"exported {len(files(args.dir))} files of {commit} to {args.dir}"
        else:
            revision = pathlib.Path(args.dir) / REVISION
            if not revision.is_file():
                raise Failure(f"{args.dir} is not an export (it has no {REVISION})")
            if args.command == "compare":
                print("\n".join(compare(".", args.dir)))
                return 0
            absent = [name for name, _, _ in entries(".", revision.read_text().strip()) if left_out(name)]
            if args.live:
                problems = check_live(args.dir, args.wait, absent)
            else:
                problems = check_local(args.dir, absent)
            good = f"{BASE if args.live else 'a local server'} serves the {len(files(args.dir))} exported files"
    except (Failure, OSError, UnicodeDecodeError) as error:
        print(f"pages.py: {error}", file=sys.stderr)
        return 2
    for problem in problems:
        print(f"FAILED {problem}", file=sys.stderr)
    if not problems:
        print(good)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
