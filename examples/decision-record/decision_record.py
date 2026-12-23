#!/usr/bin/env python3
"""Shows the decision records of a note, and previews a draft of one.

    decision_record.py show  --root DIR --as ID [--for ID]... (--note PATH [--vault V] | --find WORDS)
                             [--json | --draft [--record N]]
    decision_record.py draft --root DIR --as ID [--for ID]... FILE
                             [--reason PART=WORDS]... [--said WHERE] [--on DATE] [--write]

`show` reads with `search`, `read` and `links`. `--draft` prints one record as a draft to
edit. `draft` checks FILE against the memory and prints the lines it would add, or what in
it is not supported and what to do instead. Both only read.

A reason that no source gives is never taken from FILE. It is passed by the user, in
their own words, with `--reason` and where they said it with `--said`.

`--write` sends the lines. It is offered only on a root that `run.py --seed` made, which
holds invented people and sources: writing to a root of your own waits for a review of the
convention (issue #413). On any other root it is refused, and the preview still prints.

Python 3.9 or later, standard library only. CONVENTION.md has the convention.
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import draft  # noqa: E402
import record  # noqa: E402
from run import MARKER  # noqa: E402


def show(client, args):
    if args.find:
        places = record.find(client, args.find)
        if not places:
            print("No [decision] line that %s reads holds those words." % " > ".join(client.chain))
            return 1
    else:
        vault = args.vault
        if vault is None:       # as `read` does: the one vault in reach that has the note
            vault = client.must("read", note=args.note, lines=[1, 1])["loc"]["vault"]
        places = [(vault, args.note)]
    for n, (vault, path) in enumerate(places):
        found = record.read_note(client, vault, path)
        if args.draft:
            print(record.dump(record.as_draft(found, args.record)))
            return 0
        print(("\n" if n else "") + (record.dump(record.outline(found)) if args.json else record.render(found)))
    return 0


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


def preview(client, args, root):
    with open(args.file) as f:
        a_draft = json.load(f)
    checked = draft.check(client, a_draft, said_of(args))
    print(draft.render(checked, record.Memory(client)))
    if checked["problems"]:
        return 1
    if not args.write:
        return 0
    if not client.may_write:
        print("\n--write was refused: %s was not made by run.py --seed. For now this example writes only to its "
              "own invented scenario; on your root it previews." % root)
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
    for name in ("show", "draft"):
        command = commands.add_parser(name)
        command.add_argument("--root", required=True, help="the Exograph root")
        command.add_argument("--as", dest="actor", required=True, metavar="ID", help="who is calling, as `exograph serve --as`")
        command.add_argument("--for", dest="chain", action="append", default=[], metavar="ID",
                             help="who the caller acts for, in chain order")
        command.add_argument("--binary", help="default: $EXOGRAPH_BINARY, target/release/exograph, else the one on PATH")
    shown, drafted = commands.choices["show"], commands.choices["draft"]
    which = shown.add_mutually_exclusive_group(required=True)
    which.add_argument("--note", help="path of the note in its vault")
    which.add_argument("--find", metavar="WORDS", help="every note with a [decision] line that holds the words")
    shown.add_argument("--vault", help="default: the one vault in reach that has the note")
    how = shown.add_mutually_exclusive_group()
    how.add_argument("--json", action="store_true", help="the records without line numbers, ids and stamp dates")
    how.add_argument("--draft", action="store_true", help="one record as a draft to edit")
    shown.add_argument("--record", type=int, default=1, metavar="N", help="with --draft: which record of the note")
    drafted.add_argument("file", metavar="FILE", help="the draft, as JSON")
    drafted.add_argument("--reason", action="append", default=[], metavar="PART=WORDS",
                         help="a reason in the user's own words, for the decision or an option by its key")
    drafted.add_argument("--said", metavar="WHERE", help="where and when the user said it")
    drafted.add_argument("--on", metavar="DATE", help="the day they said it; default: today")
    drafted.add_argument("--write", action="store_true", help="write the lines; only on a root made by run.py --seed")
    drafted.add_argument("--model", help="your model as provider/model, recorded as client-reported")
    args = parser.parse_args()
    root = os.path.abspath(args.root)
    may_write = args.command == "draft" and args.write and os.path.isfile(os.path.join(root, MARKER))
    try:
        with record.Client(record.find_binary(args.binary), root, args.chain + [args.actor], may_write=may_write) as client:
            return show(client, args) if args.command == "show" else preview(client, args, root)
    except (record.Stop, RuntimeError) as why:      # RuntimeError: the server stopped answering
        print("STOPPED: %s" % why)
        return 1


if __name__ == "__main__":
    sys.exit(main())
