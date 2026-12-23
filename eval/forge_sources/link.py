"""The linker: records in a derived note what the imported sources show, once.

Python standard library only. A stage of the case names the lines to record after one
reading of the forge, each with the items it rests on. `link` writes them through
`note_append`, citing for each item the file that holds its wording as that reading had it.

`note_append` appends whatever it is given, so writing a stage twice would leave every
line twice. The linker therefore reads the note first and writes only the lines it does
not hold yet. A line is held when the note has one with the same category, text,
provenance, sources and date, whoever stamped it and on whatever day. `blind=True`
leaves that out; the evaluation uses it to show that the check for duplicates can fail.
"""

import json
import re

# Contract 4.2: (by:<name>[@<author id>] <date>). The last one on a line counts.
STAMP = re.compile(r" \(by:[a-z0-9][A-Za-z0-9-]*(?:@[0-9a-f]{8})? \d{4}(?:-\d{2}){0,2}\)")


def unstamped(line):
    """A note's line without its stamp, or None when it has none."""
    found = list(STAMP.finditer(line))
    return line[:found[-1].start()] + line[found[-1].end():] if found else None


def canonical(l, text, paths):
    """A planned line as `note_append` writes it (contract 4.2), without the stamp."""
    return "- [%s] %s #%s%s (%s)" % (l["category"], text, l["provenance"],
                                     "".join(" src:[[%s]]" % p for p in paths), l["date"])


def duplicates(note_text):
    """The lines a note holds more than once, stamps apart."""
    seen, twice = set(), []
    for line in note_text.split("\n"):
        key = unstamped(line)
        if key is not None and key in seen and key not in twice:
            twice.append(key)
        seen.add(key)
    return twice


def cut(value):
    """Does an answer say, anywhere in it, that something was cut from it (contract 3.2)?"""
    if isinstance(value, dict):
        return value.get("cut") is True or any(cut(v) for v in value.values())
    return isinstance(value, list) and any(cut(v) for v in value)


def held(body):
    """unstamped line -> its line id, for every observation line `read` typed."""
    text = body["text"].split("\n")
    return {unstamped(text[x["loc"]["lines"][0] - 1]): x["loc"]["line_id"] for x in body.get("lines") or []}


def link(server, case, stages, blind=False):
    """Records the lines of `stages`, a list of (stage, item -> source path), in order.
    Returns how many lines it wrote."""
    note, vault = case["note"], case["vault"]
    target = {"vault": vault, "note": note["path"]}
    ok, body, _ = server.call("read", dict(target, verbosity="detailed", max_lines=2000))
    if not ok and body.get("error", {}).get("code") != "not_found":
        # Only a note that is not there may be started. Anything else, and the lines that
        # are in it are not known, so writing would risk every one of them twice.
        raise RuntimeError("read of the note: %s" % json.dumps(body))
    if ok and (body["truncated"] or "lines" in body["loc"] or cut(body)):
        raise RuntimeError("the note did not come whole in one answer")
    checksum = body["loc"]["checksum"] if ok else None
    have = held(body) if ok and not blind else {}
    pointers, written = {}, 0
    for stage, paths in stages:
        for l in stage["lines"]:
            text = l["text"].replace("{replaces}", pointers.get(l.get("replaces"), ""))
            cited = ["sources/%s/%s" % (case["collection"], paths[item]) for item in l["sources"]]
            key = canonical(l, text, cited)
            if key in have:
                pointers[l["key"]] = "[[%s#^%s]]" % (note["title"], have[key])
                continue
            args = dict(target, observations=[{
                "category": l["category"], "text": text, "provenance": l["provenance"], "date": l["date"],
                "sources": [{"title": p} for p in cited]}])
            if checksum:
                args["expected_checksum"] = checksum
            else:
                args.update(title=note["title"], type=note["type"])
            ok, answer, _ = server.call("note_append", args)
            if not ok:
                raise RuntimeError("note_append: %s" % json.dumps(answer))
            checksum = answer["checksum"]
            pointers[l["key"]] = "[[%s#^%s]]" % (note["title"], answer["written"][0]["line_id"])
            if not blind:
                have[key] = answer["written"][0]["line_id"]     # the plan may hold the same line twice
            written += 1
    return written
