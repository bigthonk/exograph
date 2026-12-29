#!/usr/bin/env python3
"""The answer of current_answer.py in at most so many bytes, with a reference to what was left out.

    python3 examples/current-answer/bounded_answer.py --max-bytes 4000 --replay "support rota" --on 2026-12-10

It takes every option of current_answer.py, asks the same question and prints compact JSON. It
works on the finished answer: the state is settled before anything is left out. README.md says what
is always shown. A command of its own, because the resolver's installer pins the bytes of
current_answer.py. Python standard library only.
"""

import argparse
import contextlib
import hashlib
import io
import json
import re
import sys

import current_answer

LEAST = 256   # bytes: any refusal fits in them
LISTS = ("current", "upcoming", "unconfirmed", "undated", "previous")
REFUSED = 3   # exit code: nothing of the answer is shown
REFERENCE = r"(previous|leads)/([0-9]{1,3})/([0-9]{1,6})/([0-9a-f]{16})"


class Refused(Exception):
    """Why nothing is shown, as the JSON to print."""

    def __init__(self, error, **more):
        super().__init__(error)
        self.body = {"error": error, **more}


def dumps(value):
    """JSON on one line. What a terminal could act on is escaped, which JSON allows in any text."""
    return current_answer.printable(json.dumps(value, ensure_ascii=False, separators=(",", ":"))) + "\n"


def size(value):
    return len(dumps(value).encode())


def confirmed(line):
    """Whether it was stated, or endorsed by a human: the client lists no other endorsement."""
    return line["provenance"] == "stated" or bool(line["endorsed_by"])


class Ties:
    """Which lines are shown together, so that no one tells less than it does in the whole answer:

    - a line and what it contradicts;
    - a planned change and what withdrew it before its first day;
    - a line and what replaced it, if it holds all the same, or if that is an open question.
    """

    def __init__(self, answer):
        self.previous = {x["id"] for x in answer["previous"]}
        # Every line that took effect. A replacement withdrawn before its first day did not, nor one without a date.
        self.begun = {x["id"]: x for name in ("current", "unconfirmed", "previous") for x in answer[name]
                      if x["from"] and x.get("ended", {}).get("how") != "withdrawn"}
        self.to = {}
        for x in [x for name in LISTS for x in answer[name]]:
            others = x["replaced_by"]
            if x["id"] in self.previous and x["ended"]["how"] == "withdrawn":
                # Those that began before its first day. A correction from that day or later withdrew nothing.
                others = [y["id"] for y in self.after(x) if confirmed(y) and y["from"] < x["from"]]
            elif x["id"] in self.previous and not self.unsettled(x):
                others = []
            for at in x["contradicts"] + others:
                self.to.setdefault(x["id"], set()).add(at)
                self.to.setdefault(at, set()).add(x["id"])

    def after(self, line):
        """The replacements of a line that took effect."""
        return [self.begun[at] for at in line["replaced_by"] if at in self.begun]

    def unsettled(self, line):
        """Whether a line was replaced, and nobody confirmed a replacement or any of what replaced that."""
        after = self.after(line)
        for other in after:   # grows as it goes
            after += [x for x in self.after(other) if x not in after]
        return bool(after) and not any(map(confirmed, after))

    def along(self, ids):
        """The previous lines among `ids`, and all that go with any of `ids`."""
        found, todo = set(), list(ids)
        while todo:
            at = todo.pop()
            if at not in found:
                found.add(at)
                todo += self.to.get(at, ())
        return found & self.previous


def essential(answer, ties):
    """The ids of the previous lines that are always shown:

    - a line that was replaced, with nobody to confirm that: one side of an open question;
    - if nothing is known to hold, the last line of each history: what held, or was said, last;
    - and what goes with these or with a line of the other lists.
    """
    return ties.along([x["id"] for name in LISTS[:-1] for x in answer[name]] + [
        x["id"] for x in answer["previous"] if ties.unsettled(x)
        or answer["state"] in ("previous", "unknown") and not ties.begun.keys() & set(x["replaced_by"])])


class Part:
    """One answer, of the question or of one of several projects, and how much of it is shown."""

    def __init__(self, answer, number, digest, project=None):
        self.answer, self.number, self.digest, self.project = answer, number, digest, project
        ties, places = Ties(answer), {x["id"]: n for n, x in enumerate(answer["previous"])}
        taken = essential(answer, ties)
        # What can be left out, in the order it is shown if there is room: by its places in the
        # answer, together with what goes with it. Earlier lines go from the latest first day back.
        self.rest = {"previous": [], "leads": [[n] for n in range(len(answer["leads"]))]}
        for x in reversed(answer["previous"]):
            if x["id"] not in taken:
                new = ties.along([x["id"]]) - taken
                taken |= new
                self.rest["previous"].append(sorted(places[at] for at in new))
        self.shown = {"previous": 0, "leads": 0}

    def lines(self, name, start, end=None):
        """The items of a list from one step of `rest` to another, in the order of the answer."""
        return [self.answer[name][n] for n in sorted(sum(self.rest[name][start:end], []))]

    def omitted(self, name, shown):
        """How many of a list are left out after the first steps, and the reference that gives them."""
        left = self.lines(name, shown)
        if not left:
            return {}
        objections = sum(bool(x.get("contradicts")) for x in left)
        return {name: {"count": len(left), **({"contradictions": objections} if objections else {}),
                       "expand": "%s/%d/%d/%s" % (name, self.number, shown, self.digest)}}

    def short(self):
        out, omitted = dict(self.answer), {}
        for name, shown in self.shown.items():
            left = set(sum(self.rest[name][shown:], []))
            out[name] = [x for n, x in enumerate(self.answer[name]) if n not in left]
            omitted.update(self.omitted(name, shown))
        return {**out, **({"omitted": omitted} if omitted else {})}


def parts_of(answer):
    """The answer, and that of each project if several have the name. A reference names one of these
    by its number, and holds a digest of the whole."""
    digest = hashlib.sha256(dumps(answer).encode()).hexdigest()[:16]
    return [Part(answer, 0, digest)] + [
        Part(x["answer"], n, digest, {k: x[k] for k in ("vault", "note")}) for n, x in enumerate(answer.get("projects", []), 1)]


def most(count, fits):
    """The largest number up to `count` that fits, if 0 does. Each more takes more bytes."""
    low = 0
    while low < count:
        middle = (low + count + 1) // 2
        low, count = (middle, count) if fits(middle) else (low, middle - 1)
    return low


def bounded(answer, limit):
    """`answer` as it is if it fits in `limit` bytes. Else without some earlier lines and leads, each
    counted under `omitted`. No line is shortened, none is shown without those that go with it, and no
    other line is left out: if the rest does not fit, nothing is shown."""
    top, *projects = parts = parts_of(answer)

    def assembled():
        out = top.short()
        return {**out, "projects": [{**p.project, "answer": p.short()} for p in projects]} if "projects" in out else out

    needs = size(assembled())
    if needs > limit:
        raise Refused("budget_too_small", max_bytes=limit, needs_bytes=needs)
    for part in parts:
        # Where the record settles nothing, leads are all there is to go on.
        for name in ("leads", "previous") if part.answer["state"] == "unknown" else ("previous", "leads"):
            def fits(count):
                part.shown[name] = count
                return size(assembled()) <= limit
            part.shown[name] = most(len(part.rest[name]), fits)
    return assembled()


def expanded(answer, reference, limit):
    """What `reference` stands for, from the same answer asked for again, as much as fits. The state
    is that of the whole question: a page of history is no answer."""
    name, number, start, digest = re.fullmatch(REFERENCE, reference).groups()
    parts, number, start = parts_of(answer), int(number), int(start)
    if digest != parts[0].digest or number >= len(parts) or start >= len(parts[number].rest[name]):
        raise Refused("answer_changed")
    part = parts[number]

    def page(count):
        omitted = part.omitted(name, start + count)
        return {"expands": reference, **{k: answer[k] for k in ("state", "reason", "on")},
                **({"project": part.project} if part.project else {}),
                name: part.lines(name, start, start + count), **({"omitted": omitted} if omitted else {})}

    if size(page(1)) > limit:
        raise Refused("budget_too_small", max_bytes=limit, needs_bytes=size(page(1)))
    return page(most(len(part.rest[name]) - start, lambda count: size(page(count)) <= limit))


def budget(text):
    if int(text) < LEAST:
        raise argparse.ArgumentTypeError("at least %d bytes are needed, to say why nothing is shown" % LEAST)
    return int(text)


def reference(text):
    if not re.fullmatch(REFERENCE, text):
        raise argparse.ArgumentTypeError("give a reference as an answer has it under `omitted`: %r" % text)
    return text


def ask(args):
    """The answer that current_answer.py prints with these arguments. If it ends with an error, so does this."""
    printed, before = io.StringIO(), sys.argv
    sys.argv = [before[0], "--json", *args]
    try:
        with contextlib.redirect_stdout(printed):
            current_answer.main()
    finally:
        sys.argv = before
    return json.loads(printed.getvalue())


def main():
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n")[0], allow_abbrev=False,
        usage="%(prog)s --max-bytes N [--expand REFERENCE] <the arguments of current_answer.py>",
        epilog="Exit code %d: nothing is shown, and the JSON says why. "
               "The other arguments are in the help of current_answer.py." % REFUSED)
    parser.add_argument("--max-bytes", type=budget, required=True, metavar="N",
                        help="print at most N bytes of UTF-8, the line break at the end included")
    parser.add_argument("--expand", type=reference, metavar="REFERENCE",
                        help="ask the same question again and print what an answer left out under this reference")
    given = sys.argv[1:]
    own = given.index("--") if "--" in given else len(given)   # after it all are words of the question
    args, others = parser.parse_known_args(given[:own])
    answer = ask(others + given[own:])
    try:
        out = expanded(answer, args.expand, args.max_bytes) if args.expand else bounded(answer, args.max_bytes)
    except Refused as why:
        out = why.body
    sys.stdout.buffer.write(dumps(out).encode())
    sys.stdout.flush()
    if "error" in out:
        sys.exit(REFUSED)


if __name__ == "__main__":
    main()
