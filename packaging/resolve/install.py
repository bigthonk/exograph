#!/usr/bin/env python3
"""Preview, install or remove the opt-in Exograph resolver for one local MCP client."""

import argparse
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import tomllib
import urllib.request
import zipfile

NAME = "exograph-resolve"
# Keep the original v0.2.0 manifest for verified removal of existing installs.
LEGACY_FILES = {
    "resolve-mcp/server.py": "f017e5d8e5941d4e22b64dc59c4553ef679a55eb71be370801e7183586939d43",
    "current-answer/current_answer.py": "ccfa7c9daaa880c8d701ee716cb50e9da8b06d9bdacfddaaa69fb09a2ff1ca53",
    "current-answer/question_words.py": "c12056e82b43baf5ab21bd2ce21b59e1e21a4001c6032f6e3813dce7dddffcc6",
    "current-answer/tool_client.py": "56bf69300db0a384265e8e9a09aca2e441ac1e40b1364e090097f46ecb28066b",
}
REV = "dda78987c8096cb23ca0f0ec3a1cc5dee71ed394"
FILES = {
    **LEGACY_FILES,
    "current-answer/current_answer.py": "a76ef2b6fc51446ed064fbba939099012a82240120503bfa74a2edcd73762308",
    "current-answer/endorsement.py": "318cd62828edda4ae085a3f99925b656e0503b7f71b669049fc21f4beb8536e6",
}
MAIN = b"""import sys
sys.path.insert(0, sys.argv[0] + '/resolve-mcp')
from server import main
main()
"""


def bundle(entry, read, files=FILES):
    """Reproducible bytes, including the exact entry we own for safe removal."""
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as out:
        out.writestr(zipfile.ZipInfo("__main__.py"), MAIN)
        out.writestr(zipfile.ZipInfo("entry.json"), json.dumps(entry, sort_keys=True))
        for name, digest in files.items():
            content = read(name)
            if hashlib.sha256(content).hexdigest() != digest:
                raise ValueError(f"checksum mismatch for {name}")
            out.writestr(zipfile.ZipInfo(name), content)
    return data.getvalue()


def download(name):
    url = f"https://raw.githubusercontent.com/bigthonk/exograph/{REV}/examples/{name}"
    with urllib.request.urlopen(url, timeout=30) as response:
        return response.read()


def unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("duplicate key in client configuration")
    return dict(pairs)


def config_path(client):
    if client == "codex":
        base = os.environ.get("CODEX_HOME") or Path.home() / ".codex"
        name = "config.toml"
    else:
        base = os.environ.get("CLAUDE_CONFIG_DIR") or Path.home()
        name = ".claude.json"
    if not Path(base).is_absolute():
        raise ValueError("use an absolute client home")
    return Path(base).resolve() / name


def launch(args, app):
    binary = shutil.which(args.binary)
    if not binary or not (args.root / "exograph.toml").is_file():
        raise ValueError("need an executable exograph and a root containing exograph.toml")
    command = str(Path(sys.executable).absolute())
    argv = ["-I", "-S", str(app), "--binary", str(Path(binary).absolute()),
            "--root", str(args.root.resolve()), "--as", args.actor]
    for identity in args.chain:
        argv.extend(["--for", identity])
    if not all(s.strip() and "${" not in s for s in [command, *argv]):
        raise ValueError("empty values and client variable expansion are unsupported")
    entry = {"command": command, "args": argv}
    if args.client == "claude-code":
        entry.update(type="stdio", env={})
    return entry


def change(text, doc, key, existing, wanted):
    """Check the whole TOML document after splicing our block."""
    servers = doc.setdefault(key, {})
    if wanted:
        servers[NAME] = wanted
    else:
        del servers[NAME]
    if key == "mcpServers":
        return json.dumps(doc, indent=2, allow_nan=False) + "\n"

    def literal(value):
        return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")

    entry = existing or wanted
    block = (f"\n[mcp_servers.{NAME}]\ncommand = {literal(entry['command'])}\n"
             f"args = {literal(entry['args'])}\n")
    updated = text + block if wanted else text.replace(block, "", 1)
    parsed = tomllib.loads(updated)
    if not servers and key not in parsed:
        del doc[key]
    if parsed != doc:
        raise ValueError("cannot safely edit this TOML layout")
    return updated


def read_file(path):
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError(f"expected a regular file at {path}")
    return path.read_bytes() if path.exists() else None


def write_file(path, before, after):
    """Publish complete files only. Recheck for edits before replacing a file."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        temp = Path(tmp.name)
        try:
            tmp.write(after)
            tmp.close()
            if before is None:
                os.link(temp, path)
            elif read_file(path) == before:
                os.replace(temp, path)
            else:
                raise ValueError(f"{path} changed during setup")
        finally:
            temp.unlink(missing_ok=True)


def receipt(app, installed, *, removing):
    if installed is None:
        return None
    with zipfile.ZipFile(io.BytesIO(installed)) as archive:
        entry = json.loads(archive.read("entry.json"))
        legacy = "current-answer/endorsement.py" not in archive.namelist()
        if (not isinstance(entry, dict) or not isinstance(entry.get("args"), list)
                or entry["args"][:3] != ["-I", "-S", str(app)]
                or bundle(entry, archive.read, LEGACY_FILES if legacy else FILES) != installed):
            raise ValueError(f"unrecognized or modified {app}")
        if legacy and not removing:
            raise ValueError("older resolver installed, remove it before reinstalling")
        return entry


def setup(args):
    config = config_path(args.client)
    app = config.with_name(f".{NAME}-{args.client}.pyz")
    before = read_file(config)
    codex = args.client == "codex"
    text = (before or b"").decode()
    doc = tomllib.loads(text) if codex else json.loads(
        "{}" if before is None else text, object_pairs_hook=unique)
    key = "mcp_servers" if codex else "mcpServers"
    if not isinstance(doc, dict) or not isinstance(doc.get(key, {}), dict):
        raise ValueError("expected a client configuration and server table")
    servers = doc.get(key, {})
    existing = servers.get(NAME)
    installed = read_file(app)
    owned = receipt(app, installed, removing=args.remove)
    if NAME in servers and (not owned or existing != owned):
        raise ValueError(f"refusing to change unrelated or modified {NAME} in {config}")

    wanted = None if args.remove else launch(args, app)
    if wanted and owned and owned != wanted:
        raise ValueError("different installation present, remove it before changing settings")
    if existing == wanted and bool(installed) == bool(wanted):
        print(f"{NAME} already {'installed' if wanted else 'absent'} in {config}")
        return
    updated = change(text, doc, key, existing, wanted).encode() if existing != wanted else before
    print("Remove" if args.remove else "Install", NAME, "in", config)
    print("Runtime:", app)
    print(json.dumps(wanted or owned))
    if not args.apply:
        print("Preview only. Add --apply to proceed.")
        return
    if wanted and not installed:
        def read(name):
            return (args.source / name).read_bytes() if args.source else download(name)
        write_file(app, None, bundle(wanted, read))
    if updated != before:
        write_file(config, before, updated)
    if args.remove:
        if read_file(app) != installed:
            raise ValueError("runtime changed during removal")
        app.unlink()
    print("Done. Restart the client.")


def nonempty_path(value):
    if not value.strip():
        raise argparse.ArgumentTypeError("expected a nonempty path")
    return Path(value)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("client", choices=["claude-code", "codex"])
    parser.add_argument("--root", type=nonempty_path)
    parser.add_argument("--as", dest="actor")
    parser.add_argument("--for", dest="chain", action="append", default=[])
    parser.add_argument("--binary", help="portable executable (default: exograph on PATH)")
    parser.add_argument("--source", type=nonempty_path, help="offline examples directory")
    parser.add_argument("--remove", action="store_true")
    parser.add_argument("--apply", action="store_true", help="make the previewed changes")
    args = parser.parse_args()
    if args.remove:
        if (args.root or args.actor is not None or args.chain or args.source
                or args.binary is not None):
            parser.error("remove takes only the client name and optional --apply")
    elif not args.root or not args.actor:
        parser.error("installation needs --root and --as")
    elif args.binary is None:
        args.binary = "exograph"
    try:
        setup(args)
    except (OSError, ValueError, KeyError, RuntimeError, http.client.HTTPException,
            zipfile.BadZipFile) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
