#!/usr/bin/env python3
"""Compare a running installed reader with a fresh launch after a Linux binary swap."""
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from typing import NamedTuple

from clients import Client, Home, require
import run


class Reader(Client):
    def connect(self, proc):
        # Keep the callable tied to this pipe. Client.call would launch a new process.
        return SimpleNamespace(call=super().connect(proc), image=Path(f"/proc/{proc.pid}/exe"))


class Observation(NamedTuple):
    image: str
    version: str
    capability: str


def digest(path):
    try:
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()
    except OSError:
        return "unknown"


def classify_help(code, text):
    lines = [line.strip() for line in text.splitlines()]
    if code == 2 and 'exograph: unknown command "codex-workflow"' in lines:
        return "absent"
    if code == 0 and "exograph codex-workflow check ROOT PERSON PROJECT" in lines:
        return "present"
    return "unknown"


def inspect(home, label, session, expected):
    status = session.call("status")
    server = status["server"]
    require(server["chain"] == ["person:blair", "agent:codex"] and not server.get("config_error")
            and status["vault"]["skipped"] == {"oversize": 0, "unreadable": 0},
            "unexpected reader or incomplete vault")
    image = digest(session.image)
    capability = "unknown"
    if image != "unknown" and image == expected:
        # Probe the executable backing this child, even after unlink. This is a
        # separate CLI invocation, never a claim about an MCP tool or model.
        try:
            result = subprocess.run([session.image, "codex-workflow", "--help"],
                                    cwd=home.path, env=home.env, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    encoding="utf-8", timeout=10)
            capability = classify_help(result.returncode, result.stdout)
        except (OSError, subprocess.TimeoutExpired, UnicodeError):
            pass
    print(f"  {label}: MCP={server['version']} sha256={image} codex-workflow={capability}")
    return Observation(image, server["version"], capability)


def needs_restart(held, fresh, initial, configured):
    require("unknown" not in held + fresh and held.image == initial and fresh.image == configured,
            "unverified reader image or capability")
    require(held.version == fresh.version and isinstance(held.version, str) and held.version,
            "expected the same version")
    if held.image == fresh.image:
        require(held.capability == fresh.capability, "inconsistent probe for the same image")
    return held.image != fresh.image


def read(session, note):
    page = session.call("read", vault=run.TEAM, note=note, verbosity="detailed")
    checksum = "sha256:" + hashlib.sha256(page["text"].encode()).hexdigest()
    loc = page["loc"]
    require(page["truncated"] is False and not page.get("cut")
            and loc["vault"] == run.TEAM and loc["note"] == note and loc["checksum"] == checksum,
            "incomplete or inconsistent read")
    return page


def evidence(session, old, correction, quote):
    link = run.retrieved(session, old, correction)
    note = read(session, run.NOTE)
    previous, current = note["lines"]
    require(previous["loc"]["line_id"] == old and previous["superseded_by"] == [link]
            and current["loc"] == link and link["checksum"] == note["loc"]["checksum"]
            and current["author"]["chain"] == ["person:mira"]
            and current["category"] == "supersedes" and not current.get("superseded_by")
            and current["pointers"] == [dict(type="supersedes", target=run.NOTE,
                                            line_id=old, resolved=True)]
            and current["sources"] == [dict(target="Revised plan", at="m2", resolved=True)]
            and note["text"].splitlines()[correction["line"] - 1] == quote and run.NEW in quote,
            "wrong correction")
    source = read(session, run.SOURCE)
    require(run.PASSAGE in source["text"].splitlines(), "wrong source passage")
    require(run.search(session, run.PRIVATE) == [], "unexpected private hit")
    return link, source["loc"]["checksum"]


def seed(writer, root, original):
    old = run.capture(writer, root, original, shared=True)
    private = run.capture(writer, root, original, shared=False)
    page = writer.call("search", query=run.PRIVATE, scope=["notes"], verbosity="detailed")
    hit, = page["hits"]
    require(hit["loc"]["vault"] == "person/alex" and hit["loc"]["line_id"] == private
            and run.CANARY in hit["text"][0], "owner cannot retrieve private control")
    return old


def exercise(base, before, after=None):
    home = Home(base / "admin")
    writer = Client(base, "claude-code", "alex")
    reader = Reader(base, "codex", "blair")
    reader.reject = (run.CANARY, "person/alex")
    root = base / "memory"
    original = base / "original"
    launch = base / "exograph"
    shutil.copyfile(before, original)
    original.chmod(0o700)
    # init registers current_exe. Start with a hard link so it records the
    # disposable path verbatim, then atomically replace that path with an alias.
    launch.hardlink_to(original)
    run.setup(home, launch, root, writer, reader)
    command = reader.command("exograph")
    require(command[:2] == [str(launch), "serve"], "unexpected launch path")
    old = seed(writer, root, original)
    print("  private control visible to owner")
    initial = digest(original)
    with reader.session("exograph") as held:
        hits = run.search(held, run.QUERY)
        saved, = [h for h in hits if h["loc"].get("line_id") == old]
        require(run.OLD in saved["text"][0] and not saved.get("superseded_by"), "Monday missing")
        print("  held: Monday before correction")
        target = original
        if after is not None:
            target = base / "replacement"
            shutil.copyfile(after, target)
            target.chmod(0o700)
        alias = base / "next"
        alias.symlink_to(target)
        alias.replace(launch)
        correction, quote = run.human(home, original, root, "person:mira", "supersedes", run.NEW, old)
        reader.run("codex", "mcp", "get", "exograph")
        require(reader.command("exograph") == command, "registration changed")
        configured = digest(launch)
        print(f"  registration=unchanged configured-sha256={configured}")
        require(launch.samefile(target), "wrong alias target")
        with reader.session("exograph") as fresh:
            left = inspect(home, "held", held, initial)
            right = inspect(home, "fresh", fresh, configured)
            receipts = []
            for label, session in (("held", held), ("fresh", fresh)):
                print(f"  checking {label} evidence")
                receipts.append(evidence(session, old, correction, quote))
                print(f"  {label}: {correction['line_id']} Friday@m2 private=hidden")
            require(receipts[0] == receipts[1], "different receipts")
            restart = needs_restart(left, right, initial, configured)
            print("  capability=" + ("same" if left.capability == right.capability else "different"))
            return restart


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path, required=True)
    parser.add_argument("--after", type=Path, required=True)
    args = parser.parse_args()
    if sys.platform != "linux":
        sys.exit("unknown: requires Linux and readable child images")
    for label, target in (("stable alias", None), ("swap", args.after)):
        print(label)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                restart = exercise(Path(tmp).resolve(), args.before, target)
        except (OSError, subprocess.SubprocessError, ValueError, LookupError, TypeError, AttributeError) as error:
            # Never echo a damaged reply, client configuration or a private path.
            sys.exit(f"FAIL {label}: {type(error).__name__}, restart=unknown")
        print(f"{label}: restart={'yes' if restart else 'no'}")
        if restart != (label == "swap"):
            sys.exit(f"FAIL {label}: expected an unchanged control and distinct swap artifacts")
    print("PASS")


if __name__ == "__main__":
    main()
