#!/usr/bin/env python3
"""Writes one approved preview of check.py, and nothing else.

    python3 examples/dev-memory/save.py <code from the preview> <<< '{"note": ...}'

Run it only after the person said save to that preview. It checks the same proposal again and
writes it to the memory the opt-in names, over a second connection that is shown the cited
sources and nothing else. The code stands for the proposal, its lines, the versions of its
sources, the author and that very memory: if any of them is not what the preview showed, it
refuses. The assistant's own connection to a server has no part in it."""
from contextlib import contextmanager
import os
import re
import secrets
import sys
import tempfile

from check import check, opened, stored, token, which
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


def approved(memory, config, vault, proposal, code, directory):
    """The write the preview showed and the versions of its sources, or a stop."""
    args, lines, _, versions = check(memory, proposal, vault)
    if args is None:
        raise Stop("\n".join(["There is nothing new to save."] + lines))
    if token(config, proposal, args, versions, directory) != code:
        raise Stop("This is not what the preview showed: the proposal, a source, the note, the indexed commit or "
                   "the memory is another. Check it again and show the new preview.")
    return args, versions


def write(memory, config, args, versions):
    """Appends the lines over a connection that was shown the cited sources and nothing else, since
    the server keeps beside a line all that its connection was shown."""
    for path, checksum in sorted(versions.items()):
        note = memory.note(args["vault"], path)
        if note is None or note["checksum"] != checksum:
            raise Stop("%s changed since the preview. Check it again and show the new preview." % path)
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


def as_approved(line, sent, agent):
    """Whether a stored line is the one the preview showed, with the id and the day filled in."""
    stamp = re.search(r"\(by:%s@[0-9a-f]{8} (\d{4}-\d\d-\d\d)\)" % re.escape(agent.split(":")[1]), line)
    return stamp is not None and line == stored(sent, stamp.group(0), stamp.group(1))


def read_back(memory, args, body, agent):
    """The lines as the memory has them now, each with its place."""
    there = [(w["line"], w["line_id"]) for w in body["written"]]      # the same words twice have one id
    try:
        note = memory.note(args["vault"], body["note"])
    except Stop:
        note = None
    found = {(line["loc"]["lines"][0], line["loc"]["line_id"]): line for line in note["lines"]} if note else {}
    if not set(there) <= set(found):
        return "Saved to %s / %s, but it could not be read back. Look at the note." % (args["vault"], body["note"])
    lines, sent = [found[w] for w in there], args["observations"]
    same = len(lines) == len(sent) and all(as_approved(line["text"], o, agent) for line, o in zip(lines, sent))
    return "\n".join(["Saved, and read back:" if same else
                      "Saved, but not word for word what the preview showed. Show the person what is there now:"]
                     + ["  %s\n    %s" % (place(l["loc"]), l["text"]) for l in lines])


def not_replaced(body):
    """A word on each line that was to replace another and found it changed: both may stand now."""
    return ["Line %d of the note replaced nothing: the older line it names changed meanwhile and may still stand. Tell the "
            "person, and look at both." % u["line"] for u in body.get("unresolved") or []]


def main():
    try:
        options, config, vault, proposal = opened(__doc__, "code")
        chain = [config["person"], config["agent"]]
        with pinned(config) as (config, directory):
            with Session(config, chain) as memory:
                args, versions = approved(memory, config, vault, proposal, options.code, directory)
            with Session(config, chain) as memory:
                body = write(memory, config, args, versions)
                print(shown("\n".join(not_replaced(body) + [read_back(memory, args, body, config["agent"])])))
    except Stop as why:
        sys.exit("Not saved. %s" % shown(str(why)))


if __name__ == "__main__":
    main()
