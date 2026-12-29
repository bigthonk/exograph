#!/usr/bin/env python3
"""Rehearse one saved observation and its evidence on a disposable offline copy."""

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
from urllib.parse import quote

UNKNOWN = "unverifiable"
INTERRUPTS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


def require(condition):
    if not condition:
        raise ValueError


def checked_path(path):
    """Reject aliases before following any component. Inputs must be stopped."""
    path = path.absolute()
    require(".." not in path.parts and path.anchor == "/")
    for component in reversed(path.parents):
        require(stat.S_ISDIR(component.lstat().st_mode))
    require(not stat.S_ISLNK(path.lstat().st_mode))
    return path


def regular(info):
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def stage(source, dest, device):
    # Copy bytes only. In particular, never reproduce links, permissions or xattrs.
    info = source.lstat()
    require(info.st_dev == device)
    if stat.S_ISDIR(info.st_mode):
        dest.mkdir(mode=0o700)
        for child in source.iterdir():
            stage(child, dest / child.name, device)
    else:
        require(regular(info))
        # Git can refer to another directory even without a filesystem symlink.
        require(source.name != ".git")
        if source.parent.name.endswith(".git"):
            require(source.name != "commondir")
        if source.parent.parts[-2:] == ("objects", "info"):
            require(source.name not in {"alternates", "http-alternates"})
        shutil.copyfile(source, dest)


def relative(name):
    require("\\" not in name and "\0" not in name)
    require(all(part not in ("", ".", "..") for part in name.split("/")))


def note_location(loc):
    relative(loc["note"])
    require(re.fullmatch(r"org|(team|person|agent)/[a-z0-9][A-Za-z0-9-]*", loc["vault"]))
    require(re.fullmatch(r"sha256:[a-f0-9]{64}", loc["checksum"]))


def span(lines):
    first, last = lines
    require(type(first) is int and type(last) is int and 1 <= first <= last)


def validate(plan):
    require(plan.keys() == {"loc", "author", "write_id", "evidence"})
    loc = plan["loc"]
    require(loc.keys() == {"vault", "note", "checksum", "lines", "line_id"})
    note_location(loc)
    span(loc["lines"])
    require(loc["lines"][0] == loc["lines"][1])
    require(re.fullmatch("[a-f0-9]{12}", loc["line_id"]))
    require(plan["author"]["origin"] == "record")
    require(isinstance(plan["write_id"], str) and plan["write_id"])
    require(isinstance(plan["evidence"], list) and plan["evidence"])
    for target in plan["evidence"]:
        if "note" in target:
            require(target.keys() == {"note", "vault", "checksum"})
            note_location(target)
        else:
            relative(target["repo"])
            require(re.fullmatch("[a-f0-9]{40}", target["commit"]))
            if "path" in target:
                relative(target["path"])
                require(target.keys() <= {"repo", "path", "commit", "lines", "symbol"})
                if "lines" in target:
                    span(target["lines"])
                    require("symbol" not in target)
                if "symbol" in target:
                    require(isinstance(target["symbol"], str) and target["symbol"])
            else:
                require(target.keys() == {"repo", "commit"})


def result(match, complete=True):
    if match:
        return "retained"
    return "missing" if complete else UNKNOWN


def read_args(loc):
    if "note" in loc:
        return {"vault": loc["vault"], "note": loc["note"]}
    if "symbol" in loc:
        # Anchor lookup selects the recorded definition even with duplicate names.
        symbol = quote(loc["symbol"])
        if re.fullmatch(r"L[0-9]+(-L[0-9]+)?", symbol):
            symbol = "%4C" + symbol[1:]
        path = quote(loc["repo"] + "/" + loc["path"])
        return {"anchor": f"code://{path}#{symbol}@{loc['commit']}"}
    if "path" in loc:
        # A commit argument requests a diff. as_of reads the pinned file.
        args = loc.copy()
        args["as_of"] = args.pop("commit")
        return args
    return loc


def links(call, loc):
    args = dict(read_args(loc), line_id=loc["line_id"], kind=["evidence"], direction="out")
    targets = []
    while True:
        page = call("links", args)
        if "error" in page or page.get("cut"):
            return None
        for edge in page["edges"]:
            if edge.get("cut"):
                return None
            if edge["kind"] == "evidence" and edge["from"] == loc:
                targets.append(edge["to"])
        if not page["more"]:
            return targets
        args["cursor"] = page["cursor"]


def inspect_copy(binary, root, person, plan):
    home = str(root.parent)
    env = dict(HOME=home, XDG_CONFIG_HOME=home, TMPDIR=home, PATH=home,
               GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="")

    def invoke(command, *args):
        proc = subprocess.run([binary, command, "--root", root, *args], cwd=home, env=env,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=600)
        require(proc.returncode in (0, 1))
        return proc.returncode, json.loads(proc.stdout)

    def call(tool, args):
        code, body = invoke("call", "--as", person, tool, json.dumps(args))
        require((code == 0) == ("error" not in body))
        return body

    code, sync = invoke("sync", "--no-fetch")
    require(all(r["cloned"] is False and r["fetched"] is False for r in sync["repos"]))
    ready = {r["repo"] for r in sync["repos"] if not r["error"] and not r["missing_refs"]}
    vault_ok = not sync["vault"].get("error") and not any(sync["vault"]["skipped"].values())
    complete = not code and sync["ok"] and vault_ok and len(ready) == len(sync["repos"])
    report = {"rebuild": "retained" if complete else UNKNOWN, "note": UNKNOWN,
              "author": UNKNOWN, "write_id": UNKNOWN, "evidence": []}

    server = call("status", {})["server"]
    require(server["chain"] == [person] and server["identity_trust"] == "local")
    visible = server["vaults"]

    def read(loc, detailed=False):
        if "vault" in loc and loc["vault"] not in visible:
            return UNKNOWN, None
        args = read_args(loc)
        # A note's location checksums the entire file even on a short read.
        # Check it before requesting a line which a damaged copy may have lost.
        body = call("read", dict(args, max_lines=1 if "note" in loc else 2000))
        if "error" in body:
            reliable = vault_ok if "vault" in loc else loc["repo"] in ready
            if reliable and body["error"]["code"] == "not_found":
                return "missing", None
            return UNKNOWN, None
        if "note" in loc:
            actual = body["loc"]
            if actual["vault"] != loc["vault"] or actual["note"] != loc["note"]:
                return result(False, vault_ok), None
            if actual["checksum"] != loc["checksum"]:
                return "changed", None
            if not detailed:
                return "retained", None
            body = call("read", dict(args, lines=loc["lines"], verbosity="detailed"))
        if "error" in body or body.get("cut") or body["truncated"]:
            return UNKNOWN, None
        expected = {k: v for k, v in loc.items() if k != "line_id"}
        actual = body["loc"].copy()
        if "symbol" in expected:
            # A symbol edge names the symbol. read also reports its resolved span.
            actual.pop("lines", None)
        return result(actual == expected), body

    loc = plan["loc"]
    report["note"], note = read(loc, detailed=True)
    targets = None
    if report["note"] == "retained":
        lines = [line for line in note.get("lines", []) if line["loc"] == loc]
        if len(lines) == 1 and not lines[0].get("cut"):
            for field in ("author", "write_id"):
                report[field] = result(lines[0].get(field) == plan[field], vault_ok)
            targets = links(call, loc)

    for target in plan["evidence"]:
        kind = "note" if "note" in target else "code" if "path" in target else "commit"
        link = UNKNOWN
        if targets is not None and (kind != "note" or target["vault"] in visible):
            link = result(target in targets, vault_ok)
        outcome, _ = read(target)
        report["evidence"].append({"kind": kind, "link": link, "target": outcome})
    return report


def ignore_interrupts():
    for sig in INTERRUPTS:
        signal.signal(sig, signal.SIG_IGN)


@contextmanager
def private_copy(scratch):
    with tempfile.TemporaryDirectory(dir=scratch, prefix="restore-drill-") as work:
        try:
            yield Path(work) / "root"
        finally:
            # Even the first signal can arrive while rmtree is removing the copy.
            ignore_interrupts()


def run(args):
    backup = checked_path(args.backup)
    binary = checked_path(args.binary)
    expect = checked_path(args.expect)
    # Never use the user's TMPDIR, which could itself be inside the backup.
    scratch = checked_path(Path("/tmp"))
    require(backup != scratch and backup not in scratch.parents and backup.is_dir())
    # Cargo normally hard-links the trusted executable into its deps directory.
    require(backup not in binary.parents and binary.is_file())
    require(backup not in expect.parents and regular(expect.lstat()))
    require(re.fullmatch("person:[a-z0-9][A-Za-z0-9-]*", args.person))
    plan = json.loads(expect.read_bytes())
    validate(plan)
    device = backup.stat().st_dev
    require(regular((backup / "exograph.toml").lstat()))
    with private_copy(scratch) as root:
        root.mkdir(mode=0o700)
        stage(backup / "exograph.toml", root / "exograph.toml", device)
        for name in ("vaults", "mirrors"):
            source = backup / name
            try:
                info = source.lstat()
            except FileNotFoundError:
                continue
            require(stat.S_ISDIR(info.st_mode))
            stage(source, root / name, device)
        return inspect_copy(binary, root, args.person, plan)


def interrupt(signum, frame):
    ignore_interrupts()
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backup", type=Path)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--expect", type=Path, required=True)
    parser.add_argument("--as", dest="person", required=True)
    args = parser.parse_args()
    for sig in INTERRUPTS:
        if signal.getsignal(sig) != signal.SIG_IGN:
            signal.signal(sig, interrupt)
    try:
        report = run(args)
    except KeyboardInterrupt:
        print("Drill interrupted.", file=sys.stderr)
        return 130
    except (OSError, ValueError, TypeError, LookupError, AttributeError, RecursionError,
            subprocess.TimeoutExpired):
        print("Cannot verify. Check paths, backup, baseline, binary and local identity.",
              file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    checks = [report[key] for key in ("rebuild", "note", "author", "write_id")]
    for item in report["evidence"]:
        checks.extend((item["link"], item["target"]))
    return 0 if all(check == "retained" for check in checks) else 1


if __name__ == "__main__":
    sys.exit(main())
