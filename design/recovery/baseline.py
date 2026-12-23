#!/usr/bin/env python3
"""What the recovery recipe of eval/restore and the checker of eval/integrity leave open.

Three controls on the synthetic root of eval/integrity, with a real binary. Each must
hold for this script to pass: they are the questions that recover.py is there to answer,
measured without it. Nothing in this file uses the prototype.
"""

import argparse
import importlib.util
import os
from pathlib import Path
import shutil
import sys
import tempfile

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("integrity_run",
                                              HERE.parents[1] / "eval/integrity/run.py")
drill = importlib.util.module_from_spec(spec)
spec.loader.exec_module(drill)
check, restore, expect = drill.check, drill.restore, drill.expect


def run(binary, fixture, work):
    root, upstream = work / "original", work / "upstream"
    _, _, _, head = drill.seed(fixture, root, upstream)
    # Hosted state, as `exograph credential issue` leaves it (contract 7.4). Synthetic.
    (root / "credentials").mkdir(mode=0o700, exist_ok=True)
    (root / "credentials/c0ffee00.json").write_text('{"token_sha256":"synthetic"}\n')
    inventory = check.inventory(root)

    # 1. The recipe copies the three truths by name. A copy of the folder itself does not.
    whole = work / "whole-folder"
    shutil.copytree(root, whole)
    expect((whole / "credentials/c0ffee00.json").is_file(), True, "credentials in a plain copy")
    expect((whole / "index").is_dir(), True, "index in a plain copy")
    print("OPEN  A copy of the whole folder carries credentials/ and index/. Nothing says so.")

    snapshot = work / "snapshot"
    restore.backup(root, snapshot)
    shutil.rmtree(root)
    shutil.rmtree(upstream)
    control = work / "control"
    shutil.copytree(snapshot, control)
    restore.rebuild(binary, control, head)
    answers = drill.observe(binary, control)

    # 2. A vault's own history can go, and no tool, check or inventory notices.
    bare = work / "without-history"
    shutil.copytree(snapshot, bare)
    shutil.rmtree(bare / "vaults/org/.git")
    restore.rebuild(binary, bare, head)
    expect(drill.observe(binary, bare), answers, "answers without the vault's history")
    report = check.check(bare)
    expect((report["missing"], report["unexplained"]), ([], []), "the checker without history")
    expect(check.compare(bare, inventory), ([], []), "the inventory without history")
    print("OPEN  Without the git history of a vault, every answer, the checker and the "
          "inventory are as before.")

    # 3. Copying into a folder that is not empty merges the two.
    merged = work / "merged"
    (merged / "vaults/org").mkdir(parents=True)
    (merged / "vaults/org/stale.md").write_text("# Stale\n\n- [fact] From another root. #stated\n")
    shutil.copytree(snapshot, merged, dirs_exist_ok=True)
    restore.sync(binary, merged)
    stale = drill.ask(binary, merged, "read", {"vault": "org", "note": "stale.md"}, "alice")
    expect(stale["text"].startswith("# Stale"), True, "the stale note is served")
    print("OPEN  A copy into a folder that already holds files keeps them: the restored root "
          "serves a note the backup never had.")
    print("PASS  Three questions are open without the prototype. No step records that a "
          "recovery was measured.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=HERE.parents[1] / "target/release/exograph")
    parser.add_argument("--fixture-binary", type=Path,
                        help="writes the fixture, for a --binary that cannot clone a local path")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        for name in list(os.environ):
            if name.startswith("GIT_"):
                del os.environ[name]
        os.environ.update(HOME=tmp, XDG_CONFIG_HOME=tmp, GIT_CONFIG_NOSYSTEM="1")
        binary = args.binary.resolve()
        run(binary, (args.fixture_binary or binary).resolve(), Path(tmp).resolve())
    sys.exit(0)
