#!/usr/bin/env python3
"""Writes one approved preview of check.py, and nothing else.

    python3 examples/dev-memory/save.py <code from the preview> <<< '{"note": ...}'

Run it only after the person said save to that preview. It checks the same proposal again and
writes it over the same connection, to the memory the opt-in names. The code stands for the
lines, the author and that very memory: if any of them is not what the preview showed, it
refuses. The assistant's own connection to a server has no part in it."""
from contextlib import contextmanager
import os
import secrets
import sys
import tempfile

from check import check, opened, token, which
from memory import Session, Stop, place, shown


@contextmanager
def pinned(config):
    """The opt-in with a root that leads to the directory opened here and to no other, and
    which directory that is.

    The server makes its root absolute when it starts and opens every file by path, so a
    working directory would not hold it. Its root is a link of our own instead, by way of an
    empty directory with a random name, made inside the open one: <memory>/<random>/..
    Another directory put at <memory> has no such name in it. The link then leads nowhere, and
    the server can neither open nor create anything through it.

    One gap is left, some milliseconds long. The server goes through the link at each step of a
    write, for the last time to find its write log. The log entry and the note then go to the
    plain path it got."""
    path = os.path.realpath(config["root"])
    try:
        held = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        raise Stop("The memory at root cannot be read.") from None
    try:
        name = ".save-" + secrets.token_hex(16)
        try:
            os.mkdir(name, 0o700, dir_fd=held)
        except OSError:
            raise Stop("The memory at root cannot be written to.") from None
        try:
            with tempfile.TemporaryDirectory(prefix="exograph-save-") as own:
                root = os.path.join(own, "memory")
                os.symlink(os.path.join(path, name, os.pardir), root)
                yield dict(config, root=root), which(path, os.fstat(held))
        finally:
            os.rmdir(name, dir_fd=held)
    finally:
        os.close(held)


def write(memory, config, args, code, directory):
    """Appends the lines, or stops when they are not the ones the preview showed."""
    if args is None:
        raise Stop("There is nothing new to save.")
    if token(config, args, directory) != code:
        raise Stop("This is not what the preview showed: the proposal, the note, the indexed commit or the "
                   "memory is another. Check it again and show the new preview.")
    try:
        ok, body = memory.call("note_append", **args)
    except Stop:
        sys.exit("It is not known whether this was saved. Look at %s in %s before you try again."
                 % (args["note"], args["vault"]))
    there = os.path.exists(config["root"])      # the pinned link still leads to the memory
    if not ok:
        raise Stop("note_append: %s" % body["error"]["message"] if there else
                   "The directory at root was replaced while this waited. Check it again and show the new preview.")
    if not there:
        sys.exit("The directory at root was replaced during the save. The lines may be in the old one or in the "
                 "one there now: look at %s in %s in both." % (args["note"], args["vault"]))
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
        with pinned(config) as (config, directory), Session(config, [config["person"], config["agent"]]) as memory:
            body = write(memory, config, check(memory, proposal, vault)[0], options.code, directory)
            print(shown(read_back(memory, vault, body)))
    except Stop as why:
        sys.exit("Not saved. %s" % shown(str(why)))


if __name__ == "__main__":
    main()
