#!/usr/bin/env python3
"""Reads decision records, looks up an alternative and previews a draft.

    decision_record.py show  --root DIR --as ID [--for ID]... (--note PATH [--vault V] | --find WORDS)
                             [--json | --draft [--record N]]
    decision_record.py alternative --root DIR --as ID [--for ID]... --vault V --project DIR WORDS
    decision_record.py draft --root DIR --as ID [--for ID]... FILE
                             [--reason PART=WORDS]... [--said WHERE] [--on DATE] [--write]

`show` reads with `search`, `read` and `links`. `--draft` prints one record as a draft to
edit. `draft` checks FILE against the memory and prints the lines it would add, or what in
it is not supported and what to do instead. Both only read.

`alternative` reads the project for proposals and prints JSON. It exits 0 with
matches, 1 for a completed search with none and 2 for unavailable data.

A reason that no source gives is never taken from FILE. It is passed by the user, in
their own words, with `--reason` and where they said it with `--said`.

`--write` sends the lines. It is offered only for the one note of the invented scenario,
on a root that holds that scenario's mark, config and sources and nothing else, as
`run.py --seed` makes it, and that note as the scenario's assistants write it. Writing to a root of your own waits for a review of the
convention (issue #413): there `--write` is refused, and the preview still prints.

Python 3.9 or later, standard library only. CONVENTION.md has the convention.
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import alternative  # noqa: E402
import draft  # noqa: E402
import record  # noqa: E402
from run import not_the_scenario  # noqa: E402

MODEL = re.compile(r"[a-z0-9._-]+/[A-Za-z0-9._:-]+$")     # as the tool's schema has it


def show(client, args):
    asked, notes, held = args.find, [], []
    if asked:
        places, near = record.find(client, asked)
        notes = [record.read_note(client, vault, path) for vault, path in places]
        # Whatever the server called the match, whole or partial, each note it returned is looked at here.
        held = [(found, n) for found in notes for n in record.holding(found, asked)]
        if args.draft and len(held) == 1:
            print(record.dump(record.as_draft(*held[0])))
            return 0
        if args.draft and held:
            raise record.Stop("the words are in %d decision records. Name one: %s" % (len(held), "; ".join(
                "--vault %s --note %s --record %d" % (found["vault"], found["note"], n) for found, n in held)))
        if held:
            notes = list({id(found): found for found, _ in held}.values())
    else:
        vault = args.vault
        if vault is None:       # as `read` does: the one vault in reach that has the note
            vault = client.must("read", note=args.note, lines=[1, 1])["loc"]["vault"]
        notes = [record.read_note(client, vault, args.note)]
        if args.draft:
            print(record.dump(record.as_draft(notes[0], args.record or 1)))
            return 0
    if args.json:       # one document, whatever was found
        print(record.dump({"holds_the_words": bool(held) if asked else None, "notes": [
            dict(record.outline(found), vault=found["vault"], note=found["note"],
                 records_with_the_words=[n for other, n in held if other is found]) for found in notes]}))
        return 0 if held or not asked else 1
    if asked and not held:
        print("No decision record that %s reads holds all of those words." % " > ".join(client.chain))
        if not notes or args.draft:
            return 1
        print("The search came nearest in:\n")
    for n, found in enumerate(notes):
        numbers = [number for other, number in held if other is found]
        if numbers and len(found["records"]) > 1:
            print("%sThe words are in decision record %s of this note." % ("\n" if n else "", ", ".join(map(str, numbers))))
        print(("\n" if n else "") + record.render(found))
    return 0 if held or not asked else 1


def said_of(args):
    """The user's own input: what they said about which part, and where they said it."""
    out = []
    for given in args.reason:
        part, equals, words = given.partition("=")
        if not equals or not part or not words.strip():
            sys.exit("--reason takes PART=WORDS, for example --reason decision=\"Thursday suits support\"")
        out.append({"about": part, "text": words, "where": args.said, **({"date": args.on} if args.on else {})})
    if (args.said or args.on) and not out:
        sys.exit("--said and --on go with --reason")
    return out


def load(file):
    try:
        with open(file) as f:
            return json.load(f)
    except (OSError, ValueError) as why:
        raise record.Stop("%s is not a draft to read: %s" % (file, why)) from None


def preview(client, args, root, a_draft, why_not, approved):
    checked = draft.check(client, a_draft, said_of(args))
    print(draft.render(checked, record.Memory(client)))
    if checked["problems"]:
        return 1
    if not args.write:
        return 0
    if not client.may_write:
        print("\n--write was refused: it would not go to the invented scenario of this example (%s). Make its root "
              "with run.py --seed <new folder>. On a root of your own this example previews." % why_not)
        return 2
    if checked["unverified"]:
        print("\n--write was refused: this draft cites by day or page, which this example cannot look up. "
              "Cite the numbered message that says it.")
        return 2
    if checked["checksum"] != approved.get("checksum"):
        # The guard read the file, and the check read the note from the server: a write goes on only
        # if they are one revision, so that what is appended to is what was looked at.
        print("\n--write was refused: %s is not as it was when the root was checked. Run it again." % checked["note"])
        return 2
    done = draft.write(client, checked, args.model)
    print("\nWrote %d lines to %s %s:" % (len(done["written"]), done["vault"], done["note"]))
    for line in done["written"]:
        print("  line %d ^%s  %s" % (line["line"], line["line_id"], line["key"]))
    print("\n" + record.render(record.read_note(client, done["vault"], done["note"])))
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("show", "draft", "alternative"):
        command = commands.add_parser(name)
        command.add_argument("--root", required=True, help="the Exograph root")
        command.add_argument("--as", dest="actor", required=True, metavar="ID", help="who is calling, as `exograph serve --as`")
        command.add_argument("--for", dest="chain", action="append", default=[], metavar="ID",
                             help="who the caller acts for, in chain order")
        command.add_argument("--binary", help="default: $EXOGRAPH_BINARY, target/release/exograph, else the one on PATH")
    shown, drafted = commands.choices["show"], commands.choices["draft"]
    lookup = commands.choices["alternative"]
    lookup.add_argument("--vault", required=True, help="one vault ID")
    lookup.add_argument("--project", required=True, help="directory of the project's records within the vault")
    lookup.add_argument("words", help="words of the proposed option, including a former name")
    which = shown.add_mutually_exclusive_group(required=True)
    which.add_argument("--note", help="path of the note in its vault")
    which.add_argument("--find", metavar="WORDS", help="the decision records that hold every one of the words")
    shown.add_argument("--vault", help="default: the one vault in reach that has the note")
    how = shown.add_mutually_exclusive_group()
    how.add_argument("--json", action="store_true", help="one JSON document: the records without line numbers, ids and stamp dates")
    how.add_argument("--draft", action="store_true", help="one record as a draft to edit")
    shown.add_argument("--record", type=int, metavar="N", help="with --note and --draft: which record of the note")
    drafted.add_argument("file", metavar="FILE", help="the draft, as JSON")
    drafted.add_argument("--reason", action="append", default=[], metavar="PART=WORDS",
                         help="a reason in the user's own words: for the decision or an option, by its key, or in "
                              "place of a reason of the draft, by that reason's key (reason-1 is the first)")
    drafted.add_argument("--said", metavar="WHERE", help="where and when the user said it")
    drafted.add_argument("--on", metavar="DATE", help="the day they said it; default: today")
    drafted.add_argument("--write", action="store_true", help="write the lines; only to the scenario of run.py --seed")
    drafted.add_argument("--model", help="your model as provider/model, recorded as client-reported")
    args = parser.parse_args()
    root = os.path.abspath(args.root)
    if args.command == "alternative":
        try:
            with record.Client(record.find_binary(args.binary), root, args.chain + [args.actor]) as client:
                answer = alternative.lookup(client, args.vault, args.project, args.words)
        except (record.Stop, RuntimeError, OSError, ValueError, SystemExit):  # find_binary exits without a binary
            print(record.dump({"status": "unavailable"}))
            return 2
        print(record.dump(answer))
        return 0 if answer["matches"] else 1
    if args.command == "draft" and args.model and not (MODEL.match(args.model) and len(args.model) <= 200):
        parser.error("--model is provider/model, for example example/some-model")
    try:
        a_draft = load(args.file) if args.command == "draft" else None
        # A session is opened to write only when the write can reach nothing but the scenario's note.
        approved = {}
        why_not = not_the_scenario(root, a_draft if isinstance(a_draft, dict) else {}, seen=approved) \
            if args.command == "draft" and args.write else "no --write"
        with record.Client(record.find_binary(args.binary), root, args.chain + [args.actor],
                           may_write=why_not is None) as client:
            return show(client, args) if args.command == "show" else preview(client, args, root, a_draft, why_not, approved)
    except (record.Stop, RuntimeError) as why:      # RuntimeError: the server stopped answering
        print("STOPPED: %s" % why)
        return 1


if __name__ == "__main__":
    sys.exit(main())
