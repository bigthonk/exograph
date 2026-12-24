#!/usr/bin/env python3
"""Ties older notes to code, one reviewed link at a time.

    python3 examples/dev-memory/links.py list      # what it would suggest; writes nothing
    python3 examples/dev-memory/links.py review    # a person accepts, corrects or rejects
    python3 examples/dev-memory/links.py tally     # what the memory shows about its links

It works as the person and not as their agent. `review` needs a terminal. An answer is
added to `reviews/code-links.md` of the same vault. The older note is never changed."""
import argparse
from collections import Counter
import json
import re
import sys

from memory import REVIEWS, Session, Stop, claim, load, place, shown, standing

EXTENSION = r"\.(?:rs|rt|antt|tsx?|m?jsx?|py|go|java|rb|c|h|cpp|sql|sh|css|html|json|toml|ya?ml|md)\b"
PATH = re.compile(r"(?<![\w/.-])(?:[\w.-]+/)*[\w.-]+" + EXTENSION)
NAME = re.compile(r"`([A-Za-z_][\w.:]*)(?:\(\))?`"                        # marked as code
                  r"|\b([A-Za-z0-9]+(?:_[A-Za-z0-9]+)+|[A-Za-z]+[a-z0-9][A-Z]\w*)\b")  # snake_case, camelCase, UPPER_CASE
WORD = re.compile(r"(?<![\w`/.-])[A-Z][a-z]{3,}\b")
ENTRY = re.compile(r"/(?:mod\.rs|lib\.rs|index\.(?:ts|js)|__init__\.py|README\.md)$")
SKIP = ("linked", "not_linked", "endorsed", "contradiction", "question", "next")
MANY, PASSAGE = 8, 12
MORE = "(and places the server did not list)"


def partial(body):
    """Whether an answer may lack a match. (`exhaustive` speaks of references, not definitions.)"""
    return any(body.get(k) for k in ("more", "cut", "partial", "unindexed", "skipped"))


def encoded(path):
    return re.sub(r"[%\s#]", lambda m: "".join("%%%02X" % b for b in m.group().encode()), path)


def files(memory, glob):
    body = memory.must("search", query=".", mode="regex", scope=["code"], repo=[memory.repo], path=glob,
                       group_by="path", limit=200)
    if partial(body):
        return None     # too many to call any of them the one meant
    return sorted(g["key"] for g in body["groups"])


def symbols(memory, name, path=None):
    body = memory.found("symbol", op="definitions", name=name.replace("::", "."), repo=[memory.repo], path=path, limit=50)
    found = sorted({"%s#%s" % (encoded(s["loc"]["path"]), re.sub(r"[%\s]", lambda m: "%%%02X" % ord(m.group()), s["loc"]["symbol"]))
                    for s in body["symbols"]}) if body else []
    return found + [MORE] if body and partial(body) else found


def component(memory, word):
    """The entry file of the directory with this name, or the section of the docs about it."""
    inside = files(memory, "**/%s/**" % word.lower())
    if inside is None:
        return "component", ["**/%s/**" % word.lower()] * 2
    entry = [p for p in inside if ENTRY.search(p) and p.split("/")[-2] == word.lower()]
    if entry:
        return "component", [encoded(p) for p in entry]
    body = memory.must("search", query=r"^#+ .*\b%s\b" % word, mode="regex", scope=["code"],
                       repo=[memory.repo], path="docs/**", limit=MANY)
    return "concept", ["%s#L%d" % (encoded(h["loc"]["path"]), h["loc"]["lines"][0]) for h in body["hits"]] + [MORE] * partial(body)


def matches(memory, text, loose):
    """(reason, targets) for each thing the text names. More than one target is ambiguous.
    `loose` also takes the name of a component or a heading, when nothing more exact is named."""
    out, paths = [], []
    for named in dict.fromkeys(PATH.findall(text)):
        found = files(memory, "**/" + named)
        found = [named] if found and named in found else found
        if found is None or len(found) != 1:
            out += [("the file name %r" % named, [encoded(p) for p in found or ["**/" + named] * 2])] if found != [] else []
        else:
            paths.append((named, found[0]))
    names = dict.fromkeys(a or b for a, b in NAME.findall(PATH.sub(" ", text)))
    used = set()
    for name in names:
        inside = [(p, s) for _, p in paths for s in symbols(memory, name, p)]
        targets = [s for _, s in inside] or symbols(memory, name)
        if targets:
            used |= {p for p, _ in inside}
            out.append(("the symbol name %r%s" % (name, " in the file the note names" if inside else ""), targets))
    out += [("the file name %r" % n, [encoded(p)]) for n, p in paths if p not in used]
    if not out and loose:
        for word in dict.fromkeys(WORD.findall(text)):
            kind, targets = component(memory, word)
            if targets:
                out.append(("the %s name %r" % (kind, word), targets))
    return out


def owner(rest, repos):
    """(project, target) of an anchor without code:// and commit. As in the contract, the project
    is the longest indexed one that prefixes it, or else the first three segments."""
    known = [r for r in repos if rest.startswith(r + "/")]
    project = max(known, key=len) if known else "/".join(rest.split("/")[:3])
    return project, rest[len(project) + 1:]


def reviewed(note, repos):
    """What somebody already answered for, as (line id, project, target). The name in the line
    that led to a link is answered for as well, wherever its code is by now in that project."""
    pairs = {}
    for line in note["lines"] if note else []:
        old = re.search(r"\[\[[^\]]+#\^([0-9a-f]{12})\]\]", line["text"])
        if line["category"] not in ("linked", "not_linked") or not old:
            continue
        said = line["text"]
        linked = [owner(t, repos) for t in re.findall(r"code://(\S+)@[0-9a-f]{40,64}", said)]
        names = [(project, name) for project, _ in linked for name in re.findall(r" as of this review (for [^\s,]+)", said)]
        for project, target in linked + [owner(t, repos) for t in re.findall(r"<([^<>\s]+)>", said)] + names:
            pairs[old.group(1), project, target] = line
    return pairs


def named(reason):
    """The part of a reason that names the thing, as a review line keeps it."""
    return "for " + reason.split("'")[1]


def suggestions(memory, vault):
    """What to ask about, what is ambiguous, and how many lines were left alone."""
    memory.writable(vault)
    head = memory.head()
    done = reviewed(memory.note(vault, REVIEWS), [r["repo"] for r in memory.repos()])
    hits, _ = memory.pages("search", "hits", query=r"^\s*- \[", mode="regex", scope=["notes"], vault=[vault], verbosity="detailed")
    # A note with an anchor leads to code already. A looser guess beside it is only a nuisance.
    led = {h["line"]["loc"]["note"] for h in hits if h.get("line") and h["line"]["anchors"]}
    ask, unclear, left = [], [], Counter()
    for hit in hits:
        line = hit.get("line")
        if not line or line["category"] in SKIP:
            continue
        if not standing(line):
            left["superseded"] += 1
            continue
        if line["anchors"]:
            left["already anchored"] += 1
            continue
        line["text"] = hit["text"][0]
        found = matches(memory, claim(line["text"]), line["loc"]["note"] not in led)
        left["naming no code"] += not found
        for reason, targets in found:
            answers = {t: done.get((line["loc"]["line_id"], memory.repo, t)) for t in targets}
            # A link settles the name. A rejection settles only the place it was about.
            linked = [a for a in answers.values() if a and a["category"] == "linked"]
            targets = [t for t in targets if not answers[t]]
            if linked or not targets or (line["loc"]["line_id"], memory.repo, named(reason)) in done:
                left["already reviewed"] += 1
            elif len(targets) == 1 and MORE not in targets:
                reason += " (other than what was rejected)" * any(answers.values())
                ask.append({"line": line, "target": targets[0], "reason": reason, "commit": head})
            else:
                unclear.append({"line": line, "targets": targets, "reason": reason, "commit": head})
    return ask, unclear, left


def passage(memory, target, commit):
    code = memory.code(target, commit)
    if code is None:
        return None
    first, text = (code["loc"].get("lines") or [1])[0], code["text"].splitlines()
    rows = ["    %5d  %s" % (n, row) for n, row in enumerate(text[:PASSAGE], first)]
    return "\n".join(rows + (["           ... %d more lines" % (len(text) - PASSAGE)] if len(text) > PASSAGE else []))


def described(memory, item, target=None):
    line, commit = item["line"], item["commit"]
    out = ["%s" % place(line["loc"]), "  %s" % claim(line["text"]),
           "  written by %s, %s" % (" > ".join(line["author"].get("chain") or ["unknown"]), line.get("written") or "no date")]
    if target is None and "targets" in item:
        some = sorted(set(item["targets"]))
        return "\n".join(out + ["  %s matches several places, so it stays unresolved:" % item["reason"]]
                         + ["    " + t for t in some[:MANY]] + (["    and %d more" % (len(some) - MANY)] if len(some) > MANY else []))
    target = target or item["target"]
    return "\n".join(out + ["  proposed %s" % target, "  revision %s" % commit,
                            "  because  %s" % ("you named it" if target != item.get("target") else item["reason"] + " matches this and nothing else"),
                            passage(memory, target, commit) or "    (the server does not show it, so it cannot be linked)",
                            "  This matches the code as indexed now. It does not show what the author of the note had read."])


def record(config, item, target, answer):
    """Adds one review line, unless somebody answered for the same pair in the meantime."""
    vault, line, proposed = item["line"]["loc"]["vault"], item["line"], item.get("target")
    pointer = "[[%s#^%s]]" % (line["loc"]["note"], line["loc"]["line_id"])
    project = config["project"]
    if answer == "reject":
        added = {"category": "not_linked", "provenance": "stated", "unsourced": "link review",
                 "text": "%s is not about <%s/%s>" % (pointer, project, target)}
    else:
        instead = ("" if proposed == target else ", corrected from <%s/%s>" % (project, proposed) if proposed
                   else ", chosen by the reviewer")
        added = {"category": "linked", "provenance": "stated",
                 "text": "%s is about code://%s/%s@%s as of this review %s%s"
                 % (pointer, project, target, item["commit"], named(item["reason"]), instead)}
    with Session(config, [config["person"]]) as memory:
        memory.writable(vault)
        for _ in range(2):
            there = memory.note(vault, line["loc"]["note"])
            now = [l for l in there["lines"] if l["loc"]["line_id"] == line["loc"]["line_id"]] if there else []
            if not now or not standing(now[0]):
                raise Stop("The older line changed or was replaced since it was shown.")
            note = memory.note(vault, REVIEWS)
            done = reviewed(note, [r["repo"] for r in memory.repos()])
            for key in [t for t in (target, proposed) if t] + [named(item["reason"])]:
                if (line["loc"]["line_id"], project, key) in done:
                    return "Already answered at %s" % place(done[line["loc"]["line_id"], project, key]["loc"])
            ok, body = memory.call("note_append", vault=vault, note=REVIEWS, observations=[added],
                                   **({"expected_checksum": note["checksum"]} if note else {"title": "Code links"}))
            if ok:
                return "Recorded at %s / %s:%d" % (vault, REVIEWS, body["written"][0]["line"])
            if body["error"]["code"] != "stale_checksum" and note:
                break
        raise Stop("Not recorded. %s" % body["error"]["message"])


def ask_terminal(prompt):
    import termios
    print(prompt, end="", flush=True)
    termios.tcflush(sys.stdin, termios.TCIFLUSH)    # nothing typed before the question answers it
    return input().strip()


def review(config, vault, ask=ask_terminal):
    """Each suggestion in turn. Only the whole word accept, correct or reject records anything."""
    with Session(config, [config["person"]]) as memory:
        items, unclear, left = suggestions(memory, vault)
        items = [dict(i, shown=described(memory, i)) for i in items + unclear]
        for item in items:
            item["seen"] = "target" in item and passage(memory, item["target"], item["commit"]) is not None
    counts = Counter()
    try:
        for item in items:
            print("\n" + shown(item["shown"]))
            sure = item["seen"]
            answer = ask("%scorrect, %sstop, or Enter to leave it: " % (("accept, ", "reject, ") if sure else ("", "")))
            if answer == "stop":
                break
            target = item.get("target")
            if answer == "correct":
                target = ask("The right path, path#symbol or path#L1-L9: ")
                with Session(config, [config["person"]]) as memory:
                    if not target or re.search(r"[\s<>]", target) or memory.code(target, item["commit"]) is None:
                        print("There is no such place at that revision. Left as it is.")
                        counts["left"] += 1
                        continue
                    print("\n" + shown(described(memory, item, target)))
                if ask("Type accept to link this: ") != "accept":
                    answer = ""
            elif not sure or answer not in ("accept", "reject"):
                answer = ""
            if not answer:
                counts["left"] += 1
                continue
            print(shown(record(config, item, target, answer)))
            counts[answer] += 1
    except (EOFError, KeyboardInterrupt):
        print()
    return counts, left


def tally(memory, vault):
    """Counts that the memory itself can show."""
    hits, _ = memory.pages("search", "hits", query=r"^\s*- \[", mode="regex", scope=["notes"], vault=[vault], verbosity="detailed")
    lines = [dict(h["line"], text=h["text"][0]) for h in hits if h.get("line")]
    reviews = [l for l in lines if l["loc"]["note"] == REVIEWS]
    own = [l for l in lines if l["loc"]["note"] != REVIEWS]
    current = Counter(claim(l["text"]) for l in own if standing(l))
    linked = {m for l in reviews if l["category"] == "linked" for m in re.findall(r"#\^([0-9a-f]{12})\]\]", l["text"])}
    by_id = {l["loc"]["line_id"]: l for l in own}

    def subject(line, seen=()):
        """What a line is: a replacement is whatever it replaced."""
        olds = [by_id[p["line_id"]] for p in line["pointers"] if p["type"] == "supersedes" and p["line_id"] in by_id
                and p["line_id"] not in seen]
        return subject(olds[0], (*seen, line["loc"]["line_id"])) if olds else line["category"]
    corrected, chosen = (sum(words in l["text"] for l in reviews) for words in (", corrected from <", ", chosen by the reviewer"))
    return {
        "lines": len(own),
        "anchored when written": sum(bool(l["anchors"]) for l in own),
        "linked by review": len(linked),
        "decisions with neither": sum(subject(l) == "decision" and standing(l) and not l["anchors"]
                                      and l["loc"]["line_id"] not in linked for l in own),
        "superseded": sum(not standing(l) for l in own),
        "suggestions accepted": sum(l["category"] == "linked" for l in reviews) - corrected - chosen,
        "suggestions corrected": corrected,
        "ambiguous, chosen by hand": chosen,
        "suggestions rejected": sum(l["category"] == "not_linked" for l in reviews),
        "anchors that drifted": sum(a["drift"] != "none" for l in lines for a in l["anchors"]),
        "lines said twice": sum(n - 1 for n in current.values()),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("list", "review", "tally"))
    parser.add_argument("--config", help="the opt-in file, if not in the checkout")
    parser.add_argument("--vault", help="another vault the person writes to")
    args = parser.parse_args()
    try:
        config = load(args.config)
        vault = args.vault or config["vault"]
        if args.command == "review":
            if not (sys.stdin.isatty() and sys.stdout.isatty()):
                raise Stop("A review needs a person at a terminal.")
            counts, left = review(config, vault)
            print("\n" + ", ".join("%s %d" % (k, counts[k]) for k in ("accept", "correct", "reject", "left")))
        else:
            with Session(config, [config["person"]]) as memory:
                if args.command == "tally":
                    memory.writable(vault)
                    print(json.dumps(tally(memory, vault), indent=1))
                    return
                items, unclear, left = suggestions(memory, vault)
                for item in items + unclear:
                    print(shown(described(memory, item)) + "\n")
                print("%d to review, %d unresolved" % (len(items), len(unclear)))
        print("; ".join("%s: %d" % pair for pair in sorted(left.items()) if pair[1]))
    except Stop as why:
        sys.exit(shown(str(why)))


if __name__ == "__main__":
    main()
