"""Reproduce the paired retrieval packets using Git and Exograph, offline."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from story import HERE, LIMIT, cutoffs

sys.path.insert(0, str(HERE.parent))
from mcp import Server

CONFIG = """schema = 2
organisation = "parcel"
[people.ira]
teams = ["parcel"]
[agents.shift]
kind = "ai"
owner = "team:parcel"
teams = ["parcel"]
"""


def retrieve(binary, root, condition):
    (root / "exograph.toml").write_text(CONFIG)
    vault = root / "vaults/team/parcel"
    (vault / "sources").mkdir(parents=True)
    env = {"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}

    def git(*args):
        return subprocess.check_output(["git", "-c", "user.name=intake", "-c",
                                        "user.email=intake@parcel.example", *args],
                                       cwd=vault, env=env, text=True)

    git("init", "-q", "-b", "main")
    files, exograph = {}, {}
    for session, sources in cutoffs(condition):
        day = session["day"]
        for key, text in sources.items():
            if key.startswith(day):
                record = f"---\ntitle: Shift {key}\ntype: source\n---\n# Shift {key}\n\n{text}\n"
                (vault / "sources" / f"{key}.md").write_text(record)
        git("add", "sources")
        git("commit", "-qm", day)
        subprocess.run([binary, "sync", "--root", root, "--no-fetch"], check=True,
                       stdout=subprocess.DEVNULL)
        server = Server(binary, root, ["--as", "agent:shift", "--for", "person:ira"])
        try:
            server.handshake()
            files[day], exograph[day] = [], []
            for word, limit in [(session["task"], LIMIT), ("approval", 1)]:
                paths = git("grep", "-ilw", word, "HEAD", "--", "*.md").splitlines()
                files[day].extend(Path(p.split(":", 1)[1]).stem for p in sorted(paths, reverse=True)[:limit])
                ok, result, _ = server.call("search", {"query": word, "scope": ["notes"], "limit": limit})
                if not ok:
                    raise ValueError(result)
                exograph[day].extend(Path(h["loc"]["note"]).stem for h in result.get("hits", []))
        finally:
            server.close()
    return {f"files-{condition}": files, f"exograph-{condition}": exograph}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    args = parser.parse_args()
    packets = {}
    for condition in ("corrected", "control"):
        with tempfile.TemporaryDirectory() as tmp:
            packets.update(retrieve(args.binary.resolve(), Path(tmp), condition))
    print(json.dumps(packets, indent=2))


if __name__ == "__main__":
    main()
