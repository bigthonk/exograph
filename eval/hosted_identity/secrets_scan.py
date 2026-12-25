"""Looks for bearer tokens where none may be: files, git objects, command lines, output.

A finding names the place and the credential's label, and never the token.
"""

import os
import subprocess

from client import TOKEN


def found_in(data, tokens):
    """The labels of the tokens in `data` (bytes): the whole token or either half of its
    secret. A token of nobody known is a finding too."""
    labels = {t.label for t in tokens for half in t.halves if half.encode() in data}
    known = {t.text for t in tokens}
    for match in TOKEN.finditer(data.decode("latin-1")):
        if match.group(0) not in known:
            labels.add("a token of no known credential")
    return sorted(labels)


def fail(error):
    raise error


def files(top):
    """(path from `top`, content) of every regular file below it. A folder or a file
    that cannot be read is an error."""
    for folder, _, names in os.walk(top, onerror=fail):
        for name in names:
            path = os.path.join(folder, name)
            if os.path.isfile(path) and not os.path.islink(path):
                with open(path, "rb") as f:
                    yield os.path.relpath(path, top), f.read()


def names(top):
    """Every path below `top` and the target of every link, one a line."""
    out = []
    for folder, folders, others in os.walk(top, onerror=fail):
        for name in folders + others:
            path = os.path.join(folder, name)
            out.append(os.fsencode(os.path.relpath(path, top)))
            if os.path.islink(path):
                out.append(os.fsencode(os.readlink(path)))
    return b"\n".join(out)


def git_objects(top, env):
    """(path of the repository, every object in it, unpacked). Loose objects are
    compressed, so a scan of the files alone would see nothing in them."""
    for folder, folders, _ in os.walk(top, onerror=fail):
        if "objects" in folders and os.path.isfile(os.path.join(folder, "HEAD")):
            done = subprocess.run(["git", "--git-dir", folder, "cat-file", "--batch-all-objects", "--batch"],
                                  capture_output=True, env=env, timeout=120)
            if done.returncode:
                raise RuntimeError("git cat-file ended with %d" % done.returncode)
            yield os.path.relpath(folder, top), done.stdout


def command_lines():
    """The arguments of every process this user can list, one a line."""
    return subprocess.run(["ps", "-A", "-ww", "-o", "args="], capture_output=True, timeout=60).stdout


def environment(pid):
    """What the process was started with, or None where /proc does not say."""
    try:
        with open("/proc/%d/environ" % pid, "rb") as f:
            return f.read()
    except OSError:
        return None
