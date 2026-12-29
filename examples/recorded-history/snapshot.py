"""Read one permitted local vault. Only private scratch roots go to the server."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import stat
import subprocess
import threading
import tomllib

import mcp

LIMIT = 120  # seconds per repo command or server session


class Incomplete(Exception):
    pass


class Unavailable(Exception):
    pass


class ServerUnavailable(Exception):
    pass


@contextmanager
def directory(name, parent=None):
    # On a case-folding volume, a departed member's vault may still exist.
    if parent is not None and name not in os.listdir(parent):
        raise Unavailable
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def read(fd, name):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(name, flags, dir_fd=fd), "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise Incomplete
        limit = 8 << 20
        data = f.read(limit + 1)
        if len(data) > limit:
            raise Incomplete
        return data.decode("utf-8")


def config(root):
    with directory(root) as fd:
        return read(fd, "exograph.toml")


def offline(binary, scratch, settings):
    # serve automatically fetches configured repositories. Let the portable CLI
    # remove them from a private config first, checking that nothing else changes.
    try:
        expected = tomllib.loads(settings)
    except tomllib.TOMLDecodeError as error:
        raise ServerUnavailable from error
    if expected.get("repo", []) == []:
        return settings
    del expected["repo"]
    path = scratch / "exograph.toml"
    path.write_text(settings, encoding="utf-8")

    def repo(*args):
        try:
            run = subprocess.run([binary, "repo", *args, "--root", scratch],
                                 capture_output=True, timeout=LIMIT, check=True)
            return json.loads(run.stdout)
        except (OSError, subprocess.SubprocessError, ValueError) as error:
            raise ServerUnavailable from error

    for item in repo("list")["repos"]:
        repo("remove", item["id"])
    text = path.read_text(encoding="utf-8")
    if tomllib.loads(text) != expected or repo("list")["repos"]:
        raise Incomplete
    return text


def snapshot(root, vault):
    files = {}
    size = 0

    def collect(fd, prefix):
        nonlocal size
        if prefix.count("/") > 64:
            raise Incomplete
        for name in os.listdir(fd):
            name.encode("utf-8")
            path = prefix + name
            mode = os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode
            if stat.S_ISLNK(mode) or "\\" in name:
                raise Incomplete
            if stat.S_ISDIR(mode):
                if name.startswith(".") and path != ".exograph":
                    continue
                if prefix == ".exograph/" and name not in ("authors", "writes"):
                    continue
                with directory(name, fd) as child:
                    collect(child, path + "/")
            elif (path.startswith(".exograph/writes/") and name.endswith(".jsonl")
                  or name.endswith(".md") and (not prefix.startswith(".exograph/")
                                               or prefix == ".exograph/authors/")):
                text = read(fd, name)
                size += len(text.encode())
                if size > 32 << 20 or len(files) >= 1000:
                    raise Incomplete
                files[path] = text

    with directory(root) as base, directory("vaults", base) as vaults:
        kind, _, name = vault.partition("/")
        with directory(kind, vaults) as group:
            if name:
                with directory(name, group) as selected:
                    collect(selected, "")
            else:
                collect(group, "")
    return files


class Client:
    def __init__(self, server):
        self.server = server

    def call(self, tool, args):
        ok, body, _ = self.server.call(tool, args)
        return ok, body


@contextmanager
def serving(args, root: Path, settings, files):
    root.mkdir()
    (root / "exograph.toml").write_text(settings, encoding="utf-8")
    for name, text in files.items():
        # Never replay logs. They can contain later writes and read sets.
        if name.startswith(".exograph/writes/"):
            continue
        path = root / "vaults" / args.vault / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    caller = ["--as", args.actor]
    for identity in args.chain:
        caller.extend(["--for", identity])
    try:
        server = mcp.Server(args.binary, root, caller)
    except OSError as error:
        raise ServerUnavailable from error
    timer = threading.Timer(LIMIT, server.proc.kill)
    try:
        timer.start()
        try:
            server.handshake()
        except (RuntimeError, BrokenPipeError, ValueError, KeyError, TypeError) as error:
            raise ServerUnavailable from error
        client = Client(server)
        ok, status = client.call("status", {})
        if not ok or status["server"].get("config_error"):
            raise Incomplete
        if args.vault not in status["server"]["vaults"]:
            raise Unavailable
        stats = status["vault"]
        if any(stats["skipped"].values()) or stats["rejected_authors"]:
            raise Incomplete
        yield client
    finally:
        timer.cancel()
        server.close()
        server.proc.stdout.close()
