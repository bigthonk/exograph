"""Read one permitted local vault without mutating the source root."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import threading
import tomllib

_EVAL_DIR = str(Path(__file__).resolve().parents[2] / "eval")
if _EVAL_DIR not in sys.path:
    sys.path.insert(0, _EVAL_DIR)

import mcp  # noqa: E402

LIMIT = 120  # seconds per repo command or server session
MAX_FILE_BYTES = 8 << 20
MAX_TOTAL_BYTES = 32 << 20
MAX_FILES = 1000
MAX_DEPTH = 64

VAULT_RE = re.compile(r"^(org|(team|person|agent)/[a-z0-9][a-z0-9-]*)$")


class Incomplete(Exception):
    """The root or server reply could not be verified completely."""


class Unavailable(Exception):
    """The requested vault or note is absent or outside the caller's scope."""


class ServerUnavailable(Exception):
    """The local Exograph binary or configuration could not start."""


def valid_vault(value):
    return isinstance(value, str) and bool(VAULT_RE.fullmatch(value))


def contained_path(value):
    """True for a `/`-separated relative path that cannot leave the directory it is joined to:
    not absolute, and with no empty, `.` or `..` part, backslash or NUL."""
    if not isinstance(value, str) or not value:
        return False
    if "\\" in value or "\0" in value or value.startswith("/"):
        return False
    return not any(part in ("", ".", "..") for part in value.split("/"))


def contained_note_path(value):
    """True for a path that can name a note or a source file of a vault: contained, Markdown,
    and in no directory whose name starts with a dot, so never under `.exograph/`."""
    if not contained_path(value) or not value.endswith(".md"):
        return False
    return not any(part.startswith(".") for part in value.split("/")[:-1])


def valid_note_path(value):
    if not contained_note_path(value) or value.rsplit("/", 1)[-1].startswith("."):
        return False
    return not value.startswith(("sources/", ".exograph/"))


@contextmanager
def open_dir(name, parent=None):
    if parent is not None and name not in os.listdir(parent):
        raise Unavailable
    try:
        fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    except FileNotFoundError as error:
        raise Unavailable from error
    except OSError as error:
        raise Incomplete from error
    try:
        yield fd
    finally:
        os.close(fd)


def read_regular_text(fd, name):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        raw_fd = os.open(name, flags, dir_fd=fd)
    except FileNotFoundError as error:
        raise Unavailable from error
    except OSError as error:
        raise Incomplete from error
    with os.fdopen(raw_fd, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise Incomplete
        data = handle.read(MAX_FILE_BYTES + 1)
        if len(data) > MAX_FILE_BYTES:
            raise Incomplete
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise Incomplete from error


def read_config(root):
    with open_dir(root) as fd:
        return read_regular_text(fd, "exograph.toml")


def strip_repos_offline(binary, scratch, settings):
    """Remove configured repositories in a scratch config so serve never fetches."""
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
            done = subprocess.run(
                [binary, "repo", *args, "--root", scratch],
                capture_output=True,
                stdin=subprocess.DEVNULL,
                timeout=LIMIT,
                check=True,
            )
            return json.loads(done.stdout)
        except (OSError, subprocess.SubprocessError, ValueError) as error:
            raise ServerUnavailable from error

    for item in repo("list")["repos"]:
        repo("remove", item["id"])
    text = path.read_text(encoding="utf-8")
    if tomllib.loads(text) != expected or repo("list")["repos"]:
        raise Incomplete
    return text


def snapshot_vault(root, vault):
    """Copy Markdown notes and author records of one vault into memory; never reads write logs."""
    files = {}
    total_bytes = 0

    def walk(fd, prefix):
        nonlocal total_bytes
        if prefix.count("/") > MAX_DEPTH:
            raise Incomplete
        for name in os.listdir(fd):
            try:
                name.encode("utf-8")
            except UnicodeEncodeError as error:
                raise Incomplete from error
            rel = prefix + name
            mode = os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode
            if stat.S_ISLNK(mode) or "\\" in name:
                raise Incomplete
            if stat.S_ISDIR(mode):
                if name.startswith(".") and rel != ".exograph":
                    continue
                if prefix == ".exograph/" and name != "authors":
                    continue
                with open_dir(name, fd) as child:
                    walk(child, rel + "/")
            elif name.endswith(".md") and (
                not prefix.startswith(".exograph/") or prefix == ".exograph/authors/"
            ):
                text = read_regular_text(fd, name)
                total_bytes += len(text.encode("utf-8"))
                if total_bytes > MAX_TOTAL_BYTES or len(files) >= MAX_FILES:
                    raise Incomplete
                files[rel] = text

    with open_dir(root) as base, open_dir("vaults", base) as vaults:
        kind, _, name = vault.partition("/")
        with open_dir(kind, vaults) as group:
            if name:
                with open_dir(name, group) as selected:
                    walk(selected, "")
            else:
                walk(group, "")
    return files


class Client:
    """Thin adapter around eval/mcp.py's Server for current_answer.Reader."""

    def __init__(self, server):
        self.server = server

    def call(self, tool, args):
        ok, body, _ = self.server.call(tool, args)
        return ok, body


@contextmanager
def serve_scratch(binary, scratch_root: Path, actor, chain, vault, settings, files):
    """Run an offline Exograph server in a private scratch root and verify caller scope."""
    # Every path is checked before the first mkdir or write: a file name can come from a packet.
    if not valid_vault(vault) or not all(map(contained_path, files)):
        raise Incomplete
    scratch_root.mkdir()
    (scratch_root / "exograph.toml").write_text(settings, encoding="utf-8")
    vault_root = scratch_root.resolve(strict=True) / "vaults" / vault
    for rel, text in files.items():
        if rel.startswith(".exograph/writes/"):
            continue
        target = vault_root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        # The directory that takes the file must be inside the scratch vault as it is on disk.
        if not target.parent.resolve(strict=True).is_relative_to(vault_root):
            raise Incomplete
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)

    caller = ["--as", actor]
    for identity in chain:
        caller.extend(["--for", identity])
    try:
        server = mcp.Server(binary, scratch_root, caller, check_shapes=True)
    except OSError as error:
        raise ServerUnavailable from error

    timer = threading.Timer(LIMIT, server.proc.kill)
    try:
        timer.start()
        try:
            server.handshake("dispatch-history", "1")
        except (RuntimeError, BrokenPipeError, ValueError, KeyError, TypeError) as error:
            raise ServerUnavailable from error
        client = Client(server)
        ok, status = client.call("status", {})
        if not ok or status["server"].get("config_error"):
            raise Incomplete
        if vault not in status["server"]["vaults"]:
            raise Unavailable
        stats = status["vault"]
        if any(stats["skipped"].values()) or stats["rejected_authors"]:
            raise Incomplete
        yield client, status, server
    finally:
        timer.cancel()
        server.close()
        if server.proc.stdout is not None:
            server.proc.stdout.close()


def safe_tmp_base(root: Path):
    """Return /tmp resolved and ensure it is outside the source root."""
    base = Path("/tmp").resolve()
    try:
        resolved_root = root.resolve(strict=True)
    except OSError as error:
        raise Unavailable from error
    if base.is_relative_to(resolved_root):
        raise Incomplete
    return base
