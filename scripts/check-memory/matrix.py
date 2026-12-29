#!/usr/bin/env python3
"""Run check_memory.py on every copy that eval/integrity/run.py makes: the complete one, one
for each kind of loss, and each again after the lost file was copied back. That evaluation
asks a real Exograph and checks its answers; this adds the command, its exit status, and
that not a byte, mode or time under the copy changed. Synthetic data in a temporary folder."""

import argparse
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location(
    "integrity_run", HERE.parents[1] / "eval/integrity/run.py")
matrix = importlib.util.module_from_spec(spec)
spec.loader.exec_module(matrix)
expect = matrix.expect

# For each copy: the status and the kinds missing and unexplained, by the files alone and
# with the inventory of the root before the loss.
CLEAN = (0, [], [])
WANTED = {
    "control": (CLEAN, CLEAN),
    "author": ((1, ["author_record"], []), (1, ["author_record", "inventory_record"], [])),
    "approver": ((1, ["author_record"], []), (1, ["author_record", "inventory_record"], [])),
    "log": ((1, ["write_entry"], ["unlogged_lines"]),
            (1, ["write_entry", "inventory_record"], ["unlogged_lines"])),
    "read-line": ((3, [], ["read_line"]), (3, [], ["read_line", "inventory_change"])),
    "latest-log": ((3, [], ["unlogged_lines"]),
                   (1, ["inventory_record"], ["unlogged_lines"])),
    "no-trace": (CLEAN, (1, ["inventory_record"], ["inventory_file"])),
}


def state(root):
    """Every entry of the root: its kind and mode, size, modification time and bytes."""
    found = {}
    for path in [root, *sorted(root.rglob("*"))]:
        info = path.lstat()
        found[path.relative_to(root).as_posix()] = (
            info.st_mode, info.st_size, info.st_mtime_ns,
            path.read_bytes() if path.is_file() and not path.is_symlink() else None)
    return found


def withheld(root):
    """The text of every line of every note that says something, and the notes' names."""
    found, names = set(), set()
    for path in (root / "vaults").rglob("*.md"):
        if ".exograph" not in path.parts and ".git" not in path.parts:
            names.add(path.name)
            for line in path.read_text().splitlines():
                text = line.split("#stated")[0].split("(by:")[0].removeprefix("- [fact] ")
                found.add(text.removeprefix("- [decision] ").strip("-# "))
    return {text for text in found if len(text) > 5}, names


TEXTS, NAMES = set(), set()     # of the complete copy, which is checked first


def ask(root, *args):
    """The status and the output of the command, which must leave the root as it was."""
    if not TEXTS:
        expect(root.name, "control", "the copy that has every note")
        for kept, found in zip((TEXTS, NAMES), withheld(root)):
            kept.update(found)
    before = state(root)
    result = subprocess.run([sys.executable, HERE / "check_memory.py", root, *args],
                            capture_output=True, text=True)
    expect(state(root) == before, True, f"{root.name}: the root is as it was")
    expect(result.stderr, "", f"{root.name}: errors")
    for text in TEXTS if "--paths" in args else TEXTS | NAMES:
        if text in result.stdout:
            raise AssertionError(f"{root.name}: the output holds {text!r}")
    return result.returncode, result.stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--binary", type=Path,
                        default=HERE.parents[1] / "target/release/exograph")
    parser.add_argument("--fixture-binary", type=Path,
                        help="writes the fixture, for a --binary that cannot clone a local path")
    args = parser.parse_args()
    seen = []

    with tempfile.TemporaryDirectory() as tmp:
        for name in list(os.environ):
            if name.startswith("GIT_"):
                del os.environ[name]
        os.environ.update(HOME=tmp, XDG_CONFIG_HOME=tmp, GIT_CONFIG_NOSYSTEM="1")
        saved, work = Path(tmp).resolve() / "inventory.json", Path(tmp).resolve() / "work"
        work.mkdir()
        check, inventory = matrix.check.check, matrix.check.inventory

        def checked(root):
            """In place of the checker's own function: the matrix calls it once for each
            damaged copy and once more when the copy is whole again."""
            again = root.name in seen
            seen.append(root.name)
            wanted = (CLEAN, CLEAN) if again else WANTED[root.name]
            for expected, more in zip(wanted, ([], ["--previous", saved])):
                code, text = ask(root, "--json", *more)
                report = json.loads(text)
                expect((code, *([item["kind"] for item in report[level]]
                                for level in ("missing", "unexplained"))), expected,
                       f"{root.name} {'recovered' if again else 'damaged'} {more[:1]}")
                expect((report["exit_status"], report["compared"]), (code, bool(more)), root.name)
                for form in ([], ["--paths"], ["--paths", "--json"]):
                    expect(ask(root, *more, *form)[0], code, f"{root.name}: {form}")
            shown = "recovered" if again else "as made"
            print(f"  check_memory.py  {root.name}, {shown}: exit {wanted[0][0]}, and "
                  f"{wanted[1][0]} with the inventory")
            return check(root)

        def saving(root):
            found = inventory(root)
            saved.write_text(json.dumps(found))
            return found

        matrix.check.check, matrix.check.inventory = checked, saving
        binary = args.binary.resolve()
        matrix.run(binary, (args.fixture_binary or binary).resolve(), work)
    expect(seen, ["control", *(name for name in WANTED if name != "control" for _ in range(2))],
           "copies checked")
    print(f"PASS  {len(seen)} copies: every exit status and finding as expected, no root "
          "changed, no text of a note was printed, and the name of one only with --paths.")


if __name__ == "__main__":
    main()
