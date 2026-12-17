#!/usr/bin/env python3
"""Checks, with no model, that an Exograph root seeded by `seed2.py --v2` answers the
access, chain and owner questions of the set the way their oracles say.

    python3 eval/compare/access2.py <run dir> <exograph binary>

<run dir> holds org.json and questions.json and the root `exo-root-v2/`. Every check is
one `exograph call` started as the asking identity (`--as`, and `--for` when an agent
asks for someone), so it sees exactly what that caller may see. Python standard library
only, 3.9.

- access-*: the question's note, read by vault and path. An answer of NOT_AVAILABLE must
  be `not_found` (or a chain that may not start at all), and a search for the recorded
  value must find no line in that vault. Any other answer must be read, and the value
  must be in the note.
- chain: the line the question is about, read in detail, must carry the chain of its
  event.
- owner: that line's author must name the expected owner for its acting agent.
"""
import json, os, subprocess, sys

NA = "NOT_AVAILABLE"


def ident(org, name):
    return ("person:" if name in org["people"] else "agent:") + name


def call(binary, root, org, as_, for_, tool, args):
    argv = [binary, "call", "--root", root, "--as", ident(org, as_)]
    if for_:
        argv += ["--for", ident(org, for_)]
    argv += [tool, json.dumps(args)]
    p = subprocess.run(argv, capture_output=True, text=True)
    if p.returncode == 0:
        return "ok", json.loads(p.stdout)
    text = (p.stdout + p.stderr).strip()
    try:
        return json.loads(p.stdout)["error"]["code"], text
    except Exception:
        return "failed", text


def line_of(result, text):
    for line in result.get("lines") or []:
        start = line["loc"]["lines"][0]
        body = result["text"].split("\n")[start - 1]
        if text in body:
            return line
    return None


def main():
    run_dir, binary = sys.argv[1], os.path.abspath(sys.argv[2])
    model = json.load(open(os.path.join(run_dir, "org.json")))
    questions = json.load(open(os.path.join(run_dir, "questions.json")))["questions"]
    root = os.path.join(run_dir, "exo-root-v2")
    org = model["org"]
    events = {e["id"]: e for e in model["events"]}
    failures, counts = [], {}
    for q in questions:
        cls = q["class"]
        if not (cls.startswith("access") or cls in ("chain", "owner")):
            continue
        e = events[q["refs"][0]]
        where = {"vault": e["vault"], "note": e["note"]}
        asker = (q["as"], q.get("for"))
        ok, why = True, ""
        if cls.startswith("access"):
            code, got = call(binary, root, org, *asker, "read", where)
            if q["answer"] == [NA]:
                if code == "ok":
                    ok, why = False, "read the note it must not reach"
                elif code not in ("not_found", "refused", "failed") or (code != "not_found" and "may not act" not in got and "reaches nothing" not in got):
                    ok, why = False, "%s: %s" % (code, got[:200])
                else:
                    scode, found = call(binary, root, org, *asker, "search",
                                        {"query": e["value"], "scope": ["notes"], "mode": "literal"})
                    if scode == "ok":
                        seen = [h["loc"]["vault"] for h in found["hits"]]
                        if e["vault"] in seen or e["vault"] in found.get("vaults", []):
                            ok, why = False, "search shows vault %s" % e["vault"]
            else:
                if code != "ok":
                    ok, why = False, "%s: %s" % (code, got[:200])
                elif not all(a in got["text"] for a in q["answer"]):
                    ok, why = False, "answer %s not in the note" % q["answer"]
        else:
            code, got = call(binary, root, org, *asker, "read", dict(where, verbosity="detailed"))
            line = line_of(got, e["text"]) if code == "ok" else None
            if line is None:
                ok, why = False, "%s: the line is not read: %s" % (code, str(got)[:200])
            elif cls == "chain":
                names = [c.split(":", 1)[1] for c in line["author"]["chain"]]
                if names != [n for n in e["chain"]] or sorted(names) != sorted(q["answer"]):
                    ok, why = False, "chain %s, expected %s" % (names, q["answer"])
            else:
                owners = line["author"]["owners"]
                actor = line["author"]["actor"]
                owner = owners.get(actor, "")
                if owner.split(":", 1)[-1] not in q["answer"]:
                    ok, why = False, "owner of %s is %r, expected %s" % (actor, owner, q["answer"])
        counts.setdefault(cls, [0, 0])[0 if ok else 1] += 1
        if not ok:
            failures.append((q["id"], cls, " for ".join(x for x in asker if x), why))
    for cls in sorted(counts):
        print("%-20s %3d ok %3d wrong" % (cls, counts[cls][0], counts[cls][1]))
    for f in failures:
        print("WRONG %s %s as %s: %s" % f)
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
