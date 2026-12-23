#!/usr/bin/env python3
"""Back up a stopped local root, verify the copy, and restore it into an empty folder.

A prototype for issue #419. It is not part of Exograph: no command, tool or file format
of the product changes, and nothing here writes into a root that exists. A backup is a
new folder with a copy of the root's files and a manifest of them (MANIFEST.md). The
steps are separate, and each says what it has and has not shown:

  checklist  what to do before a backup, and what this root would take and leave
  backup     copy the files and write the manifest: a backup is created, not verified
  verify     read the backup again and compare it with its manifest
  rehearse   restore into a folder that is thrown away, and ask a real Exograph
  restore    restore into a new or empty folder, for keeps
  status     the last recovery that was measured, if any

Only `rehearse`, and `restore` with `--binary`, measure a recovery, and only they leave
a receipt. The provenance check is that of eval/integrity (#405), and the root that the
drill in run.py restores is that of eval/restore (#382).

Python 3.11 and git, on a POSIX system.
"""

import argparse
from collections import Counter
import contextlib
import datetime
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location(
    "integrity_check", HERE.parents[1] / "eval/integrity/check.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

FORMAT = "exograph-backup-manifest/0"
RECEIPT = "exograph-recovery-receipt/0"
MAX_MANIFEST = 1 << 30

# Truth (docs/CONTRACT.md 1 and 7.2). Nothing else at the top of a root is copied.
CONFIG = "exograph.toml"
INCLUDED = (CONFIG, "vaults", "mirrors")
# Folders that Exograph reads through when they are links. A vault that is a link it does
# not take for a vault, and a link inside a vault it skips.
JUNCTIONS = ("vaults", "mirrors", "vaults/team", "vaults/person", "vaults/agent")
LEFT_OUT = {
    "credentials": "hosted credential state: hashes of tokens and their revocations. Never "
                   "copied. Issue credentials again on the new machine.",
    "index": "derived from the files. `exograph sync --no-fetch` builds it again.",
    ".lock": "the write lock of this root. A restored root makes its own.",
}
OTHER = "not part of a root as the contract lays it out. Copy it yourself if you need it."
KINDS = ("notes", "sources", "author_records", "write_logs", "other")
LABEL = dict(notes="note", sources="source", author_records="author record",
             write_logs="write log", other="other file", git="file of a vault's own git",
             mirror="file of a mirror", config="config")
VAULT_FILE = re.compile(rf"vaults/({check.VAULT.pattern})/(.+)")
URL = re.compile(r"([a-z][a-z0-9+.-]*)://([^/\s@\"']+)@", re.IGNORECASE)
HEADER = re.compile(r"\s*extraheader\s*=", re.IGNORECASE)
SECRET_KEY = re.compile(r"\s*[a-z0-9.-]*(password|passwd|smtppass|token|secret)[a-z0-9.-]*"
                        r"\s*=\s*\S", re.IGNORECASE)
# What `git fsck` says of a commit or a tag that is there and reads, and whose name or
# date is not written as git wants it today. Nothing else it says is taken lightly.
FORM = re.compile(
    r"(error|warning) in (commit|tag) [0-9a-f]{40,64}: (badDate|badDateOverflow|badEmail|"
    r"badName|badTimezone|missingEmail|missingNameBeforeEmail|missingSpaceBeforeDate|"
    r"missingSpaceBeforeEmail|zeroPaddedDate): ")
# The parts of a `status` answer that depend on the files alone. The rest may tell of the
# hour or of the build (contract 0, rule 3).
STEADY = ("agent", "chain", "principal", "role", "vaults", "write_vaults")
MODE = re.compile("0[0-7]{3}")


class Refused(Exception):
    """A condition for starting does not hold. Nothing was written."""


class Failed(Exception):
    """A check did not pass."""


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def octal(mode):
    return f"{mode & 0o777:04o}"


def join(top, path):
    return os.path.join(top, *path.split("/"))


def count(n, one, more=None):
    return f"{n} {one if n == 1 else more or one + 's'}"


def many(label):
    return label.replace("file", "files", 1) if "file" in label else label + "s"


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------

def tree(top, names=None):
    """Every entry below `top` by its path: ("dir", mode), ("file", mode, bytes),
    ("link", target) or ("other",) for a socket, a pipe or a device. Links are not
    followed. `names` limits what is taken at the top. A folder that cannot be listed is
    an error: leaving it out would hide a loss."""
    found, stack = {}, [(os.fspath(top), "")]
    while stack:
        folder, prefix = stack.pop()
        with os.scandir(folder) as entries:
            for entry in entries:
                if not prefix and names is not None and entry.name not in names:
                    continue
                path, mode = prefix + entry.name, entry.stat(follow_symlinks=False).st_mode
                if stat.S_ISLNK(mode):
                    found[path] = ("link", os.readlink(entry.path))
                elif stat.S_ISDIR(mode):
                    found[path] = ("dir", octal(mode))
                    stack.append((entry.path, path + "/"))
                elif stat.S_ISREG(mode):
                    found[path] = ("file", octal(mode), entry.stat(follow_symlinks=False).st_size)
                else:
                    found[path] = ("other",)
    return found


def digest(path):
    return check.describe(path)["sha256"]


def copy_file(source, target):
    """Copy the bytes and the times into a file that must not exist yet."""
    with open(os.open(source, os.O_RDONLY | os.O_NOFOLLOW), "rb") as read:
        with open(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600),
                  "wb") as write:
            shutil.copyfileobj(read, write, 1 << 20)
        times = os.fstat(read.fileno())
    os.utime(target, ns=(times.st_atime_ns, times.st_mtime_ns))


def write_tree(source, target, dirs, files, links, modes=True):
    """Create these entries below `target` from the files below `source`, with the modes
    given. Every name is created and none replaced, so a name that is already there stops
    the copy. `exograph.toml` comes last of all: until then the folder is not a root. A
    folder gets its mode once it is full, so one that may not be written to can be made.
    Without `modes`, a disk that refuses a mode is no failure: a backup has them in its
    manifest."""
    def chmod(path, mode):
        with contextlib.suppress(*([] if modes else [OSError])):
            os.chmod(join(target, path), int(mode, 8))

    def copy(path):
        copy_file(join(source, path), join(target, path))
        chmod(path, files[path])

    for path in sorted(dirs):
        os.mkdir(join(target, path), 0o700)
    for path in sorted(set(files) - {CONFIG}):
        copy(path)
    for path, to in links.items():
        os.symlink(to, join(target, path))
    for path in sorted(dirs, reverse=True):
        chmod(path, dirs[path])
    if CONFIG in files:
        try:
            copy(CONFIG)
        except FileExistsError:
            raise  # not ours: nothing that was there is replaced or removed
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(join(target, CONFIG))
            raise


def remove_tree(top):
    """Remove a folder this process made, whatever modes the restore gave its folders."""
    stack = [os.fspath(top)]
    while stack:
        folder = stack.pop()
        os.chmod(folder, 0o700)
        with os.scandir(folder) as entries:
            stack += [entry.path for entry in entries if entry.is_dir(follow_symlinks=False)]
    shutil.rmtree(top)


def differences(top, manifest, names=None, deep=True):
    """How the entries below `top` differ from the manifest, as (path, what): "missing",
    "changed", "extra" or "mode". Without `deep` no file is read, and only its size is
    compared. Sockets and the like are in no manifest and are passed over."""
    now, found = tree(top, names), []
    for path, was in manifest["dirs"].items():
        entry = now.pop(path, None)
        if not entry or entry[0] != "dir":
            found.append((path, "missing"))
        elif entry[1] != was:
            found.append((path, "mode"))
    for path, was in manifest["files"].items():
        entry = now.pop(path, None)
        if not entry or entry[0] != "file":
            found.append((path, "missing"))
        elif entry[2] != was["bytes"] or (deep and digest(join(top, path)) != was["sha256"]):
            found.append((path, "changed"))
        elif entry[1] != was["mode"]:
            found.append((path, "mode"))
    for path, was in manifest["links"].items():
        if now.pop(path, None) != ("link", was):
            found.append((path, "missing"))
    found += [(path, "extra") for path, entry in now.items() if entry[0] != "other"]
    return sorted(found)


def kind_of(path):
    """What a path of a root is: "config", "mirror", "git" for a vault's own history,
    one of KINDS for another file of a vault, or "other"."""
    if path == "exograph.toml":
        return "config"
    if path.startswith("mirrors/"):
        return "mirror"
    found = VAULT_FILE.fullmatch(path)
    return in_vault(found[2]) if found else "other"


def in_vault(path):
    parts = path.split("/")
    if parts[0] == ".git":
        return "git"
    if parts[:2] == [".exograph", "authors"] and len(parts) == 3 and path.endswith(".md"):
        return "author_records"
    if parts[:2] == [".exograph", "writes"] and len(parts) == 4 and path.endswith(".jsonl"):
        return "write_logs"
    if parts[0] == "sources":
        return "sources"
    if path.endswith(".md") and not any(part.startswith(".") for part in parts[:-1]):
        return "notes"
    return "other"


def parents(path):
    parts = path.split("/")
    return ["/".join(parts[:i]) for i in range(1, len(parts))]


def apart(one, other):
    one, other = Path(os.path.realpath(one)), Path(os.path.realpath(other))
    if one == other or one.is_relative_to(other) or other.is_relative_to(one):
        raise Refused(f"{one} and {other} must be apart: neither inside the other. Nothing "
                      "was written.")


def outside_roots(target):
    """Refuse a new folder that would lie inside a root: its files would become that
    root's, and a note among them one of its notes."""
    for parent in Path(os.path.realpath(target)).parents:
        if os.path.lexists(parent / CONFIG):
            raise Refused(f"{target} is inside the root {parent}. Nothing was written. "
                          "Choose a path outside every root.")


def vault_place(path):
    """True for the path of a vault's own folder: `vaults/org`, `vaults/person/<name>`."""
    parts = path.split("/")
    return path == "vaults/org" or (len(parts) == 3 and "/".join(parts[:2]) in JUNCTIONS)


# ---------------------------------------------------------------------------
# Git, run on a copy and never in the root that is backed up
# ---------------------------------------------------------------------------

def git(gitdir, *args, worktree=None, settings=()):
    """Run git on one repository, with no configuration of the user or the machine, no
    hook, and no write that it could leave out."""
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    # A git before 2.32 does not know GIT_CONFIG_GLOBAL, and finds no home either.
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
               LC_ALL="C", HOME=os.devnull, XDG_CONFIG_HOME=os.devnull)
    command = ["git", "--no-optional-locks", "-c", "core.fsmonitor=false",
               "-c", "core.hooksPath=/dev/null", "-c", "status.renames=false"]
    for setting in settings:
        command += ["-c", setting]
    command += ["--git-dir", gitdir]
    if worktree:
        command += ["--work-tree", worktree]
    try:
        return subprocess.run(command + list(args), env=env, capture_output=True, text=True,
                              errors="surrogateescape")
    except FileNotFoundError:
        raise Refused("git is needed, and was not found.") from None


def need_git():
    if git(os.devnull, "--version").returncode:
        raise Refused("git is needed, and does not run.")


def repositories(entries):
    """The git directories among these paths: a folder that holds HEAD and objects/."""
    return sorted(path for path in entries
                  if f"{path}/HEAD" in entries and f"{path}/objects" in entries)


def git_state(top, path, uncommitted=False, modes=True):
    """What git says of the repository at `path` below `top`: its head, its refs and
    whether its history is whole. With `uncommitted`, also what the working tree of a
    vault holds that no commit does. Only that last question reads the working tree; it is
    asked of a copy that this process has just made. Without `modes` the copy does not
    have the permissions of the root, and git is told not to look at them."""
    gitdir = join(top, path)
    head = git(gitdir, "rev-parse", "--verify", "--quiet", "HEAD^{commit}")
    branch = git(gitdir, "symbolic-ref", "--quiet", "HEAD")
    refs = git(gitdir, "for-each-ref", "--format=%(objectname) %(refname)")
    fsck = git(gitdir, "fsck", "--no-dangling", "--no-progress")
    # Every object is read. One that is there and whose form git dislikes, as some commits
    # of old public repositories, is no damage: only what is missing or unreadable is.
    lines = [line for line in (fsck.stderr + fsck.stdout).splitlines() if line.strip()]
    said = [line for line in lines
            if not FORM.match(line) and not line.startswith("warning in ")]
    state = dict(
        head=head.stdout.strip() or None, branch=branch.stdout.strip() or None,
        refs=dict(reversed(line.split(" ", 1)) for line in refs.stdout.splitlines()),
        whole=(fsck.returncode == 0 or fsck.returncode == 1 and bool(lines) and not said)
        and refs.returncode == 0)
    if not state["whole"]:
        said = said or refs.stderr.strip().splitlines()
        # Without the folder it was read in: a manifest names no path of a machine.
        state["error"] = (said[0] if said else f"git fsck exited {fsck.returncode}").replace(
            os.fspath(top), "")
    if uncommitted and path.endswith("/.git"):
        tree_path = join(top, path[:-5])
        status = git(gitdir, "status", "--porcelain=v1", "-z", "--untracked-files=all",
                     "--ignored=traditional", worktree=tree_path,
                     settings=() if modes else ("core.fileMode=false",))
        if status.returncode:
            # Not a damaged history: `verify` and `restore` do not ask this question, and
            # must find what the manifest has.
            said = status.stderr.strip() or "git status failed"
            state["uncommitted"] = None
            state["unknown"] = said.splitlines()[0].replace(os.fspath(top), "")
            return state
        counts = Counter()
        for item in filter(None, status.stdout.split("\0")):
            mark, name = item[:2], item[3:]
            if mark == "!!":
                counts["ignored"] += 1
            elif "D" in mark and not os.path.lexists(join(tree_path, name)):
                counts["deleted"] += 1
            else:
                kind = in_vault(name)
                counts[kind if kind in KINDS and not name.endswith("/") else "other"] += 1
        state["uncommitted"] = {key: counts[key] for key in (*KINDS, "ignored", "deleted")}
    return state


def git_states(top, paths, uncommitted=False, modes=True):
    return {path: git_state(top, path, uncommitted, modes) for path in paths}


def same_git(was, now):
    """The repositories whose head, refs or wholeness are not as the manifest has them."""
    def facts(state):
        return {key: state.get(key) for key in ("head", "branch", "refs", "whole")}
    return [dict(repository=path, was=facts(was[path]), now=facts(now[path]),
                 error=now[path].get("error"))
            for path in was if facts(was[path]) != facts(now[path])]


# ---------------------------------------------------------------------------
# What the files say of their own provenance (eval/integrity, #405)
# ---------------------------------------------------------------------------

def provenance(top):
    try:
        report = check.check(top)
    except RecursionError as error:
        raise ValueError(f"the provenance records could not be read: {error}") from None
    strip = [[{key: value for key, value in item.items() if key != "recover"}
              for item in report[level]] for level in ("missing", "unexplained")]
    return dict(verdict=check.verdict(report).split("  ")[0], vaults=report["vaults"],
                missing=strip[0], unexplained=strip[1])


def recover_text(item):
    return check.RECOVER[item["kind"]]


def findings(found):
    return [(level, item) for level in ("missing", "unexplained") for item in found[level]]


# ---------------------------------------------------------------------------
# Before a backup: what the root holds, read from its files
# ---------------------------------------------------------------------------

def secrets(text, user_names_ok, keys=False):
    """(line number, why) for what looks like a credential in a config. A name alone
    before the @ of an http URL may be a token, and only the owner can say. With `keys`,
    for a git config, also a setting whose name says it is a secret."""
    for number, line in enumerate(text.splitlines(), 1):
        if keys and SECRET_KEY.match(line):
            yield number, "a setting of git that is named as a password, a token or a secret"
        for scheme, user in URL.findall(line):
            if ":" in user:
                yield number, "a password or a token in a URL"
            elif scheme.lower() in ("http", "https") and not user_names_ok:
                yield number, ("a name before the @ of an http URL, where a token can sit. If "
                               "it is only a user name, say so with --user-names-ok")
        if HEADER.match(line):
            yield number, "an HTTP header that git sends (extraheader), which holds a token"


def survey(root, user_names_ok=False):
    """What a backup of `root` would take and leave, from reading its files. No program
    is run in the root and nothing is written."""
    root = Path(root)
    config = root / "exograph.toml"
    if not root.is_dir() or config.is_symlink() or not config.is_file():
        raise Refused(f"{root} is not a root: it has no exograph.toml.")
    try:
        settings = tomllib.loads(config.read_text())
    except (ValueError, UnicodeDecodeError) as error:
        raise Refused(f"{config} cannot be read as a config: {error}") from None
    if settings.get("schema") != 2:
        raise Refused(f"{root} is not a schema 2 root. Schema 1 is withdrawn, and this "
                      "prototype does not know where its vault is.")
    entries = tree(root, INCLUDED)
    excluded = {}
    for name in sorted(set(os.listdir(root)) - set(INCLUDED)):
        excluded[name] = dict(why=LEFT_OUT.get(name, OTHER))
        if name == "credentials" and (root / name).is_dir() and not (root / name).is_symlink():
            excluded[name]["entries"] = len(os.listdir(root / name))
    blockers, cautions = [], []
    repos = set(repositories(entries))
    for path, entry in sorted(entries.items()):
        name = path.rpartition("/")[2]
        # The git directory the path is in, and the path inside it.
        home = next((above for above in reversed(parents(path)) if above in repos), None)
        inside = path[len(home) + 1:] if home else ""
        if name == ".git" and entry[0] != "dir":
            blockers.append((path, "points to a git directory somewhere else, so the history "
                                   "would not be in the copy"))
        elif entry[0] == "link" and (path in JUNCTIONS or path.startswith("mirrors/")):
            blockers.append((path, "is a link to another folder. Exograph reads through it, "
                                   "and the copy would hold the link and not what is there"))
        elif entry[0] == "link" and home:
            blockers.append((path, "is a link inside a git directory. Git reads through it, "
                                   "and the copy would hold the link and not what is there"))
        elif entry[0] == "link" and vault_place(path):
            cautions.append((path, "is a link where a vault would be. Exograph takes no link "
                                   "for a vault and serves nothing from it. The backup holds "
                                   "the link and not what it points to"))
        elif entry[0] != "file":
            continue
        elif inside == "objects/info/alternates" and entry[2]:
            blockers.append((path, "borrows git objects from another folder, which the copy "
                                   "would not hold. Run `git repack -a -d` there and remove "
                                   "this file"))
        elif name == ".git-credentials":
            blockers.append((path, "holds git passwords"))
        elif inside == "shallow":
            cautions.append((home, "its history is cut short (a shallow clone): the copy "
                                   "holds what is here and no more"))
        elif home and name.endswith(".promisor"):
            cautions.append((home, "it left objects with its remote (a partial clone): offline, "
                                   "the copy cannot read what was never fetched"))
        elif path == CONFIG or (home and inside != "index"
                                and not inside.startswith(("objects/", "lfs/"))):
            # A config, or what git keeps beside its objects: a URL it fetched from can be
            # in a log too.
            text = (root / path).read_bytes().decode("utf-8", "replace")
            blockers += [(f"{path} line {number}", why)
                         for number, why in secrets(text, user_names_ok, keys=inside == "config")]
    links = sum(entry[0] == "link" for entry in entries.values())
    if links and not blockers:
        cautions.append(("vaults", f"{count(links, 'link')} in the vaults, each copied as a "
                                   "link. Exograph does not read through a link in a vault, and "
                                   "what one points to is not in the backup"))
    return dict(settings=settings, entries=entries, excluded=excluded, blockers=blockers,
                cautions=sorted(set(cautions)))


def refuse_blockers(found):
    if found["blockers"]:
        raise Refused("This root cannot be backed up as it is. Nothing was written.\n" + "\n".join(
            f"  {path}: {why}." for path, why in found["blockers"]))


def checklist(root, user_names_ok=False):
    found = survey(root, user_names_ok)
    files = [entry for entry in found["entries"].values() if entry[0] == "file"]
    held = provenance(root)
    vaults = sorted(check.vaults(root))
    repos = repositories(found["entries"])
    return dict(
        root=str(root), people=sorted(found["settings"].get("people", {})),
        agents=sorted(found["settings"].get("agents", {})), vaults=vaults,
        without_git=[name for name in vaults if f"vaults/{name}/.git" not in repos],
        mirrors=[path for path in repos if path.startswith("mirrors/")],
        files=len(files), bytes=sum(entry[2] for entry in files),
        blockers=found["blockers"], cautions=found["cautions"], excluded=found["excluded"],
        provenance=held, ok=not found["blockers"])


# ---------------------------------------------------------------------------
# The manifest
# ---------------------------------------------------------------------------

def manifest_id(data):
    return hashlib.sha256(data).hexdigest()


def load(backup):
    """The manifest of a backup and its id, the SHA-256 of the manifest's bytes. Every
    path is checked before anything is created from it: it stays below the top, each of
    its folders is a real folder of the manifest, and no path is listed twice."""
    path = Path(backup) / "manifest.json"
    if not path.is_file():
        raise Refused(f"{backup} is not a backup: it has no manifest.json. A copy that was "
                      "interrupted, or that changed while it was made, has none.")
    with open(path, "rb") as file:
        data = file.read(MAX_MANIFEST + 1)
    try:
        manifest = json.loads(data) if len(data) <= MAX_MANIFEST else None
        good = (manifest["format"] == FORMAT and isinstance(manifest["created"], str)
                and all(isinstance(manifest[key], dict)
                        for key in ("dirs", "files", "links", "git", "provenance", "excluded")))
        paths = [*manifest["dirs"], *manifest["files"], *manifest["links"]] if good else []
        good = good and len(set(paths)) == len(paths) and "exograph.toml" in manifest["files"]
        for name in paths if good else ():
            parts = name.split("/")
            good = good and (parts[0] in INCLUDED
                             and not any(part in ("", ".", "..") for part in parts)
                             and (len(parts) == 1 or "/".join(parts[:-1]) in manifest["dirs"]))
        good = good and all(isinstance(mode, str) and MODE.fullmatch(mode)
                            for mode in manifest["dirs"].values())
        # A link is kept only where Exograph does not read through it (`survey`).
        good = good and all(isinstance(to, str) and to and name.startswith("vaults/")
                            and name not in JUNCTIONS for name, to in manifest["links"].items())
        good = good and not any(name.startswith(f"{home}/") for name in manifest["links"]
                                for home in manifest["git"])
        good = good and all(name in manifest["dirs"] for name in manifest["git"])
        good = good and all(
            isinstance(file, dict) and type(file.get("bytes")) is int and file["bytes"] >= 0
            and isinstance(file.get("sha256"), str) and check.SHA256.fullmatch(file["sha256"])
            and isinstance(file.get("mode"), str) and MODE.fullmatch(file["mode"])
            for file in manifest["files"].values())
        held = manifest["provenance"]
        good = good and held["verdict"] in ("NO LOSS FOUND", "REVIEW", "INCOMPLETE")
        good = good and all(isinstance(item, dict) and item["kind"] in check.RECOVER
                            for level in ("missing", "unexplained") for item in held[level])
        good = good and all(isinstance(state["refs"], dict) and type(state["whole"]) is bool
                            and (state["head"] is None or isinstance(state["head"], str))
                            for state in manifest["git"].values())
        good = good and all(isinstance(manifest[key], list) for key in ("skipped", "cautions"))
        good = good and all(isinstance(item["repository"], str) and isinstance(item["why"], str)
                            for item in manifest["cautions"])
        good = good and all(isinstance(entry["why"], str)
                            and type(entry.get("entries", 0)) is int
                            for entry in manifest["excluded"].values())
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        good = False
    if not good:
        raise Refused(f"{path} is not a manifest this prototype wrote ({FORMAT}).")
    return manifest, manifest_id(data)


def carried(manifest):
    """What was already wrong with the root when it was backed up. A faithful copy
    carries it, and no restore mends it."""
    found = []
    held = manifest["provenance"]
    if held["verdict"] != "NO LOSS FOUND":
        found.append(f"provenance was {held['verdict']}: {len(held['missing'])} missing and "
                     f"{len(held['unexplained'])} unexplained")
    found += [f"the git history of {path} was damaged: {state.get('error')}"
              for path, state in manifest["git"].items() if not state["whole"]]
    return found


def totals(manifest):
    files = manifest["files"]
    kinds = Counter(kind_of(path) for path in files)
    return dict(files=len(files), bytes=sum(file["bytes"] for file in files.values()),
                **{key: kinds[key] for key in ("notes", "sources", "author_records",
                                               "write_logs", "git", "mirror")})


# ---------------------------------------------------------------------------
# backup
# ---------------------------------------------------------------------------

def backup(root, target, user_names_ok=False):
    """Copy the truth of `root` into the new folder `target` and write its manifest.
    The root is read twice: once to copy it, and once more at the end, to see that it
    still is what the manifest says. If it is not, no manifest is written."""
    root, target = Path(root).resolve(), Path(os.path.abspath(target))
    found = survey(root, user_names_ok)
    refuse_blockers(found)
    if os.path.lexists(target):
        raise Refused(f"{target} exists. A backup goes into a new folder. Nothing was written.")
    apart(root, target)
    outside_roots(target)
    need_git()
    entries = found["entries"]
    dirs = {path: entry[1] for path, entry in entries.items() if entry[0] == "dir"}
    files = {path: entry[1] for path, entry in entries.items() if entry[0] == "file"}
    links = {path: entry[1] for path, entry in entries.items() if entry[0] == "link"}
    os.mkdir(target, 0o700)
    copy = target / "root"
    os.mkdir(copy, 0o700)
    try:
        write_tree(root, copy, dirs, files, links, modes=False)
    except OSError as error:
        raise Failed(f"The copy stopped: {error}. {target} has no manifest and is not a "
                     "backup. Start again with a new folder.") from None

    def described(path, mode):
        said = check.describe(join(copy, path))
        return dict(bytes=said["bytes"], sha256=said["sha256"], mode=mode)

    # Git and the provenance check read the copy first, and the copy is described after
    # them. A file that either had added to the copy is in no manifest and shows below as
    # extra. One that either had changed makes the root differ from the manifest.
    kept = all(octal(os.lstat(join(copy, path)).st_mode) == mode
               for path, mode in files.items())
    states = git_states(copy, repositories(entries), uncommitted=True, modes=kept)
    held = provenance(copy)
    manifest = dict(
        format=FORMAT, created=now(), dirs=dirs,
        files={path: described(path, mode) for path, mode in files.items()},
        links=links, skipped=sorted(path for path, entry in entries.items() if entry[0] == "other"),
        excluded=found["excluded"],
        cautions=[dict(repository=path, why=why) for path, why in found["cautions"]],
        git=states, provenance=held)
    # The copy's own modes are not compared: the disk of a backup need not keep them.
    added = [(path, what) for path, what in differences(copy, manifest, deep=False)
             if what != "mode"]
    if added:
        raise Failed("Reading the copy changed it, which should not happen:\n" + "".join(
            f"  {what}: {path}\n" for path, what in added[:20])
            + f"{target} has no manifest and is not a backup.")
    moved = differences(root, manifest, INCLUDED)
    if moved:
        raise Failed(
            "The root changed while it was copied, so the copy is no single moment of it:\n"
            + "".join(f"  {what}: {path}\n" for path, what in moved[:20])
            + f"Stop every writer and start again with a new folder. {target} has no manifest "
            "and is not a backup.")
    data = (json.dumps(manifest, indent=1, sort_keys=True) + "\n").encode()
    part = target / "manifest.json.part"
    with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
        out.write(data)
        out.flush()
        os.fsync(out.fileno())
    os.rename(part, target / "manifest.json")
    return dict(backup=str(target), id=manifest_id(data), manifest=manifest, ok=True)


# ---------------------------------------------------------------------------
# verify
# ---------------------------------------------------------------------------

def compare_copy(top, manifest, modes):
    """How the files below `top` fall short of the manifest: in their bytes, in what
    git says of each history, and in what they say of their provenance."""
    listed = [dict(path=path, what=what, kind=kind_of(path))
              for path, what in differences(top, manifest)]
    files = [item for item in listed if modes or item["what"] != "mode"]
    # Git is asked only where every file is in place: it reads nothing new otherwise.
    history = [] if files else same_git(manifest["git"], git_states(top, manifest["git"]))
    was = manifest["provenance"]
    held = provenance(top)
    new = [(level, item) for level, item in findings(held) if item not in was[level]]
    gone = [(level, item) for level, item in findings(was) if item not in held[level]]
    return dict(files=files, modes=len(listed) - len(files), git=history,
                provenance=dict(was=was["verdict"], now=held["verdict"],
                                new=[dict(item, level=level, recover=recover_text(item))
                                     for level, item in new], gone=len(gone)),
                ok=not (files or history or new or gone))


def verify(backup, expect=None):
    """Read every file of a backup and compare it with the manifest. This shows that the
    backup is what was made. It does not show that a root can be rebuilt from it. `expect`
    is the backup id as it was written down, or its first 12 digits or more."""
    return verified(backup, expect)[1]


def verified(backup, expect=None):
    manifest, ident = load(backup)
    need_git()
    top = Path(backup) / "root"
    if not top.is_dir():
        raise Refused(f"{backup} has a manifest and no root/ folder.")
    report = dict(compare_copy(top, manifest, modes=False), id=ident,
                  created=manifest["created"], totals=totals(manifest),
                  carried=carried(manifest), cautions=manifest["cautions"])
    # An id that was given and is empty is not the id either.
    if expect is not None and not (len(expect) >= 12 and ident.startswith(expect.lower())):
        report.update(ok=False, other_manifest=expect)
    return manifest, report


# ---------------------------------------------------------------------------
# Asking a real Exograph: the only step that measures a recovery
# ---------------------------------------------------------------------------

def ask(binary, root, identity, tool, args):
    """The answer of one tool call, or {"error": code}."""
    done = subprocess.run([binary, "call", "--root", root, "--as", identity, tool,
                           json.dumps(args)], capture_output=True, text=True)
    try:
        body = json.loads(done.stdout)
        if not isinstance(body, dict):
            raise TypeError
        failed = "error" in body
        answer = {"error": body["error"]["code"]} if failed else body
    except (ValueError, KeyError, TypeError):
        raise Failed(f"{tool} as {identity} gave no answer (exit {done.returncode}): "
                     f"{done.stderr.strip()[:200]}") from None
    if failed != bool(done.returncode):
        raise Failed(f"{tool} as {identity} exited {done.returncode} with "
                     f"{'an error' if failed else 'an answer'}.")
    return answer


def utf8(text):
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def newest_notes(top, manifest):
    """The derived notes as (vault, path), those written last first, as the write logs
    say. The order depends on the files alone, so every machine asks about the same ones."""
    notes, written = [], {}
    for path in manifest["files"]:
        kind, found = kind_of(path), VAULT_FILE.fullmatch(path)
        if kind == "notes" and utf8(path):
            # A file whose name is not UTF-8 is no note to Exograph, and cannot be named
            # in a question.
            notes.append((found[1], found[2]))
        elif kind == "write_logs":
            with open(join(top, path), "rb") as log:
                for line in log:
                    try:
                        entry = json.loads(line)
                        key, time = (found[1], entry["note"]), entry["time"]
                        if "write" not in entry and isinstance(time, str):
                            written[key] = max(written.get(key, ""), time)
                    except (ValueError, KeyError, TypeError, RecursionError):
                        continue
    notes.sort()
    notes.sort(key=lambda note: written.get(note, ""), reverse=True)
    return notes


def measure(binary, root, manifest, max_notes):
    """Rebuild the index of a restored root offline and ask it, as each person of its
    config, about its newest notes. Returns what was measured, the answers by call, and
    what went wrong."""
    binary, root = os.fspath(binary), os.fspath(root)
    problems = []
    try:
        version = subprocess.run([binary, "--version"], capture_output=True, text=True)
        done = subprocess.run([binary, "sync", "--root", root, "--no-fetch"],
                              capture_output=True, text=True)
        report = json.loads(done.stdout)
        repos, unreadable = report["repos"], report["vault"]["skipped"]["unreadable"]
        skipped = sum(n for n in report["vault"]["skipped"].values() if type(n) is int)
        if not (isinstance(repos, list) and type(unreadable) is int and all(
                isinstance(repo, dict) and isinstance(repo.get("refs", []), list)
                and all(isinstance(ref, dict) for ref in repo.get("refs", []))
                for repo in repos)):
            raise TypeError("it is not the report of a sync")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise Failed(f"`{binary} sync --no-fetch` gave no report: {error}") from None
    if done.returncode or report.get("ok") is not True:
        problems.append("the offline sync did not succeed")
    if version.returncode or not version.stdout.strip():
        raise Failed(f"`{binary} --version` did not say which Exograph it is")
    with open(join(root, CONFIG), "rb") as config:
        settings = tomllib.load(config)
    people = sorted(settings.get("people", {}))
    tracked = settings.get("repo", [])
    if len(repos) != len(tracked):
        problems.append(f"the sync told of {count(len(repos), 'repository', 'repositories')} "
                        f"where the config has {len(tracked)}")
    # An id is the config's own where it gives one, and else derived from the URL.
    for name in sorted({repo["id"] for repo in tracked if "id" in repo}
                       - {repo.get("repo") for repo in repos}):
        problems.append(f"{name}: the sync said nothing of this repository of the config")
    heads = 0
    for repo in repos:
        name = repo.get("repo")
        if repo.get("missing_refs") or repo.get("error"):
            problems.append(f"{name}: a tracked ref is not in the mirror")
        if repo.get("cloned") or repo.get("fetched"):
            problems.append(f"{name}: the sync reached for the network")
        mirror = manifest["git"].get(f"mirrors/{name}.git", {}).get("refs", {})
        if not repo.get("refs"):
            problems.append(f"{name}: the sync indexed no ref of it")
        for ref in repo.get("refs", []):
            # A ref that the manifest does not have by this name is not at its commit. The
            # restored mirror was found to be the manifest's, and says which commit an
            # annotated tag stands for.
            at = ref.get("ref") in mirror and git(
                join(root, f"mirrors/{name}.git"), "rev-parse", "--verify", "--quiet",
                f"{ref['ref']}^{{commit}}").stdout.strip()
            if at and ref.get("new_head") == at:
                heads += 1
            else:
                problems.append(f"{name}: {ref.get('ref')} is not indexed at the commit the "
                                "mirror had when it was backed up")

    if not people:
        problems.append("the config names no person, so nothing could be asked")
    notes = newest_notes(root, manifest)
    answers, tally, unserved = {}, Counter(), set()

    def record(identity, tool, args):
        answer = ask(binary, root, identity, tool, args)
        said = answer
        if tool == "status" and "error" not in answer:
            # Compared from one recovery to the next: only what the files decide.
            server = answer.get("server")
            said = dict(vault=answer.get("vault"), server={
                name: server.get(name) for name in STEADY} if isinstance(server, dict) else None)
        key = f"{identity} {tool} {json.dumps(args, sort_keys=True)}"
        answers[key] = hashlib.sha256(json.dumps(said, sort_keys=True).encode()).hexdigest()
        return answer

    for name in people:
        identity = f"person:{name}"
        try:
            readable = set(record(identity, "status", {})["server"]["vaults"])
        except (KeyError, TypeError):
            problems.append(f"status did not say which vaults {identity} reads")
            continue
        # What a person reaches whatever else the config says (contract 7.3).
        for vault in sorted({"org", f"person/{name}"} - readable):
            problems.append(f"status says that {identity} does not read {vault}")
        for vault, note in notes[:max_notes]:
            read = record(identity, "read", dict(vault=vault, note=note, verbosity="detailed"))
            links = record(identity, "links", dict(vault=vault, note=note, kind=["evidence"],
                                                   direction="out"))
            if vault not in readable:
                # Not this person's to read: it must answer as a note that does not exist.
                tally["not_served"] += 1
                if read.get("error") != "not_found" or links.get("error") != "not_found":
                    problems.append(f"{identity} was not answered not_found for {vault}/{note},"
                                    " of a vault that status says this person does not read")
            elif read.get("error") == "not_found":
                unserved.add(f"{vault}/{note}")
            elif "error" in read or "error" in links:
                problems.append(f"{identity} got the error {read.get('error', links.get('error'))}"
                                f" for {vault}/{note}")
            else:
                tally["reads"] += 1
                lines = read.get("lines", [])
                tally["lines"] += len(lines)
                tally["write_ids"] += sum("write_id" in line for line in lines)
                tally["recorded_authors"] += sum(
                    line.get("author", {}).get("origin") == "record" for line in lines)
                tally["evidence_links"] += len(links.get("edges", []))
                if read.get("truncated") is False:
                    tally["compared"] += 1
                    with open(join(root, f"vaults/{vault}/{note}"), "rb") as file:
                        # Bytes that are not UTF-8 are served as the mark for them.
                        if read.get("text") != file.read().decode("utf-8", "replace"):
                            problems.append(f"{identity} read other text in {vault}/{note} "
                                            "than the file holds")
    # A note that its reader is not served is one that the index does not hold. Exograph
    # says how many files it left out; more than that is a loss.
    if len(unserved) > skipped:
        problems.append(
            f"{count(len(unserved), 'note')} not served to a person who reads the vault, "
            f"where the sync left out {skipped}: {', '.join(sorted(unserved)[:5])}")
    if notes and people and not tally["compared"]:
        problems.append("no note was read whole, so no text was compared with its file")
    if differences(root, manifest, INCLUDED):
        problems.append("asking Exograph changed files of the restored root")
    unknown = sorted(set(os.listdir(root)) - {*INCLUDED, "index", ".lock"})
    if unknown:
        problems.append(f"Exograph made {', '.join(unknown)} at the top of the restored root")
    measured = dict(
        exograph=version.stdout.strip(), repos=len(repos), heads=heads, unreadable=unreadable,
        identities=len(people), notes=min(len(notes), max_notes), notes_in_all=len(notes),
        calls=len(answers), **{key: tally[key] for key in MEASURED[7:]})
    return measured, answers, problems


# ---------------------------------------------------------------------------
# Receipts: a recovery counts only when it was measured
# ---------------------------------------------------------------------------

MEASURED = ("repos", "heads", "unreadable", "identities", "notes", "notes_in_all", "calls",
            "reads", "compared", "not_served", "lines", "write_ids", "recorded_authors",
            "evidence_links")


def receipts_file(backup, receipts=None):
    return Path(receipts) if receipts else Path(backup) / "recoveries.jsonl"


def read_receipts(backup, receipts, ident, files):
    """The receipts of the manifest `ident`, oldest first, and the number of other lines.
    They are read from the backup's own file and from `receipts` when one is named: a
    backup that can no longer be written to still holds its rehearsal. A receipt of
    another manifest says nothing about this backup."""
    good, other, seen = [], 0, set()
    paths = {os.path.realpath(receipts_file(backup)): None}
    paths[os.path.realpath(receipts_file(backup, receipts))] = None
    for path in paths:
        if not os.path.isfile(path):
            continue
        with open(path, "rb") as file:
            lines = file.readlines()
        # A line that the other file has too is one recovery, copied.
        lines = [line.rstrip(b"\r\n") for line in lines]
        copied, seen = seen, seen | set(lines)
        for line in lines:
            try:
                receipt = json.loads(line)
                datetime.datetime.strptime(receipt["measured"], "%Y-%m-%dT%H:%M:%SZ")
                ok = (receipt["format"] == RECEIPT and receipt["manifest"] == ident
                      and receipt["kind"] in ("rehearsal", "restore")
                      and receipt["files"] == files and isinstance(receipt["answers"], dict)
                      and all(isinstance(value, str) for value in receipt["answers"].values())
                      and isinstance(receipt["measured_facts"]["exograph"], str)
                      and all(type(receipt["measured_facts"][key]) is int for key in MEASURED))
            except (ValueError, KeyError, TypeError, RecursionError):
                ok = False
            if ok and line not in copied:
                good.append(receipt)
            elif not ok and line.strip():
                other += 1
    return sorted(good, key=lambda receipt: receipt["measured"]), other


# ---------------------------------------------------------------------------
# restore and rehearse
# ---------------------------------------------------------------------------

def fresh(target, backup):
    """Refuse a destination that holds anything, or that is inside a root or the backup."""
    if os.path.islink(target):
        raise Refused(f"{target} is a link. Nothing was written. Give the folder itself.")
    if os.path.lexists(target):
        if not os.path.isdir(target):
            raise Refused(f"{target} exists and is not a folder. Nothing was written.")
        names = sorted(os.listdir(target))
        if names:
            raise Refused(
                f"{target} is not empty: it holds {count(len(names), 'entry', 'entries')} "
                f"({', '.join(names[:5])}{', ...' if len(names) > 5 else ''}). A restore never "
                "merges with what is there and never replaces it. Nothing was written. "
                "Choose a new path.")
    apart(target, backup)
    outside_roots(target)


def ready(binary, backup, target, receipts, max_notes):
    """Refuse a measured recovery that could not end with a receipt, before a file is
    written: a restore takes long, and its folder can be used once. Returns the program."""
    if max_notes < 1:
        raise Refused("--notes must be at least 1: a recovery that reads no note is not "
                      "measured. Nothing was written.")
    binary = os.fspath(binary)
    if not binary:
        raise Refused("--binary names no program: it is empty. Nothing was written.")
    program = os.path.abspath(binary) if os.sep in binary else shutil.which(binary)
    try:
        version = subprocess.run([program or binary, "--version"], capture_output=True)
        answered = version.returncode == 0 and bool(version.stdout.strip())
    except OSError:
        answered = False
    if not answered:
        raise Refused(f"`{binary} --version` did not answer, so no recovery could be "
                      "measured with it. Nothing was written.")
    path = Path(os.path.realpath(receipts_file(backup, receipts)))
    if receipts:
        outside_roots(path)
        apart(path, target)
        if path.is_relative_to(os.path.realpath(backup)) or os.path.isdir(path):
            raise Refused(f"{receipts} is in the backup or is a folder. Name a file outside "
                          "the backup for --receipts. Nothing was written.")
        if os.path.lexists(path) and os.path.getsize(path):
            with open(path, "rb") as file:
                first = file.readline(MAX_MANIFEST)
            try:
                known = json.loads(first)["format"] == RECEIPT
            except (ValueError, KeyError, TypeError, RecursionError):
                known = False
            if not known:
                raise Refused(f"{receipts} holds something else than receipts, and is not "
                              "added to. Nothing was written.")
    if not (os.access(path, os.R_OK | os.W_OK) if os.path.lexists(path)
            else os.access(path.parent, os.W_OK | os.X_OK)):
        raise Refused(f"A receipt could not be written to {path}, so a recovery would be "
                      "measured and not recorded. Name a file for it with --receipts. "
                      "Nothing was written.")
    return program


def restore(backup, target, binary=None, expect=None, max_notes=25, receipts=None,
            kind="restore"):
    """Rebuild a root in the new or empty folder `target` from a verified backup, and
    compare it with the manifest. With `binary`, measure the recovery too and leave a
    receipt. Returns a report; `ok` says whether the folder is the root that was backed up."""
    backup, target = Path(backup), Path(os.path.abspath(target))
    load(backup)
    if binary is not None:
        binary = ready(binary, backup, target, receipts, max_notes)
    fresh(target, backup)
    manifest, archive = verified(backup, expect)
    ident = archive["id"]
    if not archive["ok"]:
        return dict(ok=False, written=False, archive=archive, destination=str(target))
    fresh(target, backup)  # again: reading the backup can take long
    if not os.path.lexists(target):
        os.mkdir(target, 0o700)
    try:
        write_tree(backup / "root", target, manifest["dirs"],
                   {path: file["mode"] for path, file in manifest["files"].items()},
                   manifest["links"])
    except OSError as error:
        raise Failed(f"The restore stopped: {error}. {target} is incomplete and is not a "
                     "root. Keep the backup as it is and restore into another empty "
                     "folder.") from None
    try:
        restored = compare_copy(target, manifest, modes=True)
    except BaseException as error:
        # Also when it is interrupted: a folder that was not compared is no root.
        with contextlib.suppress(OSError):
            os.unlink(target / CONFIG)
        if not isinstance(error, OSError):
            raise
        raise Failed(f"The restored files could not be read back: {error}. {target} is "
                     "not a root: its exograph.toml was taken away again.") from None
    report = dict(ok=restored["ok"], written=True, archive=archive, restored=restored,
                  destination=str(target), id=ident, measured=None, totals=totals(manifest),
                  carried=carried(manifest), git=manifest["git"],
                  cautions=manifest["cautions"])
    if not restored["ok"]:
        # Without its config the folder is not taken for a root.
        with contextlib.suppress(FileNotFoundError):
            os.unlink(target / "exograph.toml")
        return report
    if binary is not None:
        try:
            measured, answers, problems = measure(binary, target, manifest, max_notes)
        except Failed as error:
            measured, answers, problems = {}, {}, [str(error).rstrip(".")]
        except (TypeError, AttributeError, KeyError, ValueError) as error:
            measured, answers, problems = {}, {}, [
                "Exograph answered in another shape than this prototype knows "
                f"({type(error).__name__}: {error})"]
        path = receipts_file(backup, receipts)
        earlier, _ = read_receipts(backup, receipts, ident, len(manifest["files"]))
        first = earlier[0] if earlier else None
        differ = sorted(key for key in answers.keys() & first["answers"].keys()
                        if answers[key] != first["answers"][key]) if first else []
        if differ:
            problems.append(
                f"{count(len(differ), 'answer')} differ from the first measured recovery of "
                f"this backup ({first['measured']}, {first['measured_facts']['exograph']}): "
                + "; ".join(differ[:5]))
        receipt = not problems and dict(
            format=RECEIPT, manifest=ident, measured=now(), kind=kind,
            files=len(manifest["files"]), measured_facts=measured,
            compared_with=first and first["measured"],
            answers_compared=len(answers.keys() & first["answers"].keys()) if first else 0,
            answers=answers)
        try:
            if receipt:
                with open(os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o600),
                          "rb+") as out:
                    # On a line of its own, also after a file whose last line was cut.
                    size, cut = out.seek(0, os.SEEK_END), False
                    if size:
                        out.seek(size - 1)
                        cut = out.read(1) != b"\n"
                    out.write((("\n" if cut else "") + json.dumps(receipt, sort_keys=True)
                               + "\n").encode())
                report["receipt"] = {key: value for key, value in receipt.items()
                                     if key != "answers"}
        except OSError as error:
            problems.append(f"the recovery was measured and its receipt could not be written "
                            f"({error}). Name a file for it with --receipts")
        report.update(measured=measured, problems=problems, ok=not problems)
    return report


def rehearse(backup, binary, expect=None, max_notes=25, receipts=None):
    """Restore into a folder that exists only for this, measure, and remove it."""
    work = tempfile.mkdtemp(prefix="exograph-rehearsal-")
    try:
        return restore(backup, Path(work) / "root", binary, expect, max_notes, receipts,
                       kind="rehearsal")
    finally:
        remove_tree(work)


# ---------------------------------------------------------------------------
# status
# ---------------------------------------------------------------------------

def since(root, manifest):
    """How the files of a root differ now from a backup of it, by kind. A write log
    that only gained lines has grown; any other log that differs has changed."""
    found = {what: Counter() for what in ("new", "grown", "changed", "missing")}
    lost = []
    for path, what in differences(root, manifest, INCLUDED):
        kind = kind_of(path)
        if what == "mode" or (what != "extra" and path not in manifest["files"]):
            continue
        if what == "extra":
            if os.path.isfile(join(root, path)):
                found["new"][kind] += 1
            continue
        was = manifest["files"][path]
        if what == "changed" and kind == "write_logs" and (
                check.describe(join(root, path), was["bytes"])["sha256"] == was["sha256"]):
            what = "grown"
        found[what][kind] += 1
        if what == "missing" and kind in ("author_records", "write_logs"):
            lost.append(path)
    return dict({what: dict(kinds) for what, kinds in found.items()}, lost_records=lost)


def status(backup, root=None, receipts=None):
    """The last measured recovery of this backup, or that there is none. Creating a
    backup, verifying it and restoring it without asking Exograph are not recoveries
    and are never shown as one."""
    manifest, ident = load(backup)
    good, other = read_receipts(backup, receipts, ident, len(manifest["files"]))
    top = Path(backup) / "root"
    damage = differences(top, manifest, deep=False) if top.is_dir() else [("root", "missing")]
    damage = [dict(path=path, what=what, kind=kind_of(path)) for path, what in damage
              if what != "mode"]
    last = good[-1] if good else None
    report = dict(
        id=ident, created=manifest["created"], totals=totals(manifest),
        carried=carried(manifest), damage=damage, other_receipts=other,
        last_verified_recovery=last and {key: value for key, value in last.items()
                                         if key != "answers"},
        recoveries=len(good), ok=bool(last) and not damage)
    if root:
        if not (Path(root) / "exograph.toml").is_file():
            raise Refused(f"{root} is not a root: it has no exograph.toml.")
        report["since"] = since(Path(root), manifest)
    return report


# ---------------------------------------------------------------------------
# Words
# ---------------------------------------------------------------------------

def size(n):
    for unit in ("bytes", "KiB", "MiB", "GiB"):
        if n < 1024 or unit == "GiB":
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024


def show_totals(found):
    return (f"{count(found['files'], 'file')}, {size(found['bytes'])}: "
            f"{count(found['notes'], 'note')}, {count(found['sources'], 'source')}, "
            f"{count(found['author_records'], 'author record')}, "
            f"{count(found['write_logs'], 'write log')}, {found['git']} of the vaults' own git, "
            f"{found['mirror']} of mirrors")


def show_findings(items, indent="  "):
    for item in items:
        facts = ", ".join(f"{key} {value}" for key, value in item.items()
                          if key not in ("kind", "recover", "level") and value is not None)
        print(f"{indent}{item['level'].upper()} {item['kind'].replace('_', ' ')}: {facts}")
        if "recover" in item:
            print(f"{indent}  {item['recover']}")


def show_left_out(excluded, skipped=()):
    print("Left out, always:")
    for name, entry in excluded.items():
        held = f" ({count(entry['entries'], 'entry', 'entries')})" if "entries" in entry else ""
        print(f"  {name}{held}: {entry['why']}")
    for path in skipped:
        print(f"  {path}: a socket, a pipe or a device, which is not a file to copy.")
    if not excluded and not skipped:
        print("  nothing: the root holds only its config, its vaults and its mirrors.")


def show_git(states, cautions=()):
    """Explain what git holds and what only the working tree does."""
    print("Git, as the copy has it:")
    for path, state in states.items():
        if not state["whole"]:
            print(f"  {path}: DAMAGED in the root itself. {state.get('error')}")
        elif path.startswith("mirrors/"):
            print(f"  {path}: a whole mirror with {count(len(state['refs']), 'ref')}. Code "
                  "at a pinned commit is read from here, offline.")
        else:
            name = path.removesuffix("/.git")
            at = f"at commit {state['head'][:12]}" if state["head"] else "with no commit yet"
            print(f"  {name}: {at}.")
            loose = state.get("uncommitted")
            if "unknown" in state:
                print("    What is in no commit could not be asked of git "
                      f"({state['unknown']}). Every file is in the copy all the same.")
            if loose:
                held = [count(loose[key], LABEL[key]) for key in KINDS if loose[key]]
                if held:
                    print(f"    In no commit: {', '.join(held)}. A clone or a push would "
                          "not carry them. This copy does, as files.")
                else:
                    print("    Every file is in a commit.")
                if loose["ignored"] or loose["deleted"]:
                    print(f"    Also {loose['ignored']} ignored by git and copied all the same, "
                          f"and {loose['deleted']} deleted since their commit, which only the "
                          "history still holds.")
    show_cautions(cautions, "  ")


def show_cautions(cautions, indent=""):
    for item in cautions:
        print(f"{indent}CAUTION {item['repository']}: {item['why']}.")


def show_carried(found):
    for line in found:
        print(f"AS IT WAS  When it was backed up, {line}. A restore brings back what was "
              "there, and no more.")


def show_checklist(report):
    print(f"Offline backup checklist for {report['root']}")
    print("Nothing here writes to the root, and no program is run in it.\n")
    print("For you to do:")
    print("  [ ] Stop every server, sync, editor and other writer, and keep them stopped until")
    print("      the backup is made. One write can touch several vaults. `backup` reads the")
    print("      root again after copying it, and makes no backup if a file changed.")
    print("  [ ] Choose a new folder outside the root, on a disk you can unplug. It will hold")
    print("      every note in the clear: protect it like the most private vault.")
    print("  [ ] Keep the same Exograph for the new machine. Answers are compared with those")
    print("      of the rehearsal, and another version may answer otherwise.")
    print("  [ ] Hosted credentials and git passwords are not in a backup. Have another way")
    print("      to issue or enter them again.")
    print("\nRead from the files:")
    print(f"  [x] A schema 2 config with {count(len(report['people']), 'person', 'people')} and "
          f"{count(len(report['agents']), 'agent')}.")
    print(f"  [x] {count(len(report['vaults']), 'vault')} ({', '.join(report['vaults']) or '-'}) "
          f"and {count(len(report['mirrors']), 'mirror')}: {count(report['files'], 'file')}, "
          f"{size(report['bytes'])} to copy.")
    for name in report["without_git"]:
        print(f"  [!] {name} has no git of its own: there is no history of it to copy.")
    if report["blockers"]:
        for path, why in report["blockers"]:
            print(f"  [!] {path}: {why}.")
        print("      `backup` refuses this root until these are gone.")
    else:
        print("  [x] No git directory borrows objects from outside the root.")
        print("  [x] No password or token in a URL of exograph.toml or of a git config. Notes")
        print("      are copied as they are: a secret typed into a note is in the backup.")
    for path, why in report["cautions"]:
        print(f"  [!] {path}: {why}.")
    held = report["provenance"]
    mark = "x" if held["verdict"] == "NO LOSS FOUND" else "!"
    print(f"  [{mark}] Provenance: {held['verdict']}. {len(held['missing'])} missing, "
          f"{len(held['unexplained'])} unexplained (the check of eval/integrity).")
    if mark == "!":
        print("      A backup of this root carries the loss with it. See what it is first:")
        print(f"      python3 eval/integrity/check.py {report['root']}")
    print()
    show_left_out(report["excluded"])
    print("\nNot known yet: which files are in no commit. Git is run on the copy, so `backup`")
    print("says it. Next: recover.py backup ROOT NEW_FOLDER")


def show_backup(report):
    manifest = report["manifest"]
    print(f"CREATED, NOT VERIFIED  {report['backup']}")
    print(f"Backup id {report['id']}")
    print("Write the id down somewhere else. It is the SHA-256 of the manifest, and "
          "`verify --id` shows that the manifest is this one.\n")
    print(f"Copied {show_totals(totals(manifest))}.")
    print("The root was read again after the copy and had not changed.\n")
    show_git(manifest["git"], manifest["cautions"])
    print()
    show_left_out(manifest["excluded"], manifest["skipped"])
    held = manifest["provenance"]
    print(f"\nProvenance in the root: {held['verdict']}.")
    show_findings([dict(item, level=level, recover=recover_text(item))
                   for level, item in findings(held)])
    show_carried(carried(manifest))
    print("\nThis shows that a copy was made. It does not show that the copy can be read "
          "back, or that a root can be rebuilt from it.")
    print("Next: recover.py verify BACKUP, then recover.py rehearse BACKUP --binary EXOGRAPH")


def show_compare(found, where):
    for item in found["files"][:40]:
        print(f"  {item['what'].upper()} {LABEL[item['kind']]}: {item['path']}")
    if len(found["files"]) > 40:
        print(f"  and {len(found['files']) - 40} more.")
    for item in found["git"]:
        print(f"  GIT {item['repository']}: head, refs or wholeness differ from the manifest"
              + (f" ({item['error']})" if item["error"] else "") + ".")
    held = found["provenance"]
    if held["new"] or held["gone"]:
        print(f"  Provenance was {held['was']} and in {where} is {held['now']}. The files "
              "left there now show:")
        show_findings(held["new"], "    ")


def show_verify(report):
    print(f"Backup {report['id'][:12]}, created {report['created']}: "
          f"{show_totals(report['totals'])}.")
    if "other_manifest" in report:
        given = report["other_manifest"] or "the id that was given, which is empty"
        print(f"NOT VERIFIED  This manifest is not {given}: it is another "
              "one, or it was changed. An id is compared by its first 12 digits or more.")
    elif report["ok"]:
        print("ARCHIVE VERIFIED  Every file was read and is as the manifest says. No name is "
              "there that the manifest lacks. Git finds each history whole, and the "
              "provenance check finds what it found when the backup was made.")
        if report["modes"]:
            print(f"{count(report['modes'], 'entry', 'entries')} have other permissions here "
                  "than in the root. A restore sets those of the manifest.")
        show_cautions(report["cautions"])
        show_carried(report["carried"])
        print("This is not a recovery: no root was rebuilt from the backup. "
              "Next: recover.py rehearse BACKUP --binary EXOGRAPH")
    else:
        print("NOT VERIFIED  The backup is not what its manifest says.")
        show_compare(report, "the backup")
        print("Do not restore from it. Take another copy of the backup, or make a new one "
              "while the root still exists.")


def show_measured(facts):
    print(f"  {facts['exograph']} rebuilt the index offline: {count(facts['repos'], 'mirror')}, "
          f"{facts['heads']} indexed at the commit the manifest has, "
          f"{facts['unreadable']} unreadable notes.")
    print(f"  {count(facts['calls'], 'call')} as {count(facts['identities'], 'person', 'people')} "
          f"about the {facts['notes']} newest of {count(facts['notes_in_all'], 'note')}: "
          f"{facts['reads']} served, {facts['compared']} of them whole and with the text of "
          f"the file, {facts['not_served']} refused to a person who does not read the vault.")
    print(f"  {count(facts['lines'], 'line')} served: {facts['write_ids']} with a write id, "
          f"{facts['recorded_authors']} with an author from a record, and "
          f"{count(facts['evidence_links'], 'evidence link')}.")


def show_restore(report):
    if not report["written"]:
        show_verify(report["archive"])
        print(f"Nothing was written to {report['destination']}.")
        return
    print(f"Backup {report['id'][:12]} into {report['destination']}")
    if not report["restored"]["ok"]:
        print("RESTORE FAILED  The folder is not what the manifest says. Its exograph.toml "
              "was taken away again, so it is not a root.")
        show_compare(report["restored"], "the folder")
        print("Keep the backup as it is and restore into another empty folder.")
        return
    print(f"Restored {show_totals(report['totals'])}.")
    print("Every file was read back: bytes, permissions and names are those of the manifest, "
          "and nothing else is there. No index, no credentials, no lock.")
    show_git(report["git"], report["cautions"])
    show_carried(report["carried"])
    if report["measured"] is None:
        print("RESTORED, NOT MEASURED  The files are back. No Exograph was asked, so this is "
              "not recorded as a verified recovery. Give --binary to measure one.")
        print(f"Next: exograph sync --root {report['destination']} --no-fetch")
    elif report["problems"]:
        print("RECOVERY NOT VERIFIED  The files came back as the manifest has them. What "
              "followed did not come out as it should:")
        for line in report["problems"]:
            print(f"  {line}.")
        print("No receipt was written.")
    else:
        receipt = report["receipt"]
        print(f"RECOVERY VERIFIED  Measured {receipt['measured']} ({receipt['kind']}).")
        show_measured(report["measured"])
        if receipt["compared_with"]:
            print(f"  {count(receipt['answers_compared'], 'answer')} equal those of the first "
                  f"measured recovery of this backup, {receipt['compared_with']}.")
        else:
            print("  This is the first measured recovery of this backup. Later ones are "
                  "compared with its answers.")
        if receipt["kind"] == "rehearsal":
            print("The rehearsal's folder was removed again.")
        else:
            print("Configure credentials and git passwords again before serving or fetching.")


def show_since(found):
    words = dict(new="new since the backup", grown="write logs with new lines",
                 changed="changed since the backup", missing="in the backup and not in the root")
    any_change = False
    for what, label in words.items():
        kinds = found[what]
        if kinds:
            any_change = True
            held = ", ".join(count(n, LABEL[kind], many(LABEL[kind]))
                             for kind, n in sorted(kinds.items()))
            print(f"  {label}: {held}")
    if not any_change:
        print("  The root's files are those of the backup.")
    elif found["new"] or found["grown"] or found["changed"]:
        print("  The backup does not hold these changes, and no recovery of it covers them.")
    for path in found["lost_records"]:
        print(f"  LOST IN THE ROOT {path}: the backup has it. Stop every writer and see "
              "eval/integrity/README.md before copying it back.")


def show_status(report):
    print(f"Backup {report['id'][:12]}, created {report['created']}: "
          f"{show_totals(report['totals'])}.")
    last = report["last_verified_recovery"]
    if last:
        print(f"Last verified recovery: {last['measured']} ({last['kind']}), "
              f"{count(report['recoveries'], 'measured recovery', 'measured recoveries')} "
              "in all.")
        show_measured(last["measured_facts"])
    else:
        print("Last verified recovery: none. No recovery of this backup has been measured.")
        print("  Creating the backup, verifying it and restoring it without asking Exograph "
              "do not count. Run: recover.py rehearse BACKUP --binary EXOGRAPH")
    if report["other_receipts"]:
        print(f"  {count(report['other_receipts'], 'line')} of the receipts are not of this "
              "manifest and say nothing about it.")
    if report["damage"]:
        print("THE BACKUP HAS CHANGED  It is not as the manifest lists it, whatever was "
              f"measured before. {count(len(report['damage']), 'entry', 'entries')}:")
        for item in report["damage"][:20]:
            print(f"  {item['what'].upper()} {LABEL[item['kind']]}: {item['path']}")
    else:
        print("Every file of the manifest is in the backup with its size. The files were not "
              "read: `verify` does that.")
    show_carried(report["carried"])
    if "since" in report:
        print("The root now, against this backup:")
        show_since(report["since"])


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    commands = parser.add_subparsers(dest="command", required=True)
    parsers = {name: commands.add_parser(name) for name in (
        "checklist", "backup", "verify", "rehearse", "restore", "status")}
    for name in ("checklist", "backup"):
        parsers[name].add_argument("root", type=Path)
        parsers[name].add_argument(
            "--user-names-ok", action="store_true",
            help="a name before the @ of an http URL is a user name, not a token")
    for name in ("backup", "verify", "rehearse", "restore", "status"):
        parsers[name].add_argument("backup", type=Path)
    for name in ("rehearse", "restore", "status"):
        parsers[name].add_argument(
            "--receipts", type=Path, metavar="FILE",
            help="where measured recoveries are recorded, if the backup cannot be written "
                 "to (default: recoveries.jsonl in the backup)")
    parsers["restore"].add_argument("destination", type=Path)
    for name in ("verify", "rehearse", "restore"):
        parsers[name].add_argument("--id", metavar="ID",
                                   help="the backup id, or its first digits")
    for name in ("rehearse", "restore"):
        # Kept as typed: `./exograph` is the one here, `exograph` the one on the path.
        parsers[name].add_argument("--binary", required=name == "rehearse",
                                   metavar="EXOGRAPH",
                                   help="the Exograph to measure the recovery with")
        parsers[name].add_argument("--notes", type=int, default=25, metavar="N",
                                   help="ask about the N newest notes (default 25)")
    parsers["status"].add_argument("--root", type=Path,
                                   help="also say how this root differs now")
    args = parser.parse_args(argv)
    # A file name that is not UTF-8 is printed as the bytes it is.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="surrogateescape")

    try:
        if args.command == "checklist":
            report, show = checklist(args.root, args.user_names_ok), show_checklist
        elif args.command == "backup":
            report, show = backup(args.root, args.backup, args.user_names_ok), show_backup
        elif args.command == "verify":
            report, show = verify(args.backup, args.id), show_verify
        elif args.command == "rehearse":
            report = rehearse(args.backup, args.binary, args.id, args.notes,
                              args.receipts)
            show = show_restore
        elif args.command == "restore":
            report = restore(args.backup, args.destination,
                             args.binary, args.id, args.notes,
                             args.receipts)
            show = show_restore
        else:
            report, show = status(args.backup, args.root, args.receipts), show_status
    except Refused as error:
        print(f"REFUSED  {error}", file=sys.stderr)
        return 2
    except Failed as error:
        print(f"FAILED  {error}", file=sys.stderr)
        return 1
    except (OSError, ValueError) as error:
        print(f"cannot go on: {error}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=1, sort_keys=True, default=str))
    else:
        show(report)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
