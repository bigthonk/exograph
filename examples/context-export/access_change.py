#!/usr/bin/env python3
"""Shows on a real server that a copy does not follow the memory it came from.

    python3 examples/context-export/access_change.py --binary target/release/exograph

Jonas makes a copy of the fixture's project note. Then he is taken out of the team, and
then the next action is corrected. The server stops answering him and gives Mira the new
action. The copy still says what it said, to whoever holds it. Ends in PASS; a few seconds,
no network, and the root is a temporary folder.
"""

import argparse
import contextlib
import hashlib
import io
import os
import re
import sys

import context_export as ce
import reader
from fixture_root import NOTE, fixture_root, sync
from tool_client import Session

DAY = "2026-12-01"
# As `note_append` writes a correction that is given no date of its own: it starts on its stamp's day.
CORRECTION = ("- [supersedes] Rehearse on the boat itself, not on the spare tablet [[Tern#^%s]] "
              "#stated (by:mira 2026-11-20) (unsourced - owner fiat, standup 2026-11-20)\n")
# A sharper wording of the objection to the decision, which replaces the objection alone,
# and a line that ends in a character Python calls white space and Rust does not.
REWORDED = ("- [supersedes] The network drops in the whole harbour, not only the outer part [[Tern#^%s]] "
            "#stated (by:mira 2026-11-21) (unsourced - owner fiat, trip report 2026-11-21)\n")
ODD_END = ("- [question] Does the spare tablet take the new case #stated (by:mira 2026-11-21) "
           "(unsourced - owner fiat, standup 2026-11-21) (2026-11-21)\x1f\n")


def command(binary, root, who, *more):
    """The command as a person runs it: its exit code and what it printed."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stderr(err):
        code = ce.main(["--root", root, "--as", who, "--binary", binary, "Tern", "--on", DAY,
                        "--copied", DAY, *more], stdin=io.StringIO(""), stdout=out)
    return code, out.getvalue() + err.getvalue()


def check(what, ok, detail=""):
    print("  %-4s %s" % ("ok" if ok else "FAIL", what))
    if not ok:
        sys.exit("FAIL: %s\n%s" % (what, detail))


def items(path, kind):
    with open(path, encoding="utf-8", newline="") as f:
        return reader.answer(reader.parse(f.read()), kind)["items"]


def actions(path):
    return [item["text"] for item in items(path, "Next action") if item["intact"]]


def line_id(note, start):
    """The id of the observation line of `note` that starts with `start`."""
    found = re.search(r"^- (%s.*)$" % re.escape(start), note, re.M)[1]
    return hashlib.sha256(found.encode()).hexdigest()[:12]


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", required=True)
    args = parser.parse_args()
    with fixture_root(args.binary) as root:
        copy = os.path.join(os.path.dirname(root), "jonas-context.md")

        print("1. Jonas, in team survey, previews a copy and approves that text")
        code, shown = command(args.binary, root, "person:jonas")
        digest = re.search(r"^Digest of the copy: (sha256:[0-9a-f]{64})$", shown, re.M)
        check("the preview writes nothing", code == 0 and digest and not os.path.exists(copy), shown)
        check("the preview says a copy cannot be taken back",
              "Exograph cannot change or take back a copy." in shown, shown)
        code, shown = command(args.binary, root, "person:jonas", "--out", copy, "--approve", digest[1])
        with open(copy, "rb") as f:
            first = f.read()
        check("the approved text is written", code == 0 and
              "sha256:" + hashlib.sha256(first).hexdigest() == digest[1], shown)
        before = actions(copy)
        check("its next action is the rehearsal on the spare tablet",
              len(before) == 1 and "Rehearse a full day offline on the spare tablet" in before[0], before)

        print("2. Jonas is taken out of the team; servers are started again")
        config = os.path.join(root, "exograph.toml")
        with open(config, encoding="utf-8") as f:
            text = f.read()
        alone = text.replace('[people.jonas]\nteams = ["survey"]\n', "[people.jonas]\n")
        check("the fixture's config has Jonas in the team", alone != text)
        with open(config, "w", encoding="utf-8") as f:
            f.write(alone)
        sync(args.binary, root)
        code, shown = command(args.binary, root, "person:jonas")
        check("the server answers him as if there were no such note",
              code == 2 and "person:jonas can read no note 'Tern'" in shown, shown)
        code, shown = command(args.binary, root, "person:jonas", "--out", copy + ".2", "--approve", digest[1])
        check("and his earlier approval writes nothing more",
              code == 2 and not os.path.exists(copy + ".2"), shown)
        with open(copy, "rb") as f:
            check("his copy is unchanged and still readable", f.read() == first and actions(copy) == before)

        print("3. Mira previews a copy of her own, and then corrects the next action in the note")
        code, shown = command(args.binary, root, "person:mira")
        mine = re.search(r"^Digest of the copy: (sha256:[0-9a-f]{64})$", shown, re.M)
        check("her preview is of her own text, not of his", code == 0 and mine and mine[1] != digest[1], shown)
        with open(os.path.join(root, NOTE), encoding="utf-8", newline="") as f:
            note = f.read()
        added = CORRECTION % line_id(note, "[supersedes] Rehearse a full day offline")
        with open(os.path.join(root, NOTE), "w", encoding="utf-8", newline="") as f:
            f.write(note.replace("\n## Relations", added + "\n## Relations"))
        sync(args.binary, root)
        latest = os.path.join(os.path.dirname(root), "mira-context.md")
        code, shown = command(args.binary, root, "person:mira", "--out", latest, "--approve", mine[1])
        check("her approval from before the correction writes nothing",
              code == 1 and "not what you approved" in shown and not os.path.exists(latest), shown)
        with Session(args.binary, root, ["--as", "person:mira"]) as session:
            ended = [line.end for line in ce.read_note(session, "Tern").lines
                     if "Rehearse a full day offline" in line.text]
        check("the server ends the replaced action on the day the correction was written",
              ended == ["2026-11-20"], ended)
        code, shown = command(args.binary, root, "person:mira")
        now = re.search(r"^Digest of the copy: (sha256:[0-9a-f]{64})$", shown, re.M)
        code, shown = command(args.binary, root, "person:mira", "--out", latest, "--approve", now[1])
        after = actions(latest) if code == 0 else []
        check("a copy made now has the corrected action",
              len(after) == 1 and "Rehearse on the boat itself" in after[0], shown)
        with open(copy, "rb") as f:
            check("the earlier copy still gives the action that was replaced",
                  f.read() == first and actions(copy) == before != after)

        print("4. Mira words the objection to the decision again, and asks a question that ends oddly")
        with open(os.path.join(root, NOTE), encoding="utf-8", newline="") as f:
            note = f.read()
        added = REWORDED % line_id(note, "[contradiction] The boat's network drops") + ODD_END
        with open(os.path.join(root, NOTE), "w", encoding="utf-8", newline="") as f:
            f.write(note.replace("\n## Relations", added + "\n## Relations"))
        sync(args.binary, root)
        reworded = os.path.join(os.path.dirname(root), "mira-reworded.md")
        code, shown = command(args.binary, root, "person:mira")
        now = re.search(r"^Digest of the copy: (sha256:[0-9a-f]{64})$", shown, re.M)
        check("the preview spells out the odd ending", code == 0 and now and "\\u{1f}" in shown, shown)
        code, shown = command(args.binary, root, "person:mira", "--out", reworded, "--approve", now[1])
        check("the copy is written", code == 0, shown)
        disputed = {item["text"].split(" #stated")[0]: " · ".join(item["cite"])
                    for item in items(reworded, "Disputed") if item["intact"]}
        decision = re.search(r"^- (\[decision\] Counts sync.*?) #stated", note, re.M)[1]
        again = "[supersedes] The network drops in the whole harbour, not only the outer part [[Tern#^%s]]" % (
            line_id(note, "[contradiction] The boat's network drops"))
        check("the decision is still disputed, by the new wording of the objection",
              sorted(disputed) == sorted([decision, again]) and "objected to at" in disputed[decision]
              and "replaces an objection to" in disputed[again], disputed)
        check("no decision reads as settled", items(reworded, "Decision") == [])
        with open(reworded, encoding="utf-8", newline="") as f:
            odd = [(item["kind"], item["intact"]) for item in reader.parse(f.read())["items"]
                   if item["text"].endswith("\x1f")]
        check("the server's id for the odd line is the id of the words copied, ending included",
              len(odd) == 1 and odd[0][1], odd)
    print("PASS")


if __name__ == "__main__":
    main()
