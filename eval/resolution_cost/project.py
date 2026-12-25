#!/usr/bin/env python3
"""A short form of the current-answer JSON: what a reader needs to answer, and a count of the rest.

    python3 examples/current-answer/current_answer.py ... --json | python3 eval/resolution_cost/project.py

It works on the JSON alone, after the client has settled the state, and calls nothing. README.md
says what it may leave out. The rule is that it never cuts a list: a line is in, or its whole
class is counted under `omitted`. It never drops a line that holds or that keeps a question open.
"""
import json
import sys

LISTS = ("current", "unconfirmed", "undated", "upcoming", "previous")


def same(answer):
    """The same data. `dumps` writes it on one line and `current_answer.py` over many."""
    return answer


def pertinent(answer):
    """The previous lines that a reader still needs, in the order given.

    - a line that only an unconfirmed one replaced: it is one side of the open question;
    - a line that a shown one contradicts: without it nobody can tell what is objected to;
    - when nothing holds, the last lines of each history: they are the answer to "what was it".
      A replacement that is still to come does not make a line less than the last.
    """
    started = {x["id"] for name in ("current", "unconfirmed", "previous") for x in answer[name]}
    kept = {x["id"] for x in answer["previous"] if x["ended"]["how"] == "unconfirmed replacement"
            or answer["state"] in ("previous", "unknown") and not started & set(x["replaced_by"])}
    shown = [x for name in LISTS[:-1] for x in answer[name]] + [x for x in answer["previous"] if x["id"] in kept]
    while shown:   # what a kept line contradicts is kept, and can contradict another
        objected = set(shown.pop()["contradicts"]) - kept
        shown += [x for x in answer["previous"] if x["id"] in objected]
        kept |= objected
    return [x for x in answer["previous"] if x["id"] in kept]


def without_settled_history(answer):
    kept = pertinent(answer)
    return omit(answer, "previous", kept)


def without_leads(answer):
    """Leads are matches that are no answer. Where the state is unknown they are all there is
    to go on, so they stay."""
    return omit(answer, "leads", answer["leads"] if answer["state"] == "unknown" else [])


def omit(answer, name, kept):
    left_out = len(answer[name]) - len(kept)
    omitted = {**answer.get("omitted", {}), **({name: left_out} if left_out else {})}
    return {**answer, name: kept, **({"omitted": omitted} if omitted else {})}


def fewer_fields(answer):
    """Each line with its exact text, place, writer, dates and evidence. Empty fields go, and what
    the id or the text of the line says too. Two things go that nothing else here says: the
    checksums of the source files and of the leads."""
    out = {k: v for k, v in answer.items() if v or k in ("state", "on")}
    for name in LISTS:
        if name in out:
            out[name] = [short(x) for x in out[name]]
    if "leads" in out:
        out["leads"] = [place(x) for x in out["leads"]]
    return out


def place(loc):
    out = "%s:%s" % (loc["vault"], loc["note"])
    if "line_id" in loc:
        out += "#^" + loc["line_id"]
    return out + (" line %d" % loc["lines"][0] if "lines" in loc else "")


def short(line):
    sources = [{"target": x["target"], **({"at": x["at"]} if x["at"] else {}),
                **({"file": "%(vault)s:%(note)s" % x["file"]} if x["file"] else {"resolved": x["resolved"]})}
               for x in line["sources"]]
    out = {"id": line["id"], "line": line["line"], "checksum": line["checksum"], "quote": line["quote"],
           "provenance": line["provenance"], "by": line["by"],
           "from": line["from"], "to": line["to"], "sources": sources, "anchors": line["anchors"],
           "contradicts": line["contradicts"], "endorsed_by": line["endorsed_by"],
           "copies": [x["line"] for x in line["copies"]], "ended": line.get("ended")}
    kept = {k: v for k, v in out.items() if v}
    if not line["has_source"]:   # said also when it is so: an unsupported line must not look like any other
        kept["has_source"] = False
    return kept


# What each step takes away, in order. `run.py` measures the bytes of each and checks the
# answer after it.
STAGES = (("indentation", same),
          ("settled history", without_settled_history),
          ("leads", without_leads),
          ("fields", fewer_fields))


def staged(answer):
    """(name, answer) after each step."""
    for name, step in STAGES:
        answer = step(answer)
        yield name, answer


def project(answer):
    if "projects" in answer:   # several notes have one name, and each has an answer of its own
        return {**fewer_fields({k: v for k, v in answer.items() if k != "projects"}), "projects": [
            {**x, "answer": project(x["answer"])} for x in answer["projects"]]}
    for _, answer in staged(answer):
        pass
    return answer


def dumps(answer):
    return json.dumps(answer, ensure_ascii=False, separators=(",", ":"))


if __name__ == "__main__":
    print(dumps(project(json.load(sys.stdin))))
