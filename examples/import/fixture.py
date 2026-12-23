#!/usr/bin/env python3
"""Generate a synthetic collection and a partly populated vault in a new directory."""

import argparse
from pathlib import Path


def generate(root):
    root.mkdir()
    collection = root / "collection"
    vault = root / "vault"
    (collection / "field").mkdir(parents=True)
    (collection / ".cache").mkdir()
    (collection / ".cache/private.md").write_bytes(b"Hidden note\n")
    (collection / ".visible.md").write_bytes(b"An ordinary dot file\n")
    (collection / "field/東京.md").write_bytes(
        b"---\ntitle: 'Field trip'\n---\n# Other heading\n"
        b"Orchard canary [[return]] [map](map.png)\n"
    )
    (collection / "return.md").write_bytes(b"~~~\n# Example\n~~~\n## Field trip ##\n")
    (collection / "shortcut.md").symlink_to("return.md")
    (collection / "alias").symlink_to("field", target_is_directory=True)
    (collection / "map.png").write_bytes(b"\x89PNG\r\n")
    (collection / "draft.MD").write_bytes(b"Wrong extension\n")
    (collection / "same.md").write_bytes(b"Stored already\n")
    (collection / "new.md").write_bytes(b"New version\n")
    (collection / "route.md").write_bytes(b"South\n")

    target = vault / "sources/notes"
    target.mkdir(parents=True)
    (target / "same.md").write_bytes(b"Stored already\n")
    (target / "new.md").write_bytes(b"Old version\n")
    (target / "Route.md").write_bytes(b"North\n")
    (vault / "local.md").write_bytes(b"# Field trip\nVault canary\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    generate(parser.parse_args().directory)
