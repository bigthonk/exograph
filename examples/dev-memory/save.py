#!/usr/bin/env python3
"""Writes one approved preview of check.py, and nothing else.

    python3 examples/dev-memory/save.py <code from the preview> <<< '{"note": ...}'

Run it only after the person said save to that preview. It checks the same proposal again and
writes it over the same connection, to the memory the opt-in names. The code stands for the
lines, the author and that very memory: if any of them is not what the preview showed, it
refuses. The assistant's own connection to a server has no part in it."""
import sys

from check import check, opened, token
from memory import Session, Stop, place, shown


def write(memory, config, args, code):
    """Appends the lines, or stops when they are not the ones the preview showed."""
    if args is None:
        raise Stop("There is nothing new to save.")
    if token(config, args) != code:
        raise Stop("This is not what the preview showed: the proposal, the note, the indexed commit or the "
                   "memory is another. Check it again and show the new preview.")
    try:
        ok, body = memory.call("note_append", **args)
    except Stop:
        sys.exit("It is not known whether this was saved. Look at %s in %s before you try again."
                 % (args["note"], args["vault"]))
    if not ok:
        raise Stop("note_append: %s" % body["error"]["message"])
    return body


def read_back(memory, vault, body):
    """The lines as the memory has them now, each with its place."""
    ids = [w["line_id"] for w in body["written"]]
    try:
        note = memory.note(vault, body["note"])
    except Stop:
        note = None
    lines = [line for line in note["lines"] if line["loc"]["line_id"] in ids] if note else []
    if {line["loc"]["line_id"] for line in lines} != set(ids):
        return "Saved to %s / %s, but it could not be read back. Look at the note." % (vault, body["note"])
    return "\n".join(["Saved, and read back:"] + ["  %s\n    %s" % (place(l["loc"]), l["text"]) for l in lines])


def main():
    try:
        options, config, vault, proposal = opened(__doc__, "code")
        with Session(config, [config["person"], config["agent"]]) as memory:
            body = write(memory, config, check(memory, proposal, vault)[0], options.code)
            print(shown(read_back(memory, vault, body)))
    except Stop as why:
        sys.exit("Not saved. %s" % shown(str(why)))


if __name__ == "__main__":
    main()
