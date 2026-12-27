"""Child of probe.py. Only fixed step names may leave this disposable home."""
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

FLAGS = ("--root", "memory", "--as", "agent:codex", "--for", "person:alice")
TARGET = dict(vault="person/alice", note="projects/bridge.md")
OBSERVATION = dict(category="decision", text="Use oak", provenance="stated",
                   unsourced="Synthetic design review")
BASELINE = Path("before")


def snapshot():
    # Include logs, indexes, configuration and the private baseline. Skip atime
    # (reads can change it) and never follow the runner's tool symlinks.
    files = {}
    for path in Path(".").rglob("*"):
        info = path.lstat()
        data = path.read_bytes() if stat.S_ISREG(info.st_mode) else None
        files[path] = (info.st_mode, info.st_ino, info.st_ctime_ns, info.st_mtime_ns, data)
    return files


def command(*args, body=b"", discard=False):
    # The parent's deadline covers all children. Never keep the lost reply.
    output = subprocess.DEVNULL if discard else subprocess.PIPE
    with subprocess.Popen([sys.argv[1], *args], stdin=subprocess.PIPE, stdout=output,
                          stderr=subprocess.DEVNULL) as child:
        child.stdin.write(body)
        child.stdin.close()
        reply = b"" if discard else child.stdout.read(65537)
        if len(reply) > 65536:
            child.kill()
            raise OverflowError
        return child.wait(), reply


def checked_command(step, *args, body=b"", created=None):
    before = snapshot()
    code, reply = command(*args, body=body)
    after = snapshot()
    if created is not None:
        after.pop(created, None)
    if before != after:
        print(step + " changed files")
        sys.exit(1)
    return code, json.loads(reply)


def recover(action, request, status, baseline=BASELINE):
    created = baseline if action == "capture" else None
    code, result = checked_command(action, "reconcile-append", action, baseline, *FLAGS,
                                   body=request.encode(), created=created)
    if code == 1 and result == {"status": "unresolved"} and status != "unresolved":
        print("capture" if action == "capture" else status)
        sys.exit(2)
    if code != int(status == "unresolved") or result.get("status") != status:
        raise ValueError
    if status != "matched" and result != {"status": status}:
        raise ValueError
    return result


class Contradiction(Exception):
    """A complete read conflicts with the expected single append."""


def expected_match(seed):
    code, read = checked_command("read", "call", *FLAGS, "read",
                                 json.dumps(dict(TARGET, verbosity="detailed")))
    if (code or read["truncated"] is not False
            or read.get("cut") is not None or read.get("next") is not None):
        raise ValueError
    if (read["vaults"] != [TARGET["vault"]] or read["loc"]["checksum"] == seed["checksum"]
            or len(read["lines"]) != 2):
        raise Contradiction

    old, new = read["lines"]
    loc = new["loc"]
    write = re.fullmatch(r"[0-9a-f]{12}\.([0-9]+)", new["write_id"])
    if (any(read["loc"][key] != value or loc[key] != value for key, value in TARGET.items())
            or loc["checksum"] != read["loc"]["checksum"]
            or old["write_id"] != seed["write_id"] or new["write_id"] == old["write_id"]
            or not write or not 0 < int(write[1]) < 2**32
            or not re.fullmatch(r"[0-9a-f]{12}", loc["line_id"])):
        raise Contradiction

    number = loc["lines"][0]
    lines = read["text"].splitlines()
    day = new["written"]
    line = (f"- [decision] Use oak #stated (by:codex@{new['author']['id']} {day}) "
            f"(unsourced - owner fiat, {OBSERVATION['unsourced']}) ({day})")
    if (new["author"] != seed["author"]
            or new["author"]["chain"] != ["person:alice", "agent:codex"]
            or any(new[key] != OBSERVATION[key] for key in ("category", "provenance", "unsourced"))
            or number <= old["loc"]["lines"][0]
            or not 1 <= number <= len(lines) or lines[number - 1] != line):
        raise Contradiction
    return dict(status="matched", line=number, line_id=loc["line_id"], write_id=new["write_id"])


def exercise():
    if Path.home() != Path.cwd() or os.environ.get("PATH") != str(Path.cwd() / "bin"):
        sys.exit("Invoke through probe.py")
    step = "init"
    try:
        code, _ = command("init", "--root", "memory", "--name", "alice", "--no-clients")
        if code:
            raise ValueError
        # An earlier identical observation must never count as the new write.
        step = "seed"
        draft = dict(TARGET, observations=[OBSERVATION])
        code, reply = command("call", *FLAGS, "note_append", json.dumps(dict(draft, title="Bridge")))
        seed = json.loads(reply)
        if code or not seed["checksum"] or not seed["write_id"]:
            raise ValueError
        request = json.dumps(dict(draft, expected_checksum=seed["checksum"]))

        step = "capture"
        recover("capture", request, "captured")
        step = "private baseline"
        info = BASELINE.lstat()
        if (not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_nlink != 1 or not info.st_size
                or OBSERVATION["text"].encode() in BASELINE.read_bytes()):
            raise ValueError
        step = "unchanged"
        recover("check", request, "unchanged")
        step = "append"
        code, _ = command("call", *FLAGS, "note_append", request, discard=True)
        if code:
            raise ValueError
        step = "matched"
        found = recover("check", request, "matched")
        step = "read"
        expected = expected_match(seed)
        step = "matched"
        if found != expected or type(found["line"]) is not int:
            raise ValueError
        step = "missing baseline"
        recover("check", request, "unresolved", Path("missing"))
    except Contradiction:
        print("observation")
        return 1
    except OverflowError:
        print("output limit")
        return 2
    except (OSError, KeyError, TypeError, ValueError, IndexError, RecursionError, AttributeError):
        print(step)
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(exercise())
