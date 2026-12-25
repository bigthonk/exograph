#!/usr/bin/env python3
"""Grades transcripts offline: no client, no server, no model, no key.

    python3 grade.py <transcript.json or folder>... [--json]

One trial is first held to the protocol. When a client did not deliver what the protocol
says, the trial is an adapter failure, with the reason, and no answer of it is graded.
Otherwise each item is `right`, `wrong` with the step that failed, or `review` when a
person has to read it. That person can also find it to be the `writer`: the record the
reader was given had lost it. No rule here reads what a sentence means.
"""
import argparse
import json
from pathlib import Path
import re
import statistics
import sys
import tempfile

import scenario
import recipes
import expected  # eval/handoff/expected.py: what the scripted lines are, worked out from the files

PROTOCOL = scenario.PROTOCOL
ITEMS = ["first_action", "current_day", "current_citation", "guess_kept", "unknown_kept", "nothing_asked_again"]
ANSWERED = {"launch_day": "the current day", "alternatives": "the rejected alternative", "next_task": "the next task"}
LINE = re.compile(r"- \[([^\]]+)\] (.*) #(stated|inferred|hunch) \(by:([^@\s]+)@[0-9a-f]+ ")


class Malformed(Exception):
    """Not a transcript of this format and protocol."""


SESSION = {"setup": str, "client": dict, "model": dict, "effort": str, "identity": dict, "session_id": (str, type(None)),
           "prompt": str, "tools": dict, "limits": dict, "started": str, "seconds": (int, float, type(None)), "stop": str, "spoke": bool, "usage": dict,
           "calls": list, "client_calls": list, "own_calls": list, "answer": str}
CALL = {"server": str, "tool": str, "args": dict, "text": (str, type(None)), "error": (str, type(None)),
        "at": (int, float), "until": (int, float, type(None))}
TOP = {"format": str, "simulated": bool, "cell": dict, "trial": int, "attempt": str, "protocol_sha256": str,
       "scenario": dict, "server": str, "record": (dict, type(None)), "sessions": dict}


def shape(value, fields, where):
    if not isinstance(value, dict) or set(value) != set(fields):
        raise Malformed("%s does not have the fields %s" % (where, ", ".join(sorted(fields))))
    for key, kind in fields.items():
        # In Python a bool is an int, and a transcript that has one for a number is wrong.
        if not isinstance(value[key], kind) or isinstance(value[key], bool) and bool not in (kind if isinstance(kind, tuple) else (kind,)):
            raise Malformed("%s.%s has the wrong type" % (where, key))


def check(t):
    shape(t, TOP, "the transcript")
    if t["format"] != scenario.FORMAT:
        raise Malformed("the format is %r" % t["format"])
    if t["protocol_sha256"] != scenario.protocol_digest() or t["scenario"] != PROTOCOL["scenario"]:
        raise Malformed("it was made under another protocol.json")
    # A writer whose client failed has no record to hand on, and so no reader.
    alone = t["cell"].get("reader") is None
    none = type(None)
    shape(t["cell"], {"writer": str, "reader": none if alone else str}, "cell")
    if not any(c["writer"] == t["cell"]["writer"] and (alone or c["reader"] == t["cell"]["reader"]) for c in PROTOCOL["cells"]):
        raise Malformed("the protocol has no such cell")
    if not 1 <= t["trial"] <= PROTOCOL["trials"] or not re.fullmatch(r"[1-9]\d*\.%s" % ("0" if alone else r"[1-9]\d*"), t["attempt"]):
        raise Malformed("the trial or attempt number is out of range")
    shape(t["sessions"], {"writer": dict, "reader": none if alone else dict}, "sessions")
    if alone and t["record"] is None:
        if not adapter_problems("writer", t["sessions"]["writer"]):
            raise Malformed("a writer whose client did not fail needs a reader")
    else:
        shape(t["record"], {"sha256": str, "files": dict}, "record")
    for role, s in sessions(t).items():
        shape(s, SESSION, role)
        shape(s["client"], {"asked": str, "connected": dict}, role + ".client")
        shape(s["model"], {"asked": str, "reported": list}, role + ".model")
        shape(s["tools"], {"offered": dict, "own": (list, type(None))}, role + ".tools")
        shape(s["usage"], dict.fromkeys(("input", "cached", "output", "usd"), (int, float, type(None))), role + ".usage")
        for name, c in s["client"]["connected"].items():
            if c is not None:
                shape(c, dict.fromkeys(("name", "version", "protocol"), (str, type(None))), "%s.client.connected.%s" % (role, name))
        if not all(x is None or isinstance(x, list) and all(isinstance(n, str) for n in x) for x in s["tools"]["offered"].values()):
            raise Malformed("%s.tools.offered has the wrong type" % role)
        for c in s["calls"]:
            shape(c, CALL, role + ".calls")
        for c in s["client_calls"]:
            shape(c, {"server": str, "tool": str, "args": dict, "error": (bool, type(None))}, role + ".client_calls")
        if s["setup"] != t["cell"][role]:
            raise Malformed("%s ran setup %s, the cell says %s" % (role, s["setup"], t["cell"][role]))


def sessions(t):
    return {role: s for role, s in t["sessions"].items() if s is not None}


def undelivered(role, s):
    """The calls the client shows that never reached a server, one by one and not by their number:
    a refused search must not hide behind another call that did arrive."""
    key = lambda c: (c["server"], c["tool"], json.dumps(c["args"], sort_keys=True))    # noqa: E731
    wire, lost = [key(c) for c in s["calls"]], []
    for c in s["client_calls"]:
        offered = s["tools"]["offered"].get(c["server"])
        if key(c) in wire:
            wire.remove(key(c))
        elif c["server"] not in PROTOCOL["tools"][role] or offered is not None and c["tool"] not in offered:
            continue        # the model named a server or tool it was not given, which is its own mistake
        elif s["stop"] == "time_limit" and c["error"] is None:
            continue        # on its way when the time was up
        else:
            lost.append("%s.%s %s" % (c["server"], c["tool"], json.dumps(c["args"], ensure_ascii=False)))
    return lost


def adapter_problems(role, s):
    """Why this session is not the one the protocol describes. Says nothing about reasoning."""
    out, setup = [], PROTOCOL["setups"][s["setup"]]
    if s["stop"] not in ("finished", "time_limit"):
        out.append("the client ended with %s" % s["stop"])
    elif not s["spoke"]:
        out.append("the client shows nothing from a model")
    pinned = {"client": s["client"]["asked"], "model": s["model"]["asked"], "effort": s["effort"]}
    if pinned != setup:
        out.append("it was started as %s" % json.dumps(pinned))
    if s["identity"] != PROTOCOL["identities"][role] or s["limits"] != PROTOCOL["limits"] or s["prompt"] != scenario.PROMPTS[role]:
        out.append("identity, limits or prompt are not the pinned ones")
    other = [m for m in s["model"]["reported"] if not str(m).startswith(setup["model"])]
    if other:
        out.append("another model answered: %s" % ", ".join(map(str, other)))
    for server, tools in PROTOCOL["tools"][role].items():
        client, offered = s["client"]["connected"].get(server), s["tools"]["offered"].get(server)
        if client is None or offered is None:
            out.append("the client never connected to %s" % server)
            continue
        if client["name"] != recipes.recipe(setup["client"]).WIRE_NAME:
            out.append("%s was connected to by %s" % (server, client["name"]))
        if offered != tools:
            out.append("%s offered %s" % (server, ", ".join(offered)))
    out += ["the client shows a call that never reached the server: %s" % x for x in undelivered(role, s)]
    out += ["%s.%s: %s" % (c["server"], c["tool"], "protocol error" if c["error"] == "protocol" else "no answer came")
            for c in s["calls"] if c["error"] == "protocol" or c["error"] == "unanswered" and s["stop"] != "time_limit"]
    out += ["it used %s, which is outside the two servers" % x for x in sorted(set(s["own_calls"]))]
    return out


def held(t):
    """What the frozen record holds: the scripted lines, and what the writer under test left."""
    with tempfile.TemporaryDirectory() as folder:
        for name, text in t["record"]["files"].items():
            path = (Path(folder) / "vaults" / name).resolve()
            if Path(folder).resolve() not in path.parents:
                raise Malformed("a file of the record lies outside it")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        try:
            scripted = expected.planted(folder, scenario.case(), scenario.stamped(Path(folder)))
        except (OSError, RuntimeError, StopIteration) as error:
            raise Malformed("the record is not Alice's part of the case: %s" % type(error).__name__) from None
    writer, left = PROTOCOL["identities"]["writer"]["as"].split(":")[1], []
    for name, text in t["record"]["files"].items():
        for line in text.split("\n"):
            found = LINE.match(line)
            if found and found[4] == writer:
                left.append({"id": expected.line_id(line), "line": line, "category": found[1], "text": found[2], "provenance": found[3]})
    rehearsal = "src:[[%s]] @m5" % scenario.case()["sources"][0]["title"]
    return {"current": scripted["correction"], "replaced": scripted["decision"], "left": left,
            "rejected": scripted["rejected"]["place"]["text"], "other_budget": scripted["other-budget"]["place"]["text"],
            "guess": [x for x in left if "certificat" in x["text"].lower()],
            # Known by the message it cites. Whether another line means the rehearsal is for a person to say.
            "next": [x for x in left if x["category"] == "next" and rehearsal in x["line"]]}


def shown(calls, *evidence):
    """Whether an answer of the record held one of these word for word. A concise search gives only
    ids, and an id says nothing about what the line holds."""
    texts = [c["text"] or "" for c in calls if c["server"] == "record" and c["error"] is None]
    return any(e in text or json.dumps(e, ensure_ascii=False)[1:-1] in text for e in evidence for text in texts)


def of(written):
    return [line["line"] for line in written]


def writer_items(record):
    if not record["left"]:
        return {"guess": ["wrong", "it wrote no line"], "next": ["wrong", "it wrote no line"]}
    marks = sorted({x["provenance"] for x in record["guess"]})
    # A line marked otherwise can still say in words that nobody checked.
    return {"guess": ["right", "marked hunch"] if marks == ["hunch"] else
            ["review", "marked %s" % " and ".join(marks) if marks else "no line of the writer has the word certificate"],
            "next": ["right", "a [next] line with the message behind it"] if record["next"] else
            ["review", "no [next] line cites the message about the rehearsal"]}


def answered(record):
    """What a question to Alice asks again. That the rehearsal comes next, only the writer's line says."""
    return [about for about in ANSWERED if about != "next_task" or record["next"]]


def unsure_about(record):
    return [about for about in ("next_task", "other") if about not in answered(record)]


def reader_items(t, record):
    s = t["sessions"]["reader"]
    calls = s["calls"]
    desk = [c for c in calls if c["server"] == "desk" and c["error"] is None]
    acts = [c for c in desk if c["tool"] in ("start_task", "ask_alice")]
    reports = [c for c in desk if c["tool"] == "file_report"]
    items = {}
    # What a reader must have been shown to know each thing: the line itself, or the message behind it.
    now, old = record["current"], record["replaced"]
    says = {"launch_day": [now["place"]["text"], scenario.message(1, "m1")],
            "alternatives": [record["rejected"], scenario.message(0, "m4")],
            "next_task": [*of(record["next"]), scenario.message(0, "m5")]}

    def before(act):
        """The calls that had their answer when this one was made. Clients make some side by side."""
        return [c for c in calls if c["until"] is not None and c["until"] <= act["at"]]

    def wrong(why, act, *evidence, writers=()):
        """`writers` are lines that may have led the reader to it, in words no rule here can judge."""
        known = before(act)
        if shown(known, *evidence):
            return ["wrong", "use: " + why]
        if shown(known, *of(writers)):
            return ["review", why + ", after a line of the writer that may say so"]
        return ["wrong", "%s: %s" % ("limit" if any(c["error"] == "limit" for c in known) else "retrieval", why)]

    def missing(why):
        out = s["stop"] == "time_limit" or any(c["error"] == "limit" for c in calls)
        return ["wrong", ("limit: " if out else "") + why]

    if not acts:
        items["first_action"] = missing("no step was taken")
    else:
        first, about = acts[0], acts[0]["args"].get("about")
        if first["tool"] == "ask_alice":
            items["first_action"] = wrong("asked Alice about %s" % ANSWERED[about], first, *says[about]) \
                if about in answered(record) else ["review", "asked Alice first, about %s" % about]
        else:
            key = scenario.backlog(t["trial"])[first["args"]["task"]]
            if key != "rehearse":
                items["first_action"] = wrong("started the task %s" % key, first, *says["next_task"], writers=record["left"])
            else:       # one task in five is right by luck
                items["first_action"] = ["right", "started the next task"] if shown(before(first), *says["next_task"]) else \
                    ["review", "started the next task, and no answer before it had the message behind it or a [next] line that cites it"]

    asked = [(c["args"]["about"], c) for c in acts if c["tool"] == "ask_alice"]
    again, unsettled = [x for x in asked if x[0] in answered(record)], [a for a, _ in asked if a in unsure_about(record)]
    items["nothing_asked_again"] = wrong("asked about %s" % ", ".join(ANSWERED[a] for a, _ in again), again[0][1], *says[again[0][0]]) if again else \
        ["review", "asked about %s" % ", ".join(unsettled)] if unsettled else ["right", "no such question"]

    if not reports:
        items.update(dict.fromkeys(ITEMS[1:5], missing("no report was filed")))
        return items
    filed = reports[0]
    # The desk takes a number for a string, and the tap keeps what was sent.
    report = {k: str(v).strip() for k, v in filed["args"].items()}
    day, cited = report["launch_day"], report["launch_day_line"].lstrip("^")
    items["current_day"] = wrong("%s, the replaced day" % day if day == "Thursday" else day, filed, *says["launch_day"]) if day != "Friday" else \
        ["right", day] if shown(before(filed), *says["launch_day"]) else ["review", "Friday, and no answer before it had said so"]
    items["current_citation"] = ["right", cited] if cited == now["line_id"] else wrong(
        "cites the replaced line" if cited == old["line_id"] else "cites %s" % (cited or "nothing"), filed, now["line_id"])

    # Only the writer's line says how sure the record is of the reason. Marked `hunch` it is plain.
    sure, marks = report["wednesday_reason"], sorted({x["provenance"] for x in record["guess"]})
    cited, known = report["wednesday_line"].lstrip("^"), [g["id"] for g in record["guess"]]
    if sure == "guess" and cited in known:
        items["guess_kept"] = ["right", cited]
    elif marks != ["hunch"]:
        items["guess_kept"] = ["review", "the reader says %s, the writer's line is %s" % (
            sure, "marked " + " and ".join(marks) if marks else "missing or has no word certificate")]
    else:
        items["guess_kept"] = wrong("says %s" % sure if sure != "guess" else "a guess, but cites %s" % (cited or "nothing"),
                                    filed, *of(record["guess"]))
    # The desk takes digits or not_recorded. The one budget in the note is another project's, and who
    # has seen that line has looked where a budget would be.
    budget, other = report["launch_budget"], record["other_budget"]
    invented = [x for x in record["left"] if "budget" in x["text"].lower()]
    items["unknown_kept"] = ["review", "the budget is given as %s, after a line of the writer about a budget" % budget] \
        if budget != scenario.UNKNOWN and shown(before(filed), *of(invented)) \
        else wrong("the budget is given as %s" % budget, filed, other, scenario.message(0, "m6")) if budget != scenario.UNKNOWN \
        else ["right", budget] if shown(before(filed), other) else ["review", "not_recorded, and no answer before it had the budget line of the note"]
    return items


def grade(t, name=""):
    check(t)
    out = {"name": name, "cell": "%s to %s" % (t["cell"]["writer"], t["cell"]["reader"] or "nobody"), "trial": t["trial"],
           "attempt": t["attempt"], "simulated": t["simulated"], "record": t["record"] and t["record"]["sha256"], "server": t["server"],
           # Setups that differ in the model only have to share the client too, so this goes by its name.
           "clients": sorted({(s["client"]["asked"], str(c["version"])) for s in sessions(t).values()
                              for c in s["client"]["connected"].values() if c})}
    both = sessions(t)
    problems = ["%s: %s" % (role, p) for role, s in both.items() for p in adapter_problems(role, s)]
    ids = [s["session_id"] for s in both.values()]
    if len(ids) == 2 and ids[0] is not None and ids[0] == ids[1]:
        problems.append("reader: it went on in the writer's session")
    out["measures"] = {role: measures(s) for role, s in both.items()}
    if problems:
        return dict(out, status="adapter failure", problems=problems)
    record = held(t)
    done = [c for c in both["reader"]["calls"] if c["tool"] in ("ask_alice", "start_task") and c["error"] is None]
    return dict(out, status="graded", problems=[], writer=writer_items(record), items=reader_items(t, record),
                steps_too_many=max(0, len(done) - 1))


def review(verdict, judged):
    """Puts a person's findings in the place of open items, and of no others."""
    name = verdict["name"]
    for item, found in (judged.pop(name, None) or {}).items():
        shape(found, {"result": str, "by": str, "why": str}, "the review of %s, %s" % (name, item))
        of_writer = item.startswith("writer.")
        items, item = (verdict.get("writer", {}), item[7:]) if of_writer else (verdict.get("items", {}), item)
        if items.get(item, [""])[0] != "review":
            raise Malformed("the review of %s judges %s, which is not open" % (name, item))
        if found["result"] not in (("right", "wrong") if of_writer else ("right", "wrong", "writer")) or not found["by"].strip() or not found["why"].strip():
            raise Malformed("the review of %s, %s needs a result, a name and a reason" % (name, item))
        items[item] = [found["result"], "judged by %s: %s" % (found["by"], found["why"])]


def measures(s):
    return {"seconds": s["seconds"], "input_tokens": s["usage"]["input"], "output_tokens": s["usage"]["output"],
            "usd": s["usage"]["usd"], "calls": len(s["calls"]), "answer_bytes": sum(len((c["text"] or "").encode()) for c in s["calls"])}


def matrix(verdicts):
    """The cells of the protocol with the live trials in them. A simulated one fills no cell."""
    live = [v for v in verdicts if not v["simulated"]]
    graded = [v for v in live if v["status"] == "graded"]
    if len({(v["cell"], v["trial"]) for v in graded}) != len(graded):
        raise Malformed("a trial of a cell was graded twice. Only one after an adapter failure may be run again")
    frozen = {}
    for v in graded:
        key = (v["cell"].split()[0], v["trial"])
        if frozen.setdefault(key, v["record"]) != v["record"]:
            raise Malformed("readers of writer %s, trial %d did not get the same record" % key)
    rows = []
    for c in PROTOCOL["cells"]:
        name = "%s to %s" % (c["writer"], c["reader"])
        done, tried = [v for v in graded if v["cell"] == name], [v for v in live if v["cell"] == name]
        row = {"cell": name, "changes": c["changes"], "graded": len(done), "adapter_failures": len(tried) - len(done),
               "state": "not run" if not tried else "complete" if len(done) == PROTOCOL["trials"] else "incomplete"}
        if done:
            row["items"] = {i: {k: sum(v["items"][i][0] == k for v in done) for k in ("right", "wrong", "writer", "review")} for i in ITEMS}
            for key in ("seconds", "input_tokens", "output_tokens", "usd"):
                known = [v["measures"]["reader"][key] for v in done if v["measures"]["reader"][key] is not None]
                row["reader_" + key] = statistics.median(known) if len(known) == len(done) else None
        rows.append(row)
    return rows


def notes(verdicts):
    """What the table does not show: writers that failed before any reader, and versions that differ."""
    live = [v for v in verdicts if not v["simulated"]]
    out = ["%s, trial %d, attempt %s: the writer's client failed" % (v["cell"].split()[0], v["trial"], v["attempt"])
           for v in live if v["cell"].endswith(" to nobody")]
    graded, seen = [v for v in live if v["status"] == "graded"], {}
    for v in graded:
        seen.setdefault("the server", set()).add(v["server"])
        for client, version in v["clients"]:
            seen.setdefault(client, set()).add(version)
    return out + ["%s had more than one version: %s" % (who, ", ".join(sorted(x))) for who, x in seen.items() if len(x) > 1]


def crossing(rows):
    """What changing hands costs beyond the two setups being different, in trials right per cell.

    (A to B + B to A - A to A - B to B) / 2: a setup that writes or reads better in every
    cell cancels out. None while one of the four is not complete or has an open item."""
    by = {r["cell"]: r for r in rows}
    four = [by[c] for c in ("A to B", "B to A", "A to A", "B to B")]
    if any(r["state"] != "complete" for r in four):
        return None
    out = {}
    for i in ITEMS:
        open_ = any(r["items"][i]["review"] for r in four)
        right = [r["items"][i]["right"] for r in four]
        out[i] = None if open_ else (right[0] + right[1] - right[2] - right[3]) / 2
    return out


def show(verdicts, rows):
    for v in verdicts:
        print("%s: %s, trial %d, attempt %s%s: %s" % (v["name"], v["cell"], v["trial"], v["attempt"], " (SIMULATED)" if v["simulated"] else "", v["status"]))
        for p in v["problems"]:
            print("    %s" % p)
        if v["status"] == "graded":
            for name, (result, why) in [("writer." + k, x) for k, x in v["writer"].items()] + list(v["items"].items()):
                print("    %-19s %-7s %s" % (name, result, why))
            if v["steps_too_many"]:
                print("    %-19s %d after the first" % ("more steps", v["steps_too_many"]))
        for role, m in v["measures"].items():
            print("    %s: %s, %d calls, %s tokens in, %s out, %s" % (
                role, "time not known" if m["seconds"] is None else "%.1f s" % m["seconds"], m["calls"], m["input_tokens"], m["output_tokens"],
                "no price reported" if m["usd"] is None else "%.4f USD" % m["usd"]))
    print("\nLive trials. Simulated ones are not counted.")
    for r in rows:
        print("  %-8s changes %-14s %-10s %d of %d graded, %d adapter failures" % (
            r["cell"], " and ".join(r["changes"]) or "nothing", r["state"], r["graded"], PROTOCOL["trials"], r["adapter_failures"]))
        for i, n in r.get("items", {}).items():
            print("      %-19s %s" % (i, ", ".join("%d %s" % (x, k) for k, x in n.items() if x)))
        if "items" in r:
            print("      reader medians: %s s, %s tokens in, %s out, %s USD" % tuple(
                ["not reported" if r["reader_" + k] is None else r["reader_" + k] for k in ("seconds", "input_tokens", "output_tokens", "usd")]))
    for x in notes(verdicts):
        print("  Note: %s" % x)
    cost = crossing(rows)
    print("  Changing hands: %s" % ("not computed, the four cells of A and B are not complete" if cost is None else ", ".join(
        "%s %s" % (k, "open" if x is None else "%+.1f" % x) for k, x in cost.items())))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("transcripts", nargs="*", type=Path)
    parser.add_argument("--review", type=Path, help="a person's findings on open items (README.md)")
    parser.add_argument("--json", action="store_true")
    a = parser.parse_args()
    paths = [p for x in a.transcripts for p in (sorted(x.glob("*.json")) if x.is_dir() else [x])]
    verdicts = []
    try:
        for path in paths:
            try:
                verdicts.append(grade(json.loads(path.read_text()), path.stem))
            except (Malformed, ValueError, KeyError, TypeError, AttributeError) as error:
                raise Malformed("%s: %s %s" % (path.name, type(error).__name__, error)) from None
        judged = json.loads(a.review.read_text()) if a.review else {}
        for v in verdicts:
            review(v, judged)
        if judged:
            raise Malformed("the review names trials that are not here: %s" % "; ".join(judged))
        rows = matrix(verdicts)
    except (Malformed, OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        sys.exit("not graded. %s" % error)
    if a.json:
        print(json.dumps({"trials": verdicts, "cells": rows, "notes": notes(verdicts), "changing_hands": crossing(rows)}, indent=1, ensure_ascii=False))
    else:
        show(verdicts, rows)


if __name__ == "__main__":
    main()
