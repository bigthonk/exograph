#!/usr/bin/env python3
"""Reads a copy made by context_export.py, with nothing else: no server, no root, no MCP.

    python3 examples/context-export/reader.py examples/context-export/sample/tern.md
    python3 examples/context-export/reader.py <copy.md> "open question" --json

It stands in for the next tool. It answers from the items of one kind, says when the copy
itself tells that items of that kind were left out, and checks the words of every line
against its id, which is a hash of them (contract 4.4). That catches a line whose words
were changed and a copy that was cut short. It is no signature: labels and citations are
taken as written. Python standard library only, and nothing from the exporter.
"""

import argparse
import hashlib
import json
import re
import sys

HEAD = re.compile(
    r"# Context as of (?P<day>\d{4}-\d\d-\d\d)\n\n"
    r"Lines of (?P<note>`.*`), vault (?P<vault>`.*`), revision `(?P<checksum>sha256:[0-9a-f]{64})`, "
    r"copied word for word from an Exograph memory on (?P<copied>\d{4}-\d\d-\d\d) by (?P<by>`.*`)\. "
    r"Scope: (?P<scope>[^\n]*)\.\n\n")
ITEM = re.compile(r"- \*\*(?P<kind>[A-Za-z ]+)\*\* · L(?P<line>\d+) `#\^(?P<id>[0-9a-f]{12})` · (?P<cite>.*)")
TEXT = re.compile(r"  (`+) (.*) \1")
REPORT = re.compile(r"Left out: (?P<left>.*)\. Unresolved above: (?P<unresolved>\d+)\. Not copied: .*\.")
OVER = re.compile(r"(\d+) over the byte budget(?: \(([A-Za-z, ]+)\))?$")
# Kinds that do not say what a line is about: an item under one of them can be an action
# or a decision as well as anything else. A Correction replaced lines of more than one
# kind, or lines nobody stated.
ANY_CATEGORY = ("Correction", "Disputed", "Replacement unverified", "Needs review", "Unconfirmed")
UNSAFE = re.compile(r"(\d+) holding a line break \(([A-Za-z, ]+)\)")
THREAD = re.compile(r"(\d+) not tied to the chosen line")


class NotACopy(Exception):
    pass


def unquote(code):
    """The text of an inline code span as the exporter writes one."""
    fence = re.match(r"`+", code).group()
    inner = code[len(fence):-len(fence)]
    return inner[1:-1] if len(fence) > 1 else inner      # a name with a backtick in it is padded


def cite_parts(cite):
    """The cite at its ` · ` marks, those inside a code span left alone."""
    parts, start, at = [], 0, 0
    while at < len(cite):
        if cite[at] == "`":
            run = len(cite) - at - len(cite[at:].lstrip("`"))
            close = re.compile(r"(?<!`)`{%d}(?!`)" % run).search(cite, at + run)
            at = close.end() if close else len(cite)
        elif cite.startswith(" · ", at):
            parts.append(cite[start:at])
            start = at = at + 3
        else:
            at += 1
    return parts + [cite[start:]]


def parse(text):
    """The copy as a dict, or NotACopy. Lines end with a line feed and nothing else."""
    head = HEAD.match(text)
    if not head:
        raise NotACopy("this does not start as a copy made by context_export.py")
    copy = {key: head[key] for key in ("day", "checksum", "copied", "scope")}
    copy.update({key: unquote(head[key]) for key in ("note", "vault", "by")})
    rest = text[head.end():].split("\n")
    at = 1                                   # rest[0] is the warning, rest[1] is empty
    copy["warning"] = rest[0]
    copy["items"] = []
    while at + 2 < len(rest) and rest[at + 1].startswith("- **"):
        item, quoted = ITEM.fullmatch(rest[at + 1]), TEXT.fullmatch(rest[at + 2])
        if not item or not quoted:
            raise NotACopy("item %d is not as the exporter writes one" % (len(copy["items"]) + 1))
        words = quoted[2]
        copy["items"].append({
            "kind": item["kind"], "line": int(item["line"]), "line_id": item["id"],
            "cite": cite_parts(item["cite"]), "text": words,
            "intact": hashlib.sha256(words.encode()).hexdigest()[:12] == item["id"]})
        at += 2
    tail = rest[at + 1:]                     # an empty line, the report, and the last line feed
    report = REPORT.fullmatch(tail[1]) if len(tail) == 3 and tail[0] == tail[2] == "" else None
    if not report:
        raise NotACopy("the copy does not end with its report of what was left out")
    over = OVER.search(report["left"])
    copy["left_out"] = report["left"]
    copy["unresolved"] = int(report["unresolved"])
    copy["over_budget"] = [k.strip() for k in (over[2] or "").split(",") if k.strip()] if over else None
    unsafe = UNSAFE.search(report["left"])
    copy["line_breaks"] = [k.strip() for k in unsafe[2].split(",")] if unsafe else []
    outside = THREAD.search(report["left"])
    copy["outside_scope"] = int(outside[1]) if outside else 0
    return copy


def shown(text):
    """`text` for a terminal: what it would obey or not draw is spelled out."""
    return "".join(ch if ch.isprintable() or ch == "\n" else "\\u{%x}" % ord(ch) for ch in text)


def answer(copy, kind):
    """The items of one kind, with those the copy calls corrected ones of that kind, and
    whether the copy left none of them out. It may have when items of that kind were left
    out, or items of a kind that does not say what they are about. Items of such a kind
    that are in the copy are named, since one of them can be of the kind asked for."""
    kinds = (kind.lower(), "corrected " + kind.lower())
    wanted = [item for item in copy["items"] if item["kind"].lower() in kinds]
    altered = [item for item in copy["items"] if not item["intact"]]
    left = (copy["over_budget"] or []) + copy["line_breaks"]
    over = copy["over_budget"] is None or any(k.lower() in kinds for k in copy["over_budget"])
    breaks = any(k.lower() in kinds for k in copy["line_breaks"])
    unsettled = sorted({k for k in left if k in ANY_CATEGORY and k.lower() not in kinds})
    here = sorted({item["kind"] for item in copy["items"]})
    return {"kind": kind, "as_of": copy["day"], "copied": copy["copied"],
            "note": copy["note"], "vault": copy["vault"], "checksum": copy["checksum"],
            "items": wanted, "kinds": here,
            "of_any_kind_here": [k for k in here if k in ANY_CATEGORY and k.lower() not in kinds],
            "complete": not (over or breaks or unsettled or altered or copy["outside_scope"]),
            "left_out_for_space": over, "left_out_for_line_breaks": breaks,
            "of_any_kind_left_out": unsettled, "outside_scope": copy["outside_scope"],
            "altered_lines": [item["line"] for item in altered]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("copy", help="a file written by context_export.py")
    parser.add_argument("kind", nargs="?", default="Next action",
                        help='the kind of item to read; default "Next action"')
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        with open(args.copy, encoding="utf-8", newline="") as f:
            found = answer(parse(f.read()), args.kind)
    except UnicodeDecodeError:
        print("reader: the copy is not UTF-8 text, or was cut inside a character", file=sys.stderr)
        return 2
    except NotACopy as error:
        print("reader: %s" % error, file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(found, indent=2, sort_keys=True))
    else:
        print(shown("%s, as of %s, in a copy made on %s of %s (vault %s, %s)"
                    % (args.kind, found["as_of"], found["copied"], found["note"], found["vault"],
                       found["checksum"])))
        for item in found["items"]:
            print(shown("  %s: L%d #^%s  %s" % (item["kind"], item["line"], item["line_id"], item["text"])))
            print(shown("    %s%s" % (" · ".join(item["cite"]),
                                      "" if item["intact"] else " · THE WORDS DO NOT MATCH THE ID")))
        if not found["items"]:
            print("  none in this copy, which holds: %s" % (", ".join(found["kinds"]) or "nothing"))
        if found["left_out_for_space"] or found["left_out_for_line_breaks"]:
            print("  The copy says items of this kind were left out, for space or because they "
                  "hold a line break. This is not all of them.")
        if found["of_any_kind_here"]:
            print("  In this copy under a kind that does not say what a line is about: %s. "
                  "One of them can be of this kind." % ", ".join(found["of_any_kind_here"]))
        if found["of_any_kind_left_out"]:
            print("  Left out of this copy under such a kind: %s. One of them can be of this kind. "
                  "This may not be all of them." % ", ".join(found["of_any_kind_left_out"]))
        if found["outside_scope"]:
            print("  The copy covers one line and what is tied to it. %d other lines of the note "
                  "were not looked at." % found["outside_scope"])
        if found["altered_lines"]:
            print("  Lines %s were changed after the copy was made. Do not act on it."
                  % ", ".join(str(n) for n in found["altered_lines"]))
    return 0 if found["complete"] and found["items"] else 1


if __name__ == "__main__":
    sys.exit(main())
