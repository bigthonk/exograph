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
REFUSED = 3   # exit code: nothing of the answer is shown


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


def essential(answer):
    """The ids of the previous lines without which the answer would tell less than it does:

    - a line that is, or may be, over only because of a line nobody confirmed: one side of an open question;
    - if nothing is known to hold, the last line of each history: what held, or was said, last. A
      replacement withdrawn before its first day never held, so the line before it is a last one too;
    - a line that replaced a shown one, which holds all the same, and a planned change that a
      shown line withdrew;
    - a line that a shown one contradicts, or that contradicts a shown one, and so on from there.
    """
    previous = {x["id"]: x for x in answer["previous"]}
    shown = {x["id"]: x for name in ("current", "upcoming", "unconfirmed", "undated") for x in answer[name]}
    doubtful = {x["id"] for name in ("unconfirmed", "undated") for x in answer[name]}
    begun = doubtful | {x["id"] for x in answer["current"] + answer["previous"]
                        if x.get("ended", {}).get("how") != "withdrawn"}
    kept = {x["id"] for x in previous.values()
            if x["ended"]["how"] == "unconfirmed replacement" or doubtful & set(x["replaced_by"])
            or answer["state"] in ("previous", "unknown") and not begun & set(x["replaced_by"])}
    shown.update((x, previous[x]) for x in kept)
    kept |= {at for x in shown.values() for at in x["replaced_by"] if at in previous}
    kept |= {x["id"] for x in previous.values() if x["ended"]["how"] == "withdrawn" and shown.keys() & set(x["replaced_by"])}
    shown.update((x, previous[x]) for x in kept)
    sides = {}   # a contradiction ties two lines, whichever of them says so
    for x in (*shown.values(), *previous.values()):
        for at in x["contradicts"]:
            sides.setdefault(x["id"], set()).add(at)
            sides.setdefault(at, set()).add(x["id"])
    todo = list(shown)
    while todo:
        new = {x for x in sides.get(todo.pop(), ()) if x in previous} - kept
        kept |= new
        todo += new
    return kept


class Part:
    """One answer, of the question or of one of several projects, and how much of it is shown."""

    def __init__(self, answer, project=None):
        self.answer, self.project = answer, project
        kept, previous = essential(answer), answer["previous"]
        # What can be left out, by its place in the answer: earlier lines, the latest first, and leads.
        self.rest = {"previous": [n for n in reversed(range(len(previous))) if previous[n]["id"] not in kept],
                     "leads": list(range(len(answer["leads"])))}
        self.shown = {"previous": 0, "leads": 0}
        self.digest = hashlib.sha256(dumps(answer).encode()).hexdigest()[:16]

    def omitted(self, name, shown):
        """How many of a list are left out after the first `shown`, and the reference that gives them."""
        left = [self.answer[name][n] for n in self.rest[name][shown:]]
        if not left:
            return {}
        objections = sum(bool(x.get("contradicts")) for x in left)
        return {name: {"count": len(left), **({"contradictions": objections} if objections else {}),
                       "expand": "%s/%d/%s" % (name, shown, self.digest)}}

    def short(self):
        out, omitted = dict(self.answer), {}
        for name, shown in self.shown.items():
            left = set(self.rest[name][shown:])
            out[name] = [x for n, x in enumerate(self.answer[name]) if n not in left]
            omitted.update(self.omitted(name, shown))
        return {**out, **({"omitted": omitted} if omitted else {})}


def parts_of(answer):
    return [Part(answer)] + [Part(x["answer"], {k: x[k] for k in ("vault", "note")}) for x in answer.get("projects", [])]


def most(count, fits):
    """The largest number up to `count` that fits, if 0 does. Each more takes more bytes."""
    low = 0
    while low < count:
        middle = (low + count + 1) // 2
        low, count = (middle, count) if fits(middle) else (low, middle - 1)
    return low


def bounded(answer, limit):
    """`answer` as it is if it fits in `limit` bytes. Else without some earlier lines and leads, each
    counted under `omitted`. No line is shortened, and no other line is left out: if the rest
    does not fit, nothing is shown."""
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
    name, start, digest = re.fullmatch(r"(previous|leads)/([0-9]{1,6})/([0-9a-f]{16})", reference).groups()
    part = next((p for p in parts_of(answer) if p.digest == digest), None)
    if part is None or int(start) >= len(part.rest[name]):
        raise Refused("answer_changed")
    start, places = int(start), part.rest[name][int(start):]

    def page(count):
        omitted = part.omitted(name, start + count)
        return {"expands": reference, **{k: answer[k] for k in ("state", "reason", "on")},
                **({"project": part.project} if part.project else {}),
                name: [part.answer[name][n] for n in sorted(places[:count])],
                **({"omitted": omitted} if omitted else {})}

    if size(page(1)) > limit:
        raise Refused("budget_too_small", max_bytes=limit, needs_bytes=size(page(1)))
    return page(most(len(places), lambda count: size(page(count)) <= limit))


def budget(text):
    if int(text) < LEAST:
        raise argparse.ArgumentTypeError("at least %d bytes are needed, to say why nothing is shown" % LEAST)
    return int(text)


def reference(text):
    if not re.fullmatch(r"(previous|leads)/[0-9]{1,6}/[0-9a-f]{16}", text):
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
