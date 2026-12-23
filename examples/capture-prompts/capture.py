"""Try one simulated task handoff with a real server and a disposable root."""
import argparse
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "memory-workflow"))
import replay  # noqa: E402

CHAIN = ["person:alice", "agent:codex"]
VAULT = "person/alice"
SOURCE = "the user, during this task"


@dataclass(frozen=True)
class OwnerDecision:
    """A decision the owner stated directly. The topic stays fixed across edits."""
    project: str
    topic: str
    text: str


REHEARSAL = OwnerDecision("juniper", "rollback-rehearsal", "The Juniper rollback rehearsal is on Tuesday")


def valid(text):
    return 0 < len(text) <= 2000 and text.isprintable() and text == text.strip()


def terminal(prompt):
    # Keep the preview on the same terminal output checked by offer.
    print(prompt, end="", flush=True)
    return input()


def review(note, text, ask):
    """Only an explicit save of the last preview gives consent."""
    revision = 0
    try:
        while valid(text):
            # A pasted second line or a reply to an earlier preview isn't consent.
            revision += 1
            confirm = f"save {revision}-{secrets.token_hex(2)}"
            choice = ask(
                f"Save this decision?\n  {text}\n"
                f"  Author: {' > '.join(CHAIN)}\n  Private: {VAULT} / {note}\n"
                f"  Source: unsourced ({SOURCE})\n  Uncertainty: stated\n"
                f"Type {confirm} to confirm this is your decision, edit, dismiss [default], or annoying: "
            )
            if choice == confirm:
                return "accepted", text
            if choice == "annoying":
                return "annoying", None
            if choice != "edit":
                break
            text = ask("One plain sentence without tags, stamps, citations or a closing date "
                       "(empty cancels): ").strip()
    except (EOFError, KeyboardInterrupt):
        pass
    return "dismissed", None


def existing(client, note):
    client.identify(CHAIN)
    if VAULT not in client.write_vaults:
        raise replay.Stop("The private vault is unavailable.")
    # One note per decision. A previous edit might share no words with the proposal.
    if client.whole(VAULT, note) is not None:
        return f"Review the existing note at {VAULT} / {note}."
    return None


def observation(text):
    return {"category": "decision", "text": text, "provenance": "stated", "unsourced": SOURCE}


def verify(client, body, note, line):
    # The servers also echo the vault (eval/session.py), but AppendResult
    # doesn't require it. Always check the actual vault in the read-back.
    if (body.get("vault", VAULT) != VAULT or body["note"] != note or body["author"]["chain"] != CHAIN
            or len(body["written"]) != 1):
        raise replay.Stop("The append result differs from the approved request.")
    written = body["written"][0]
    loc = {"vault": VAULT, "note": note, "lines": [written["line"]] * 2, "line_id": written["line_id"]}
    back = client.read_line(loc)
    if not back.get("date") or not back.get("written"):
        raise replay.Stop("The saved decision is missing a date.")
    # Compare the literal sentence, including any template variables (contract 4.2).
    actor = CHAIN[-1].split(":")[1]
    stamp = f"(by:{actor}@{body['author']['id']} {back['written']})"
    expected = (f"- [decision] {line['text']} #stated {stamp} "
                f"(unsourced - owner fiat, {SOURCE}) ({back['date']})")
    if (any(back["loc"].get(k) != v for k, v in loc.items())
            or ("write_id" in back and back["write_id"] != body["write_id"])
            or back["author"] != body["author"] or back["category"] != line["category"]
            or back["provenance"] != line["provenance"] or back.get("unsourced") != SOURCE
            or back["sources"] or back["text"] != expected):
        raise replay.Stop("The line read back differs from the approved decision.")
    return replay.place(loc)


def offer(binary, root, counts, *, decision, enabled_project=None, handoff=False, ask=None):
    if not handoff or decision is None or decision.project != enabled_project:
        return None
    if ask is None:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise replay.Stop("Review needs an interactive terminal.")
        ask = terminal
    if not valid(decision.text):
        raise ValueError("Use one printable decision of up to 2000 characters.")
    if not all(re.fullmatch("[a-z][a-z0-9-]*", key) for key in (decision.project, decision.topic)):
        raise ValueError("Use lowercase project and topic slugs.")
    note = f"decisions/{decision.project}/{decision.topic}.md"
    with replay.Client(binary, root, CHAIN) as client:
        found = existing(client, note)
        if found:
            return found

    # No session timeout running while the person considers the preview.
    counts["shown"] += 1
    response, text = review(note, decision.text, ask)
    counts[response] += 1
    if text is None:
        return "Skipped."

    with replay.Client(binary, root, CHAIN) as client:
        found = existing(client, note)
        if found:
            return found
        line = observation(text)
        there = client.already(VAULT, line)
        if there:
            return f"Already at {replay.place(there)}."
        # Create only. Even if the note appeared after the check, never append
        # to an existing decision or retry a refused or uncertain write.
        body = client.must("note_append", vault=VAULT, note=note, observations=[line],
                           title=f"{decision.project} {decision.topic}")
        place = verify(client, body, note, line)
        counts["saved"] += 1
        return f"Saved at {place}."


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", help="path to exograph")
    parser.add_argument("--enable", metavar="PROJECT")
    args = parser.parse_args()
    if REHEARSAL.project != args.enable:
        print("Juniper prompts are off.")
        return
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        sys.exit("Review needs an interactive terminal.")
    binary = replay.find_binary(args.binary)
    counts = Counter()
    print("Simulated Juniper handoff. This temporary memory disappears on exit.")
    with tempfile.TemporaryDirectory() as tmp:
        root = str(Path(tmp) / "memory")
        subprocess.run([binary, "init", "--root", root, "--name", "alice", "--no-clients"],
                       check=True, capture_output=True)
        try:
            print(offer(binary, root, counts, decision=REHEARSAL, enabled_project=args.enable, handoff=True))
        except (replay.Stop, replay.Incomplete, RuntimeError) as why:
            sys.exit(f"Stopped. The disposable memory will be discarded. {why}")
        finally:
            print(" ".join(f"{key}={counts[key]}" for key in
                           ("shown", "accepted", "annoying", "dismissed", "saved")))


if __name__ == "__main__":
    main()
