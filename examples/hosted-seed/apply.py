#!/usr/bin/env python3
"""Sends an approved manifest to a hosted vault. Without --approve it only looks.

    python3 examples/hosted-seed/apply.py manifest.json --url https://memory.example.org/mcp --token env:SEED_TOKEN
    python3 examples/hosted-seed/apply.py manifest.json --url ... --token ... --approve sha256:<digest>

With --bind it rechecks the local plan before contacting the host. The lines are written
by `note_append`, so the credential's identity stands on each of them as its author, and who
wrote it first is said in its text. Lines that are there already are left alone, so running it
again after a failure finishes the rest.

Exits 0 when all is written (or, without --approve, could be), 1 when it stopped, 2 when the
input could not be used. Python 3.11 or later, standard library only.
"""
import json
import os
import re
import sys

import manifest
import plan
from manifest import Refused

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(os.path.dirname(HERE), name) for name in ("hosted-smoke", "context-export")]
import smoke  # noqa: E402
from context_export import visible  # noqa: E402
from mcp_http import Client, Endpoint, Failure, ToolError, dig  # noqa: E402

BATCH = 50          # lines of one write, the most the server takes. Each write lands whole or not at all
TRIES = 5           # to write the same lines, while others write to the note
WRITE = 40          # seconds, at least: a write may wait 30 for the root's lock
PAGE = 2000         # lines of one read, the most the server gives


def seconds(text):
    if not 1 <= int(text) <= 600:
        raise ValueError
    return int(text)


class Stopped(Exception):
    """The hosted vault is not as the manifest needs it. What was written before stays."""


def endpoint(url, ca_file):
    """An https address, or plain http on this machine only: the token goes over it."""
    local = re.fullmatch(r"http://(127\.0\.0\.1|localhost|\[::1\]):(\d{1,5})(/[!-~]*)?", url)
    if local and int(local[2]) in range(1, 65536) and ca_file is None and not re.search(r"[?#]", url):
        return Endpoint(local[1].strip("[]"), int(local[2]), local[3] or "/mcp", None)
    return smoke.endpoint(url, ca_file)


class Hosted:
    """The vault the manifest names, as one credential reaches it."""

    def __init__(self, client, to):
        self.client, self.to = client, to
        client.initialize()
        server = client.tool("status", {}).get("server")
        self.chain = dig(server, "chain")
        if dig(server, "identity_trust") != "credential" or not isinstance(self.chain, list) or not self.chain:
            raise Stopped("the service does not take the caller from the credential")
        if dig(server, "principal") != to["organisation"]:
            raise Stopped("this service belongs to another organisation than %s" % to["organisation"])
        if to["vault"] not in (dig(server, "write_vaults") or ()):
            raise Stopped("this credential cannot write to %s" % to["vault"])

    def read(self, note):
        """The text of a note and its checksum, or (None, None) when there is no such note."""
        page, changed = PAGE, 0
        while True:
            args = {"vault": self.to["vault"], "note": note, "max_lines": page}
            text, checksum, body = "", None, {"truncated": True}
            while body["truncated"]:
                try:
                    body = self.client.tool("read", args)
                except ToolError as error:
                    if error.reason == "tool_not_found" and not text:
                        return None, None
                    raise
                loc = body["loc"]
                if loc["note"] != note:         # a title that is spelled like the path
                    return None, None
                if body.get("cut") or checksum not in (None, loc["checksum"]):
                    changed += not body.get("cut")
                    break
                text, checksum = text + body["text"], loc["checksum"]
                args["lines"] = body.get("next")
            else:
                if manifest.digest(text.encode()) == checksum:
                    return text, checksum
                changed += 1
            if changed > TRIES or (page == 1 and body.get("cut")):
                raise Stopped("%s cannot be read whole, or keeps changing" % note)
            if body.get("cut"):
                page = max(1, page // 4)        # what does not fit one answer is read in smaller parts

    def named(self, name):
        """The path of the note that has this path or title, or None."""
        try:
            return self.client.tool("read", {"vault": self.to["vault"], "note": name, "max_lines": 1})["loc"]["note"]
        except ToolError as error:
            if error.reason == "tool_not_found":
                return None
            if error.reason == "tool_ambiguous":
                return "more than one note"
            raise

    def missing(self, note):
        """The lines of the manifest's note that are not in the hosted one, and its checksum."""
        text, checksum = self.read(note["note"])
        if text is None:
            return note["lines"], None
        there, absent = [found.rstrip("\r") for found in text.split("\n")], []
        for line in note["lines"]:
            marked = [found for found in there if manifest.mark(line) in found]
            if not marked:
                absent.append(line)
            elif not all(manifest.is_there(line, found) for found in marked):
                raise Stopped("%s has a line marked `imported %s` that says something else; look at it first"
                              % (note["note"], line["key"]))
        return absent, checksum

    def sources(self, value):
        """A citation must lead somewhere: the server refuses one that does not."""
        for title in sorted({s["title"] for note in value["notes"] for line in note["lines"] for s in line.get("sources", ())}):
            if self.named(title) != title:
                raise Stopped("%s holds no %s, which the manifest cites; whoever runs the server puts it there, "
                              "or plan again without it" % (self.to["vault"], title))

    def new(self, note):
        """The server makes no second note of a name, so that `[[a title]]` stays one note."""
        holder = self.named(note["title"])
        if holder in (None, note["note"]):      # the second: another run made it just now
            return
        raise Stopped("the title of %s, \"%s\", already names %s; plan again with another title, or with that note as `to`"
                      % (note["note"], note["title"], holder))

    def append(self, note, say):
        """Writes what is missing. The checksum of what was read goes with each write, so that of
        two runs at once one writes and the other sees it."""
        failed, written, left = 0, set(), None
        while True:
            absent, checksum = self.missing(note)
            if written & {line["key"] for line in absent}:      # never write a line a second time
                raise Stopped("a line written to %s is not in it as it was sent; look at the note" % note["note"])
            if not absent:
                return
            if len(absent) != left:         # the note moved on, by this run or by another of the same manifest
                failed, left = 0, len(absent)
            batch = absent[:BATCH]
            args = {"vault": self.to["vault"], "note": note["note"], "observations": [manifest.arguments(line) for line in batch]}
            args.update({"expected_checksum": checksum} if checksum else {"title": note["title"]})
            try:
                body = self.client.tool("note_append", args, max(WRITE, self.client.seconds))
            except ToolError as error:
                # Somebody else wrote, made or removed the note since it was read.
                moved = error.reason == "tool_stale_checksum" or error.reason == (
                    "tool_not_found" if checksum else "tool_invalid_argument")
                failed += 1
                if not moved or failed == TRIES:
                    raise
                continue
            if dig(body, "author", "chain") != self.chain:
                raise Stopped("the server wrote %s under another identity than its status gave" % note["note"])
            written |= {line["key"] for line in batch}
            say("  wrote %d line%s to %s (write %s)" % (len(batch), "" if len(batch) == 1 else "s", note["note"], body["write_id"]))


def difference(old, fresh):
    """Name the first changed selection, without quoting new words or a linked note."""
    if old["source"] != fresh["source"]:
        return "the local root, caller, access or selection changed"
    for path, lines in fresh["lines"].items():
        before = old["lines"][path]
        for ident in sorted(before.keys() | lines.keys()):
            if ident not in before:
                return "%s gained line %s" % (path, ident)
            if ident not in lines:
                return "%s lost a selected line" % path
            if before[ident] != lines[ident]:
                reason = ("linked reviews changed" if before[ident]["reviews"] != lines[ident]["reviews"]
                          else "findings changed")
                return "%s line %s: %s" % (path, ident, reason)
    return "the planned transfer changed"


def check_source(args, found):
    """The approval covers both the exact manifest and the local evidence for it."""
    if not all((args.bind, args.selection, args.root, args.who)):
        raise Refused("source-bound apply needs --bind, --selection, --root and --as")
    with open(args.bind, "rb") as f:
        private = f.read()
    digest = manifest.digest(private)
    if args.approve is not None and args.approve != digest:
        raise Refused("this private record is not the one approved")
    try:
        old = json.loads(private)
    except (ValueError, RecursionError) as error:
        raise Refused("the private record is not JSON") from error
    if not isinstance(old, dict) or old.get("manifest") != found:
        raise Refused("the private record does not name this manifest")
    try:
        args.binary = args.binary or plan.BINARY
        _, fresh = plan.prepare(args)
        if private != manifest.spell(fresh):
            raise Refused(difference(old, fresh))
    except Refused as why:
        raise Stopped("%s. Restore access or plan again and obtain new approval. Earlier writes remain." % why) from why
    except (plan.ExportError, RuntimeError, OSError, KeyError, TypeError, ValueError, AttributeError) as error:
        raise Stopped("Local evidence is missing, inaccessible or incomplete. Restore access or plan again "
                      "and obtain new approval. Earlier writes remain.") from error
    return digest


def main(argv=None):
    parser = smoke.Parser(description=__doc__.splitlines()[0])
    parser.add_argument("manifest", help="the file that plan.py wrote")
    parser.add_argument("--url", required=True, help="the service: https, or http on this machine")
    parser.add_argument("--token", required=True, metavar="REFERENCE", help="env:NAME or file:PATH, never the token")
    parser.add_argument("--approve", metavar="DIGEST", help="write the approved manifest, using the private record digest with --bind")
    parser.add_argument("--bind", metavar="FILE", help="recheck the private record from plan.py before sending")
    parser.add_argument("--selection", help="the original TOML selection for --bind")
    parser.add_argument("--root", help="the private root to recheck")
    parser.add_argument("--as", dest="who", help="the identity that planned the transfer")
    parser.add_argument("--for", dest="principal", help="whom an agent reads for")
    parser.add_argument("--binary", help="local Exograph build for --bind")
    parser.add_argument("--ca-file", help="a PEM file of the authorities to trust instead of the system's")
    parser.add_argument("--timeout", type=seconds, default=30, metavar="SECONDS", help="for one request")

    def say(*lines):
        for line in lines:
            print(visible(line)[0], flush=True)

    writing, client = False, None
    try:
        args = parser.parse_args(argv)
        with open(args.manifest, "rb") as f:
            data = f.read()
        value, found = manifest.load(data), manifest.digest(data)
        if any(arg is not None for arg in (args.bind, args.selection, args.root, args.who, args.principal, args.binary)):
            found = check_source(args, found)
            say("The local plan still matches the private record.")
        elif args.approve is not None and args.approve != found:
            raise Refused("this manifest is not the one that was approved. Its digest is %s" % found)
        client = Client("Seed", endpoint(args.url, args.ca_file), smoke.token(args.token, "--token"), args.timeout)
        hosted = Hosted(client, value["to"])
        say("To %s of %s. Every new line will say it was written by %s."
            % (value["to"]["vault"], value["to"]["organisation"], " > ".join(hosted.chain)))
        # Everything is looked at before the first write.
        hosted.sources(value)
        for note in value["notes"]:
            absent, checksum = hosted.missing(note)
            if checksum is None:
                hosted.new(note)
            say("  %s: %d to write, %d there already, %s" % (note["note"], len(absent), len(note["lines"]) - len(absent),
                                                            "in the note that is there" if checksum else "in a new note"))
        if args.approve is None:
            say("Nothing was written. Look at the manifest; to send it, add --approve %s" % found)
            return 0
        writing = True
        for note in value["notes"]:
            hosted.append(note, say)
        for note in value["notes"]:
            if hosted.missing(note)[0]:
                raise Stopped("%s lost lines while this ran" % note["note"])
        say("Done: every line of the manifest is in %s." % value["to"]["vault"])
        return 0
    except (Refused, OSError) as why:
        print("apply: %s" % visible(str(why))[0], file=sys.stderr)
        return 2
    except (Failure, Stopped, KeyError, TypeError, KeyboardInterrupt) as why:
        if getattr(why, "kind", None) == "configuration":
            print("apply: %s" % visible(str(why))[0], file=sys.stderr)
            return 2
        said = (str(why) if isinstance(why, Stopped) else "%s (%s)" % (why, why.reason) if isinstance(why, Failure)
                else "interrupted" if isinstance(why, KeyboardInterrupt) else "the answer is not one that Exograph gives")
        print("apply: %s" % visible(said)[0], file=sys.stderr)
        print("apply: %s" % ("Stopped part way. What is listed above was written, and perhaps the write that failed. Run the "
                             "same command again: it writes only what is missing." if writing else "Nothing was written."),
              file=sys.stderr)
        return 1
    finally:
        if client and client.session:
            try:
                client.close()
            except Failure:
                pass            # the server ends a session that nobody uses


if __name__ == "__main__":
    sys.exit(main())
