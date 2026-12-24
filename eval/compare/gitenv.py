"""git for the harness: nothing of the user's, in this process and in what it starts.

Importing this file drops every GIT_ variable (a GIT_DIR in the environment would send a
seeder's `init` and `commit` to another repository) and the user's and the system's
configuration (identity, templates, hooks, address rewriting).
"""
import hashlib, os, subprocess

for name in [n for n in os.environ if n.startswith("GIT_")]:
    del os.environ[name]
os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0")


def git(where, *args):
    return subprocess.run(["git", "-C", where] + list(args), check=True, capture_output=True, text=True, errors="replace").stdout


def head_files(repo):
    """[(path, bytes)] of the files committed at the head: no links, no submodules, and
    nothing of the working tree or the index."""
    entries = []
    for line in subprocess.run(["git", "-C", repo, "ls-tree", "-r", "-z", "HEAD"], check=True, capture_output=True).stdout.split(b"\0"):
        if line:
            info, path = line.split(b"\t", 1)
            mode, kind, sha = info.split()
            if kind == b"blob" and mode != b"120000":
                entries.append((path.decode(errors="replace"), sha))
    data = subprocess.run(["git", "-C", repo, "cat-file", "--batch"], input=b"".join(sha + b"\n" for _, sha in entries),
                          check=True, capture_output=True).stdout
    out, at = [], 0
    for path, sha in entries:
        end = data.index(b"\n", at)
        size = int(data[at:end].split()[2])
        out.append((path, data[end + 1:end + 1 + size]))
        at = end + 1 + size + 1
    return out


def state(repo):
    """A digest of what someone reading the repository can see: its head and branch, every
    ref, changes that are not committed, and the content of untracked and ignored files."""
    total = hashlib.sha256()
    for args in (["rev-parse", "HEAD", "--symbolic-full-name", "HEAD"], ["for-each-ref"], ["diff", "--binary", "HEAD"], ["diff", "--binary", "--cached", "HEAD"]):
        total.update(git(repo, *args).encode() + b"\0")
    for path in sorted(filter(None, git(repo, "ls-files", "-o", "-z").split("\0"))):
        full = os.path.join(repo, path)
        data = os.readlink(full).encode() if os.path.islink(full) else open_bytes(full)
        total.update(path.encode(errors="replace") + b"\0" + hashlib.sha256(data).digest())
    return total.hexdigest()


def tree(path, seen=()):
    """A digest of everything below `path`, links followed: a repository by its state, any
    other file by its content."""
    real = os.path.realpath(path)
    if real in seen:
        return "loop"
    if os.path.exists(os.path.join(path, ".git")):
        return state(path)
    if not os.path.isdir(path):
        return hashlib.sha256(open_bytes(path)).hexdigest()
    return hashlib.sha256("".join("%s\0%s\0" % (n, tree(os.path.join(path, n), seen + (real,)))
                                  for n in sorted(os.listdir(path))).encode(errors="replace")).hexdigest()


def open_bytes(path):
    if not os.path.isfile(path):  # a repository inside the repository is listed as a folder
        return b""
    with open(path, "rb") as f:
        return f.read()


def copy(source, target, origin=None):
    """`target`, a new repository with the commits, branches and tags of `source` and its
    head checked out: no reflog, no template, no local configuration, and no file that is
    not committed. `origin` is the address it names; the one `source` names stays behind."""
    branch = git(source, "symbolic-ref", "--short", "HEAD").strip()
    subprocess.run(["git", "-c", "init.defaultBranch=" + branch, "init", "-q", "--template=", target], check=True, capture_output=True)
    quiet = ("-c", "core.logAllRefUpdates=false")
    git(target, *quiet, "fetch", "-q", "--no-write-fetch-head", "--update-head-ok", os.path.abspath(source),
        "+refs/heads/*:refs/heads/*", "+refs/tags/*:refs/tags/*")
    git(target, *quiet, "reset", "-q", "--hard")
    if origin:
        git(target, "remote", "add", "origin", origin)
