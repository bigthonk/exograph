"""The questions of cases.json, and an answer put in the same words."""

import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
RESPONSES = os.path.join(HERE, "responses.json")
LISTS = ("current", "previous", "upcoming", "unconfirmed", "undated")


def load_cases():
    with open(os.path.join(HERE, "cases.json"), encoding="utf-8") as f:
        return json.load(f)


def summary(answer, document):
    """The state and reason of an answer, and its lines by their names in cases.json."""
    names = {place: name for name, place in document["lines"].items()}
    out = {"state": answer["state"]}
    if answer["reason"]:
        out["reason"] = answer["reason"]
    for name in LISTS:
        if answer[name]:
            out[name] = {names[receipt["id"]] for receipt in answer[name]}
    if "projects" in answer:
        out["projects"] = {"%(vault)s:%(note)s" % p: summary(p["answer"], document)
                           for p in answer["projects"]}
    return out


def receipts(answer):
    """Every line an answer lists, those of its projects included."""
    for name in LISTS:
        yield from answer[name]
    for project in answer.get("projects", []):
        yield from receipts(project["answer"])


def wrong(answer, case, document):
    """What is wrong with the answer to a case: its state, its lines or their citations."""
    out = []
    if summary(answer, document) != expected(case["expect"]):
        out.append("got %s" % summary(answer, document))
    names = {place: name for name, place in document["lines"].items()}
    parts = ["%(vault)s:%(note)s" % p for p in answer.get("projects", [])]
    out += ["the project %s is listed more than once" % x for x in sorted(set(parts)) if parts.count(x) > 1]
    for part in [answer] + [p["answer"] for p in answer.get("projects", [])]:
        ids = [receipt["id"] for name in LISTS for receipt in part[name]]
        out += ["%s is listed more than once" % names[x] for x in sorted(set(ids)) if ids.count(x) > 1]
    for receipt in receipts(answer):
        name = names[receipt["id"]]
        cited = [{"target": x["target"], "at": x["at"],
                  "file": x["file"] and "%(vault)s:%(note)s" % x["file"]} for x in receipt["sources"]]
        if cited != document["cites"].get(name, []):
            out.append("%s cites %s" % (name, cited))
    return out


def expected(expect):
    out = {k: set(v) if k in LISTS else v for k, v in expect.items()}
    if "projects" in out:
        out["projects"] = {name: expected(e) for name, e in out["projects"].items()}
    return out
