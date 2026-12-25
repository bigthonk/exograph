#!/usr/bin/env python3
"""Makes the root of a hosted team, or checks the one that is there.

    python3 examples/hosted-team/bootstrap.py --root <folder> [--config <file>] [--binary <exograph>]

A folder that is missing or empty gets one file, exograph.toml: a copy of the one beside this
script, or of --config. In a folder that has an exograph.toml nothing is written, so running
this again is safe, also while a server runs. Either way it then says who may read and write
what, as this binary's `status` gives it. It issues no credential and prints no token.

Exits 1 when the root cannot be used, or is open to other accounts of the machine.
Python 3.11 or later, standard library only.
"""
import argparse
import json
import os
import stat
import subprocess
import sys
import tempfile
import tomllib

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
SAMPLE = os.path.join(HERE, "exograph.toml")
BINARY = os.path.join(REPO, "rattle", "rust", "target", "release", "exograph")
NAME = "exograph.toml"


class Refused(Exception):
    """The root cannot be made or used. Nothing in it was changed."""


def ask(binary, *args):
    """Runs a command of exograph that only reads. Returns its JSON and its warnings."""
    done = subprocess.run([binary, *args], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    if done.returncode:
        raise Refused(done.stderr.strip().removeprefix("exograph: ") or "%s ended with status %d" % (binary, done.returncode))
    try:
        return json.loads(done.stdout), done.stderr.strip()
    except ValueError:
        raise Refused("%s %s did not answer as exograph does" % (binary, " ".join(args[:2]))) from None


def private(path):
    """Refuses a folder that another account of this machine could read or change."""
    found = os.lstat(path)
    if not stat.S_ISDIR(found.st_mode):
        raise Refused("%s is not a folder (a link to one is refused too)" % path)
    if found.st_uid != os.geteuid():
        raise Refused("%s belongs to another account; run this as the account of the server" % path)
    if stat.S_IMODE(found.st_mode) & 0o077:
        raise Refused("%s is open to other accounts (mode %o): run `chmod 700` on it" % (path, stat.S_IMODE(found.st_mode)))


def make(binary, root, config):
    """Writes the config into a missing or empty folder. The binary must accept it first."""
    with tempfile.TemporaryDirectory() as trial:
        with open(os.path.join(trial, NAME), "wb") as f:
            f.write(config)
        ask(binary, "repo", "list", "--root", trial)
    try:
        os.mkdir(root, 0o700)
    except FileExistsError:
        pass
    private(root)
    path = os.path.join(root, NAME)
    # O_EXCL: a config that appeared in the meantime is somebody's, and is not replaced.
    out = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(out, "wb") as f:
            f.write(config)
            f.flush()
            os.fsync(f.fileno())
    except BaseException:
        os.unlink(path)
        raise


def bootstrap(binary, root, config):
    """Makes the root or leaves the one that is there, then checks it. True when made."""
    root = os.path.normpath(root)       # with a slash at its end, a link would pass for a folder
    path = os.path.join(root, NAME)
    if os.path.lexists(root):
        private(root)
    made = not os.path.lexists(path)
    if made:
        if os.path.lexists(root) and os.listdir(root):
            raise Refused("%s has files but no %s, so it is not a root; name another folder" % (root, NAME))
        make(binary, root, config)
    if not stat.S_ISREG(os.lstat(path).st_mode):
        raise Refused("%s is not a regular file" % path)
    ask(binary, "repo", "list", "--root", root)         # reads the config, and refuses a bad one
    _, skipped = ask(binary, "credential", "list", "--root", root)
    if skipped:
        raise Refused("a file under credentials/ cannot be read, and signs nobody in: " + skipped)
    return made


def flags(chain):
    """How a command is told who is calling: the agent, then whom it works for."""
    *earlier, actor = chain.split(" > ")
    return ["--as", actor] + [x for who in earlier for x in ("--for", who)]


def scopes(binary, root):
    """What each caller may read and write, by the binary's own `status`: caller, reads, writes.
    Every person, every agent by itself, and every agent for each person it may work for. An
    identity that is refused, as a suspended agent is, has the reason in place of the two."""
    with open(os.path.join(root, NAME), "rb") as f:
        config = tomllib.load(f)
    people = ["person:" + name for name in config.get("people", {})]
    agents = ["agent:" + name for name in config.get("agents", {})]
    pairs = ["%s > %s" % (person, agent) for person in people for agent in agents]
    for chain in people + agents + pairs:
        try:
            server = ask(binary, "call", "--root", root, *flags(chain), "status", "{}")[0]["server"]
        except Refused as why:
            if chain not in pairs:
                yield chain, str(why), None
            continue
        yield chain, server["vaults"], server["write_vaults"]


def show_scopes(rows, say):
    """One line per caller. `+` marks a vault it may write to as well."""
    say("  %-32s reads (+ and writes)" % "caller")
    for chain, reads, writes in rows:
        say("  %-32s %s" % (chain, "refused: " + reads if writes is None
                            else ", ".join(("+" if v in writes else "") + v for v in sorted(reads))))


def report(binary, root, config, say):
    """`bootstrap`, then what the root is now: who may read and write what, and its repositories."""
    made = bootstrap(binary, root, config)
    path = os.path.join(os.path.normpath(root), NAME)
    with open(path, "rb") as f:
        same = f.read() == config
    say("%s %s%s" % ("made" if made else "kept", path, "" if same else ", which differs from the sample or the --config of this run"))
    show_scopes(scopes(binary, root), say)
    repos = ask(binary, "repo", "list", "--root", root)[0]["repos"]
    say("repositories:" if repos else "repositories: none")
    for repo in repos:
        say("  %s, which every caller above reads in full" % repo["id"])
    return made


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", required=True, help="the folder to make or to check")
    parser.add_argument("--config", default=SAMPLE, help="what a new root starts from; default: the sample beside this script")
    parser.add_argument("--binary", default=BINARY, help="default: the release build in rattle/rust")
    args = parser.parse_args()
    try:
        with open(args.config, "rb") as f:
            config = f.read()
        report(args.binary, args.root, config, print)
    except (Refused, OSError, subprocess.SubprocessError) as why:
        print("refused: %s" % why, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
