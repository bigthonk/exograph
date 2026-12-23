#!/usr/bin/env python3
"""Lose a laptop on synthetic data: back a root up, remove it, and recover it with
recover.py and a real binary. Then rehearse the failures.

The root is that of eval/integrity (#405), which starts from eval/restore (#382): two
vaults, a note that is in no commit, author records, write logs in both vaults, a source
and a mirror with a pinned commit. Everything happens in a temporary directory.
"""

import argparse
import importlib.util
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import recover  # noqa: E402

spec = importlib.util.spec_from_file_location("integrity_run",
                                              HERE.parents[1] / "eval/integrity/run.py")
drill = importlib.util.module_from_spec(spec)
spec.loader.exec_module(drill)
restore, expect = drill.restore, drill.expect

TOP = [".lock", "credentials", "index", "scratch.txt"]


def snapshot(top):
    """Every entry below `top`: its kind, mode, time of change and bytes."""
    found = {}
    for folder, names, files in os.walk(top):
        for name in names + files:
            path = Path(folder, name)
            seen = path.lstat()
            held = path.read_bytes() if stat.S_ISREG(seen.st_mode) else (
                os.readlink(path) if stat.S_ISLNK(seen.st_mode) else None)
            found[path.relative_to(top).as_posix()] = (seen.st_mode, seen.st_mtime_ns, held)
    return found


def observe(binary, root, anchor):
    """What Alice and Bob are answered: the calls of both evaluations."""
    return dict(integrity=drill.observe(binary, root),
                restore=restore.observe(binary, root, anchor))


def refused(action, *args, **options):
    try:
        action(*args, **options)
    except recover.Refused as error:
        return str(error)
    raise AssertionError(f"{action.__name__}{args} was not refused")


def run(binary, fixture, work):
    root, upstream, backup = work / "original", work / "upstream", work / "backup"
    private, writes, anchor, head = drill.seed(fixture, root, upstream)
    # What must stay behind: hosted credential state as 7.4 lays it out, and a stray file.
    (root / "credentials").mkdir(mode=0o700, exist_ok=True)
    (root / "credentials/c0ffee00.json").write_text('{"token_sha256":"synthetic"}\n')
    (root / "scratch.txt").write_text("not part of a root\n")
    expect(restore.sync(binary, root), head, "the original's head")
    answers = observe(binary, root, anchor)
    drill.check_baseline(root, answers["integrity"], private, writes, anchor)
    files, heads = restore.files(root), restore.vault_heads(root)
    before = snapshot(root)

    # 1. Create. The root is read, and stays as it was to the byte and the time.
    listed = recover.checklist(root)
    expect((listed["ok"], listed["vaults"], sorted(listed["excluded"])),
           (True, ["org", "person/alice"], TOP), "checklist")
    made = recover.backup(root, backup)
    expect(snapshot(root), before, "the backup changed the root")
    manifest = made["manifest"]
    expect(sorted(path.name for path in (backup / "root").iterdir()),
           ["exograph.toml", "mirrors", "vaults"], "what was copied")
    expect((sorted(manifest["excluded"]), manifest["excluded"]["credentials"]["entries"]),
           (TOP, 1), "what was left out")
    for word in (b"c0ffee00", b"synthetic"):
        expect(any(word in path.read_bytes() for path in backup.rglob("*") if path.is_file()),
               False, f"{word!r} in the backup")
    loose = dict(notes=3, sources=0, author_records=3, write_logs=4, other=0, ignored=0, deleted=0)
    expect(manifest["git"]["vaults/org/.git"]["uncommitted"], loose, "what is in no commit")
    expect(manifest["git"]["vaults/org/.git"]["head"], heads["org"], "the vault's commit")
    expect(manifest["provenance"]["verdict"], "NO LOSS FOUND", "provenance")
    expect(recover.status(backup)["last_verified_recovery"], None, "a created backup")
    print("CREATED  The root is unchanged. Credentials, index, lock and a stray file stayed "
          "behind and are named. 10 files of the shared vault are in no commit.")

    # 2. Verify. Still no recovery.
    expect(recover.verify(backup)["ok"], True, "verify")
    expect(recover.status(backup)["last_verified_recovery"], None, "a verified backup")
    shutil.rmtree(root)
    shutil.rmtree(upstream)
    plain = recover.restore(backup, work / "plain")
    expect((plain["ok"], plain["measured"]), (True, None), "a restore without a binary")
    expect(recover.status(backup)["last_verified_recovery"], None, "an unmeasured restore")
    print("VERIFIED  The archive matches its manifest, and so does a restore without a "
          "binary. No recovery is shown: none was measured.")

    # 3. Rehearse, then recover for keeps, with the original gone.
    first = recover.rehearse(backup, binary)
    expect((first["ok"], first["receipt"]["kind"], first["receipt"]["compared_with"]),
           (True, "rehearsal", None), "rehearsal")
    expect(Path(first["destination"]).exists(), False, "the rehearsal's folder")
    shown = recover.status(backup)
    expect((shown["ok"], shown["last_verified_recovery"]), (True, first["receipt"]), "status")
    dest = work / "restored"
    done = recover.restore(backup, dest, binary)
    expect((done["ok"], done["receipt"]["compared_with"], done["receipt"]["answers_compared"]),
           (True, first["receipt"]["measured"], first["measured"]["calls"]), "restore")
    expect(sorted(path.name for path in dest.iterdir()),
           ["exograph.toml", "index", "mirrors", "vaults"], "the restored root")
    expect(restore.files(dest), files, "restored files")
    expect(restore.vault_heads(dest), heads, "vault history")
    restore.check_untracked(dest / "vaults/org")
    expect(observe(binary, dest, anchor), answers, "restored answers")
    expect(recover.status(backup)["last_verified_recovery"], done["receipt"], "status")
    facts = done["measured"]
    expect([facts[key] for key in ("repos", "heads", "identities", "notes", "reads", "compared",
                                   "not_served", "write_ids")],
           [1, 1, 2, 4, 7, 7, 1, 11], "what was measured")
    print("PASS  With the original gone, the restored root gives every answer it gave: "
          "the uncommitted note, exact authors, write ids, evidence by reader and the "
          "pinned code. The last verified recovery is now shown, with what was measured.")

    # 4. A log is missing from the backup.
    damaged = work / "backup-without-log"
    shutil.copytree(backup, damaged)
    log = restore.log_file(damaged / "root", "org", writes[1]["write_id"])
    name = log.relative_to(damaged / "root").as_posix()
    log.unlink()
    found = recover.verify(damaged)
    expect((found["ok"], found["files"]),
           (False, [dict(path=name, what="missing", kind="write_logs")]), "a missing log")
    session = writes[1]["write_id"].split(".")[0]
    expect([(item["level"], item["kind"], item.get("writes")) for item in
            found["provenance"]["new"]],
           [("missing", "write_entry", [f"{session}.1", f"{session}.2"]),
            ("unexplained", "unlogged_lines", None)], "what the missing log held")
    never = work / "never"
    kept = recover.restore(damaged, never, binary)
    expect((kept["ok"], kept["written"], never.exists()), (False, False, False), "no restore")
    shown = recover.status(damaged)
    expect((shown["ok"], shown["damage"]),
           (False, [dict(path=name, what="missing", kind="write_logs")]), "status of the damage")
    print("FAILURE  A write log gone from the backup: named, with the two write ids it held. "
          "Nothing is restored, and status no longer vouches for the backup.")

    # 5. A log was already missing from the root when it was backed up.
    lossy, second = work / "root-without-log", work / "backup-of-loss"
    expect(recover.restore(backup, lossy)["ok"], True, "a root to damage")
    (lossy / name).unlink()
    made = recover.backup(lossy, second)
    missing = [dict(kind="write_entry", vault="org", at_least=2, orders=[[2, 3]],
                    writes=[f"{session}.1", f"{session}.2"])]
    expect((made["manifest"]["provenance"]["verdict"], made["manifest"]["provenance"]["missing"]),
           ("INCOMPLETE", missing), "a backup of a root that lost a log")
    checked = recover.verify(second)
    expect((checked["ok"], len(checked["carried"])), (True, 1), "the loss is carried")
    again = work / "restored-loss"
    expect(recover.restore(second, again, binary)["ok"], True, "restoring the loss")
    lost = {write["write_id"] for write in writes[1:3]}
    expect(drill.observe(binary, again),
           drill.without_writes(answers["integrity"], "timing", lost), "answers with the loss")
    print("FAILURE  A write log gone from the root before the backup: the backup says "
          "INCOMPLETE and names the writes. It restores what was there, and no more.")

    # 6. The destination is not empty.
    for target, why in ((dest, "is not empty"), (dest / "vaults/new", "is inside the root"),
                        (backup / "root/new", "must be apart")):
        kept = snapshot(dest), snapshot(backup)
        expect(why in refused(recover.restore, backup, target, binary), True, f"refusal: {why}")
        expect((snapshot(dest), snapshot(backup)), kept, "a refused restore wrote something")
    occupied = work / "occupied"
    occupied.mkdir()
    (occupied / "keep.txt").write_text("mine\n")
    kept = snapshot(occupied)
    expect("is not empty" in refused(recover.restore, backup, occupied), True, "one file")
    expect(snapshot(occupied), kept, "a refused restore wrote something")
    (work / "empty").mkdir()
    expect(recover.restore(backup, work / "empty")["ok"], True, "an empty folder")
    print("FAILURE  A destination that holds a root, is inside one or holds one file: "
          "refused, and not one byte of it changed. An empty folder is taken.")

    # 7. History and credentials.
    bare = work / "backup-without-history"
    shutil.copytree(backup, bare)
    shutil.rmtree(bare / "root/vaults/org/.git")
    found = recover.verify(bare)
    expect((found["ok"], {item["kind"] for item in found["files"]},
            {item["what"] for item in found["files"]}), (False, {"git"}, {"missing"}), "history")
    config = lossy / "exograph.toml"
    config.write_text(config.read_text().replace(
        '"../upstream"', '"https://scout:hunter2@example.test/kitchen/timer.git"'))
    said = refused(recover.backup, lossy, work / "leak")
    expect(("exograph.toml line 9" in said, "hunter2" in said, (work / "leak").exists()),
           (True, False, False), "a token in a URL")
    print("FAILURE  A vault's git history gone from the backup: every file of it is named. "
          "A token in a repository URL: no backup is made, and the token is not printed.")

    # 8. The root lives on after its backup.
    wrote = restore.call(binary, dest, "note_append", dict(
        vault="org", note="later.md", title="Later", observations=drill.decision("Buy a fan.")),
        person="bob")
    moved = recover.status(backup, root=dest)["since"]
    expect((moved["new"], moved["missing"], moved["lost_records"]),
           (dict(notes=1, author_records=1, write_logs=1), {}, []),
           "what the backup does not hold")
    later = restore.log_file(dest, "org", wrote["write_id"])
    (dest / name).unlink()
    later.unlink()
    moved = recover.status(backup, root=dest)["since"]
    expect((moved["new"], moved["missing"], moved["lost_records"]),
           (dict(notes=1, author_records=1), dict(write_logs=1), [name]),
           "a log lost since the backup")
    print("SINCE  After one more write, status names a note, a log and an author record that "
          "no recovery covers. A log lost from the root since is named, and the backup has it.")
    print("PASS  Backup, verification and recovery are told apart, every failure was caught, "
          "and no root or destination that existed was written to.")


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
        os.environ.update(HOME=tmp, XDG_CONFIG_HOME=tmp, GIT_CONFIG_NOSYSTEM="1", TMPDIR=tmp)
        tempfile.tempdir = None
        binary = args.binary.resolve()
        run(binary, (args.fixture_binary or binary).resolve(), Path(tmp).resolve())
