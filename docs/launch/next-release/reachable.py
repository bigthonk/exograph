#!/usr/bin/env python3
"""Lists the folders of UI code that came after the candidate and that no page of the app opens.

    python3 docs/launch/next-release/reachable.py <candidate commit> <later commit>

For a whole build, give v0.1.0 first: it has no web UI, so all of the later one counts as new.

Follows the imports of both commits from ui/src/main.tsx and reads nothing but Git. An import
whose path is put together when the program runs is missed; ui/src has none. An import of
types alone counts too. So a folder listed here is not opened, but one that is not listed still
has to be seen in the app: README.md names the browser journeys for that.
"""

import posixpath
import re
import subprocess
import sys

START = "ui/src/main.tsx"
IMPORT = re.compile(r"""(?:\bfrom|\bimport)\s*\(?\s*['"`](\.[^'"`?$]+)['"`?]""")


def sources(commit):
    """The files under ui/src at a commit, by path."""
    names = subprocess.run(["git", "ls-tree", "-r", "--name-only", commit, "ui/src"],
                           capture_output=True, text=True, check=True).stdout.splitlines()
    asked = "".join("%s:%s\n" % (commit, n) for n in names).encode()
    out = subprocess.run(["git", "cat-file", "--batch"], input=asked, capture_output=True, check=True).stdout
    files, at = {}, 0
    for name in names:
        head = out.index(b"\n", at)
        size = int(out[at:head].split()[2])
        files[name] = out[head + 1:head + 1 + size].decode(errors="replace")
        at = head + size + 2
    return files


def reached(files):
    """The files that START imports, directly or not."""
    seen, todo = set(), [START] if files else []
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        for path in IMPORT.findall(files[name]):
            path = posixpath.normpath(posixpath.join(posixpath.dirname(name), path))
            found = [p for p in (path, path + ".ts", path + ".tsx", path + "/index.ts", path + "/index.tsx") if p in files]
            if not found:
                raise ValueError("%s imports %s, which is not there" % (name, path))
            todo.append(found[0])
    return seen


def unopened(before, after):
    """The folders with files that `after` adds, when `after` opens none of those files."""
    folders, opened = set(), reached(after)
    for name in set(after) - set(before):
        folders.add(posixpath.dirname("/".join(name.split("/")[:5])))
    shut = {f for f in folders if not any(n.startswith(f + "/") for n in opened)}
    return sorted(f for f in shut if posixpath.dirname(f) not in shut)      # the outermost


def main():
    if len(sys.argv) != 3:
        sys.exit("usage: reachable.py <candidate commit> <later commit>")
    before, after = map(sources, sys.argv[1:])
    new = sorted(reached(after) - reached(before))
    print("files the app opens now and did not before: %s" % (
        " ".join(new) or "none" if before else "all %d, the first commit has no web UI" % len(new)))
    folders = unopened(before, after)
    print("%d new folders that no page opens:" % len(folders), *folders, sep="\n  ")


if __name__ == "__main__":
    main()
