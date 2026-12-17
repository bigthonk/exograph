#!/usr/bin/env bash
# Audit P0, check 0.5 run B (tag 05b), on commit 82c8c3f: failure injection on the write
# path, without killing anything.
#
# Each case makes one step of a note_append fail through the state of the file system
# (a read-only directory, a file where a directory belongs, a full disk), runs the
# call through `exograph call`, and compares what the caller was told with the note on
# disk:
#
#   told success, note changed      consistent
#   told failure, note unchanged    consistent
#   told success, note unchanged    DEFECT
#   told failure, note changed      DEFECT (the caller cannot tell that the write landed)
#
# It also plants files beside the note whose names look like the server's temporary
# files and reports which of them a write deletes (case 15), and runs the first write to
# a new vault with no git on PATH (case 18).
#
# The full-disk cases need macOS hdiutil (a 2 MB image mounted without privileges) and
# are skipped where it is missing.
#
# usage:  05b-2.sh <path to the exograph binary>
# Exits 1 when a DEFECT line was printed, 0 when not.
set -u
BIN="${1:?usage: $0 <path to the exograph binary>}"
case "$BIN" in /*) ;; *) BIN="$(cd "$(dirname "$BIN")" && pwd)/$(basename "$BIN")" ;; esac
[ -x "$BIN" ] || { echo "not an executable: $BIN" >&2; exit 2; }
WORK="$(mktemp -d)"
MOUNT=""
cleanup() {
  [ -n "$MOUNT" ] && hdiutil detach "$MOUNT" -force >/dev/null 2>&1
  chmod -R u+rwx "$WORK" 2>/dev/null
  rm -rf "$WORK"
}
trap cleanup EXIT

if command -v hdiutil >/dev/null 2>&1; then
  if hdiutil create -size 2m -fs HFS+ -volname audit05b "$WORK/disk.dmg" >/dev/null 2>&1; then
    mkdir "$WORK/mnt"
    if hdiutil attach "$WORK/disk.dmg" -mountpoint "$WORK/mnt" -nobrowse >/dev/null 2>&1; then
      MOUNT="$WORK/mnt"
    fi
  fi
fi

python3 - "$BIN" "$WORK" "$MOUNT" <<'PY'
import hashlib
import json
import os
import re
import stat
import subprocess
import sys

BIN, WORK, MOUNT = sys.argv[1], sys.argv[2], sys.argv[3]
WHO = ["--as", "agent:claude-code", "--for", "person:alex"]
CONFIG = (
    'schema = 2\norganisation = "alex"\n\n[people.alex]\n\n'
    '[agents.claude-code]\nowner = "person:alex"\n'
)
VAULT = "vaults/person/alex"
NOTE = "projects/p.md"
defects = 0
rows = 0
# What the server names its temporary files: .<file>.<session or "author">-<16 hex>.tmp
TEMP = re.compile(r"^\.[^/]+\.(?:[0-9a-f]{12}|author)-[0-9a-f]{16}\.tmp$")


def cks(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def obs(text):
    return {"category": "fact", "text": text, "provenance": "stated", "unsourced": "agent"}


def call(root, tool, arguments):
    done = subprocess.run([BIN, "call", "--root", root] + WHO + [tool, json.dumps(arguments)],
                          capture_output=True)
    try:
        answer = json.loads(done.stdout)
    except ValueError:
        answer = None
    return done.returncode, answer


def read_bytes(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


def new_root(name, base=None):
    root = os.path.join(base or WORK, name)
    os.makedirs(root)
    with open(os.path.join(root, "exograph.toml"), "w") as f:
        f.write(CONFIG)
    rc, _ = call(root, "note_append", {"note": NOTE, "title": "P", "observations": [obs("seed line")]})
    assert rc == 0, "the seed write failed"
    return root


def log_text(root):
    text = b""
    base = os.path.join(root, VAULT, ".exograph", "writes")
    for here, _, files in os.walk(base):
        for name in files:
            text += read_bytes(os.path.join(here, name)) or b""
    return text


def temp_files(root):
    found = []
    for here, dirs, files in os.walk(os.path.join(root, VAULT)):
        if ".git" in dirs:
            dirs.remove(".git")
        found += [name for name in files if TEMP.match(name)]
    return found


def month_dir(root):
    base = os.path.join(root, VAULT, ".exograph", "writes")
    return os.path.join(base, sorted(os.listdir(base))[0])


def report(name, rc, answer, changed, logged, extra=""):
    """One line per case, and the verdict."""
    global defects, rows
    rows += 1
    ok = rc == 0 and answer is not None and "write_id" in answer
    told = "success" if ok else "failure (%s)" % ((answer or {}).get("error", {}).get("code", "no answer"))
    if ok and changed:
        verdict = "consistent"
    elif not ok and not changed:
        verdict = "consistent"
    elif ok:
        verdict = "DEFECT: told success, the note did not change"
    else:
        verdict = "DEFECT: told failure, the note changed"
    if verdict.startswith("DEFECT"):
        defects += 1
    message = (answer or {}).get("error", {}).get("message", "")
    message = message.replace(WORK, "<work>")
    print("%-58s told %-22s note %-9s log entry %-3s %s%s"
          % (name, told, "changed" if changed else "unchanged", "yes" if logged else "no", verdict, extra))
    if message:
        print("%-58s   message: %s" % ("", message[:200]))


def case(name, prepare, restore=None, note=NOTE, title=None, model=None, base=None):
    root = new_root(name.split(":")[0].replace(" ", "-"), base)
    path = os.path.join(root, VAULT, note)
    tok = "tok" + hashlib.sha1(name.encode()).hexdigest()[:12]
    arguments = {"note": note, "observations": [obs("line " + tok)]}
    if title:
        arguments["title"] = title
    if model:
        arguments["model"] = model
    undo = prepare(root)
    # The note as the injected state leaves it: what the call must keep or replace.
    before = read_bytes(path)
    if not title:
        arguments["expected_checksum"] = cks(before or b"")
    rc, answer = call(root, "note_append", arguments)
    after = read_bytes(path)
    if undo:
        undo()
    changed = after != before
    if changed and (after is None or tok.encode() not in after or not after.endswith(b"\n")):
        global defects
        defects += 1
        print("%-58s DEFECT: the note is neither its old content nor the complete new content" % name)
    extra = ""
    left = temp_files(root)
    if left:
        extra = "  temporary files left: %d" % len(left)
    report(name, rc, answer, changed, tok.encode() in log_text(root), extra)
    return root, rc, answer


def chmod(path, mode):
    old = stat.S_IMODE(os.stat(path).st_mode)
    os.chmod(path, mode)
    return lambda: os.chmod(path, old)


def replace_with_file(path):
    import shutil
    shutil.rmtree(path)
    with open(path, "w") as f:
        f.write("not a directory\n")
    return None


print("case                                                       what the caller was told, and the note on disk")
vault = lambda root, *parts: os.path.join(root, VAULT, *parts)

case("01 note directory read-only (0555)", lambda r: chmod(vault(r, "projects"), 0o555))
case("02 note file read-only (0444)", lambda r: chmod(vault(r, NOTE), 0o444))
case("03 note directory write and search only (0300)", lambda r: chmod(vault(r, "projects"), 0o300))
case("04 vault directory read-only (0555): new note in new dir", lambda r: chmod(vault(r), 0o555),
     note="fresh/n.md", title="N")
case("05 .exograph replaced by a file", lambda r: replace_with_file(vault(r, ".exograph")))
case("06 .exograph/writes read-only (0555)", lambda r: chmod(vault(r, ".exograph", "writes"), 0o555))
case("07 .exograph/writes/<month> read-only (0555)", lambda r: chmod(month_dir(r), 0o555))
case("08 .exograph/writes/<month> replaced by a file", lambda r: replace_with_file(month_dir(r)))
case("09 .exograph/authors read-only (0555): new author", lambda r: chmod(vault(r, ".exograph", "authors"), 0o555),
     model="example/model-one")
case("10 .exograph/authors replaced by a file: new author", lambda r: replace_with_file(vault(r, ".exograph", "authors")),
     model="example/model-two")
case("11 <root>/.lock read-only (0444)", lambda r: chmod(os.path.join(r, ".lock"), 0o444))


def lock_is_a_directory(root):
    os.remove(os.path.join(root, ".lock"))
    os.mkdir(os.path.join(root, ".lock"))


case("12 <root>/.lock replaced by a directory", lock_is_a_directory)


def no_lock_and_read_only_root(root):
    os.remove(os.path.join(root, ".lock"))
    return chmod(root, 0o555)


case("13 root read-only (0555) and no .lock yet", no_lock_and_read_only_root)


def note_is_a_directory(root):
    os.remove(vault(root, NOTE))
    os.mkdir(vault(root, NOTE))


# The note path names a directory: the checksum is of the old file, so the call fails
# either way; what matters is that nothing is written.
case("14 note replaced by a directory", note_is_a_directory)

# Temporary names. The server's own are .<file>.<session>-<16 random hex>.tmp, so the
# name of the next one cannot be pre-created. What can be planted is a name of the shape
# the clean-up before each write matches: .<file>.<anything>.tmp beside the note.
planted = {
    ".p.md.draft.tmp": "a file the server did not make, .<note>.<word>.tmp",
    ".p.md.tmp": "a file the server did not make, .<note>.tmp",
    ".p.md.0123456789ab-0123456789abcdef.tmp": "the exact shape of the server's own temporary file",
    ".q.md.draft.tmp": "the same shape for another note",
    "p.md.bak": "an ordinary backup name",
}


def plant(root):
    for name in planted:
        with open(vault(root, "projects", name), "w") as f:
            f.write("the owner's own text\n")
    os.mkdir(vault(root, "projects", ".p.md.dir.tmp"))
    return None


root, rc, _ = case("15 files named like temporary files beside the note", plant)
for name, what in planted.items():
    gone = not os.path.exists(vault(root, "projects", name))
    not_ours = "did not make" in what or "another" in what or "ordinary" in what
    verdict = "kept"
    if gone and not_ours:
        verdict = "DEFECT: deleted by the write, and the caller was not told"
        defects += 1
    elif gone:
        verdict = "deleted (it has the shape of a stale temporary file of the server)"
    print("   %-45s %-55s %s" % (name, what, verdict))
print("   %-45s %-55s %s" % (".p.md.dir.tmp/", "a directory of that shape",
                             "kept" if os.path.isdir(vault(root, "projects", ".p.md.dir.tmp")) else "removed"))

# git init fails on the first write to a root with no vault (no git on PATH).
root = os.path.join(WORK, "18-no-git")
os.makedirs(root)
with open(os.path.join(root, "exograph.toml"), "w") as f:
    f.write(CONFIG)
done = subprocess.run(
    [BIN, "call", "--root", root] + WHO + ["note_append", json.dumps(
        {"note": NOTE, "title": "P", "observations": [obs("first line")]})],
    capture_output=True, env=dict(os.environ, PATH="/nonexistent"))
try:
    answer = json.loads(done.stdout)
except ValueError:
    answer = None
report("18 first write to a new vault, git init cannot run", done.returncode, answer,
       os.path.exists(vault(root, NOTE)), False,
       "  vault directory left: %s" % ("yes" if os.path.isdir(vault(root)) else "no"))
if os.path.isdir(vault(root)):
    defects += 1
    print("   DEFECT: a vault directory without a repository is left behind")

# A full disk.
if not MOUNT:
    print("16 full disk: skipped (no disk image could be mounted without privileges)")
else:
    def fill(root, leave):
        """Fills the volume so that about `leave` bytes stay free."""
        filler = os.path.join(MOUNT, "filler")
        with open(filler, "wb", buffering=0) as f:
            for chunk in (65536, 4096, 512):
                while True:
                    try:
                        f.write(b"\0" * chunk)
                    except OSError:
                        break
            f.truncate(max(f.tell() - leave, 0))
            os.fsync(f.fileno())
        return lambda: os.remove(filler)

    def big_note(root):
        # A note of about 60 KB, so that its replacement needs more room than a log line.
        path = vault(root, NOTE)
        with open(path, "ab") as f:
            for i in range(600):
                f.write(("- [fact] filler line %04d %s #stated (unsourced - owner fiat, agent)\n" % (i, "x" * 60)).encode())

    def full(leave, grow):
        def prepare(root):
            if grow:
                big_note(root)
            return fill(root, leave)
        return prepare

    r16, _, _ = case("16 full disk: no room for the log line", full(0, False), base=MOUNT)
    r17, _, _ = case("17 full disk: room for the log line, not for the note", full(16 * 1024, True), base=MOUNT)
    for name, root in (("16", r16), ("17", r17)):
        before = read_bytes(vault(root, NOTE))
        rc, answer = call(root, "note_append", {"note": NOTE, "expected_checksum": cks(before),
                                                "observations": [obs("after the disk had room again")]})
        after = read_bytes(vault(root, NOTE))
        report("%s  the same write once the disk has room again" % name, rc, answer, after != before, True)
        text = log_text(root)
        partial = [line for line in text.split(b"\n") if line and not line.rstrip().endswith(b"}")]
        print("   %s write log after both calls: %d lines, %d partial" % (name, text.count(b"\n"), len(partial)))
        if partial or not text.endswith(b"\n"):
            defects += 1
            print("   DEFECT: the write log holds a partial line")

print()
print("%d cases, %d defect lines" % (rows, defects))
sys.exit(1 if defects else 0)
PY
