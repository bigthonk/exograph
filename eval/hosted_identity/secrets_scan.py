"""Looks for bearer tokens where none may be: files, git objects, command lines, output.

A finding names the place and the credential's label, and never the token.
"""

import os
import stat
import subprocess

from client import TOKEN


def found_in(data, tokens, strangers=True):
    """The labels of the tokens in `data` (bytes): the whole token or either half of its
    secret. A token of nobody known is a finding too, but for where others work as well."""
    labels = {t.label for t in tokens for half in t.halves if half.encode() in data}
    known = {t.text for t in tokens}
    for match in TOKEN.finditer(data.decode("latin-1")) if strangers else ():
        if match.group(0) not in known:
            labels.add("a token of no known credential")
    return sorted(labels)


def fail(error):
    raise error


def live_files(top):
    """(path from `top`, content) of the regular files below it while a server works
    there: without git's own, which come and go with every commit."""
    def gone(error):
        if not isinstance(error, FileNotFoundError):
            raise error

    for folder, folders, names in os.walk(top, onerror=gone):
        folders[:] = [name for name in folders if name != ".git"]
        for name in names:
            path = os.path.join(folder, name)
            try:
                with open(path, "rb") as f:
                    yield os.path.relpath(path, top), f.read()
            except FileNotFoundError:
                pass        # a file that is written beside its place and renamed


def files(top):
    """(path from `top`, content) of every regular file below it. A folder or a file
    that cannot be read is an error."""
    for folder, _, names in os.walk(top, onerror=fail):
        for name in names:
            path = os.path.join(folder, name)
            if stat.S_ISREG(os.lstat(path).st_mode):
                with open(path, "rb") as f:
                    yield os.path.relpath(path, top), f.read()


def names(top):
    """Every path below `top` and the target of every link, one a line."""
    out = []
    for folder, folders, others in os.walk(top, onerror=fail):
        for name in folders + others:
            path = os.path.join(folder, name)
            out.append(os.fsencode(os.path.relpath(path, top)))
            if stat.S_ISLNK(os.lstat(path).st_mode):
                out.append(os.fsencode(os.readlink(path)))
    return b"\n".join(out)


def git_objects(top, env):
    """(path of the repository, every object in it, unpacked). Loose objects are
    compressed, so a scan of the files alone would see nothing in them."""
    for folder, folders, _ in os.walk(top, onerror=fail):
        if "objects" in folders and os.path.isfile(os.path.join(folder, "HEAD")):
            # Run from inside it: a path is no argument, whatever somebody put into it.
            done = subprocess.run(["git", "--git-dir", ".", "cat-file", "--batch-all-objects", "--batch"],
                                  capture_output=True, env=env, timeout=120, cwd=folder)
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
