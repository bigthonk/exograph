#!/usr/bin/env python3
"""Plays a decision record through two assistants and a correction, on a real `exograph serve`.

    python3 examples/decision-record/run.py [--binary <exograph>] [--out found.json]
    python3 examples/decision-record/run.py --seed <new folder>   # only make the scenario's root

Three temporary roots, removed at the end; no model, no network, no client settings touched.

1. The scenario (scenario.json). The first assistant previews its draft, which writes
   nothing, is refused each draft of expected.json that leans on something unsupported,
   asks for the reason, and writes. The second assistant, another identity with a server
   process of its own, finds the record, reads it, gets it back as a draft, changes the
   decision and writes that as a correction. A third session reads the result, and reads it again
   after the index is deleted and rebuilt.
2. The case of the handoff evaluation of issue #379 (eval/handoff/case.json), written
   the way that evaluation writes it and read as it is.
3. The pinned decision of issue #398 (demo/decision), read as it is, then corrected.

Everything read is compared with expected.json, which was written by hand from the
scenario: the note's file, line by line, with each pointer worked out from the file by
the hash of contract 4.4; each record; each refusal and its correction. Exits 1 if
anything differs. A part that cannot go on is a difference, and the other parts still run.

The assistants are SIMULATED: fixed steps of this one Python process, no model. Each has
its own server process and identity, and nothing else apart. This shows what the
convention and the server do with those steps, not how well a model follows CONVENTION.md.
Records are read as of the scenario's "today", so the answer key does not depend on the
clock.

Python 3.9 or later and git 2.29 or later; standard library only.
"""
import argparse
import copy
import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import draft  # noqa: E402
import record  # noqa: E402
from record import REPO, Stop  # noqa: E402

MARKER = ".decision-record-scenario"    # in a root this script made: the only kind the CLI writes to
MARKER_TEXT = "Made by examples/decision-record/run.py from scenario.json: invented people and sources.\n"
RETRIES = os.path.join(REPO, "demo", "decision")
HANDOFF = os.path.join(REPO, "eval", "handoff")


def load(name):
    with open(os.path.join(HERE, name)) as f:
        return json.load(f)


def line_id(line):
    """Contract 4.4: the first 12 hex digits of the SHA-256 of the line, without its
    marker and the space around it. Worked out here, not asked of the server."""
    return hashlib.sha256(re.sub(r"^\s*- ", "", line).rstrip().encode()).hexdigest()[:12]


def unstamped(text):
    """A file's text without what differs from day to day and from client to client."""
    text = re.sub(r"\(by:([a-z0-9-]+)@[0-9a-f]{8} \d{4}-\d\d-\d\d\)", r"(by:\1)", text)
    return re.sub(r"^created: \d{4}-\d\d-\d\d$", "created: DAY", text, flags=re.M)


def on_disk(root):
    """The text of every note and source by path, read from the files, no server."""
    out, vaults = {}, os.path.join(root, "vaults")
    for folder, dirs, files in os.walk(vaults):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in files:
            path = os.path.join(folder, name)
            with open(path, newline="") as f:      # as it is, line ends too
                out[os.path.relpath(path, vaults)] = f.read()
    return out


def differ(label, got, want):
    """Nothing when two things are equal; else the lines of their JSON that differ."""
    got, want = json.loads(json.dumps(got)), json.loads(json.dumps(want))
    if got == want:
        return []
    a, b = record.dump(want).splitlines(), record.dump(got).splitlines()
    lines = [l for l in difflib.unified_diff(a, b, "expected", "found", n=1, lineterm="")]
    return ["%s:\n    %s" % (label, "\n    ".join(lines[:40]))]


def sync(binary, root):
    done = subprocess.run([binary, "sync", "--root", root, "--no-fetch"], capture_output=True, text=True)
    if done.returncode != 0:
        raise Stop("exograph sync failed: %s%s" % (done.stdout, done.stderr))


def entries(found):
    """Every line of what `read_note` found."""
    for rec in found["records"]:
        yield from record.entries_of(rec)
    yield from found["untied"]


def authors(found):
    """The model and the client the server recorded for each line, by the line's place."""
    return sorted({(e["note"], e["line"], e["model"], e["harness"]) for e in entries(found)})


def written_by(want, numbers):
    """expected.json says which lines each assistant wrote, and with what: [[first, last], model, client]."""
    return sorted((want["authors"]["note"], n, model, client)
                  for (first, last), model, client in numbers for n in range(first, last + 1))


def against_files(label, root, found):
    """Each line reported must be the file's line at that place, and its id the hash of it."""
    out = []
    for entry in entries(found):
        with open(os.path.join(root, "vaults", entry["vault"], entry["note"]), newline="") as f:   # as it is, line ends too
            there = dict(enumerate(record.lines_of(f.read()), 1)).get(entry["line"])
        if there != entry["text"] or line_id(there) != entry["line_id"]:
            out.append("%s: line %d of %s was reported as ^%s %r" % (label, entry["line"], entry["note"],
                                                                 entry["line_id"], entry["text"]))
    return out


# ---- the scenario


def source_text(source):
    return "---\ntitle: %s\ntype: source\n---\n# %s\n\n%s" % (
        source["title"], source["title"], "".join("m%d %s\n" % (n, m) for n, m in enumerate(source["messages"], 1)))


def seeded(scenario):
    """The files of the scenario's root before anything is recorded, by path: the mark,
    the config and the sources."""
    out = {MARKER: MARKER_TEXT, "exograph.toml": scenario["config"]}
    for source in scenario["sources"]:
        out[os.path.join("vaults", source["vault"], source["path"])] = source_text(source)
    return out


def seed(binary, root, scenario):
    os.makedirs(root)
    for path, text in seeded(scenario).items():
        os.makedirs(os.path.dirname(os.path.join(root, path)), exist_ok=True)
        with open(os.path.join(root, path), "w") as f:
            f.write(text)
    sync(binary, root)


DAY = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"


def not_the_scenario(root, a_draft=None, scenario=None, seen=None):
    """None when a write of this draft to this root can only reach the invented scenario.
    Else what stands in the way.

    That is: the root holds the scenario's mark, its config and its sources, byte for
    byte; under vaults/ it holds nothing else but the one note the scenario writes and
    the server's own .exograph directory of each vault; that note, if it is there, is in
    the form `note_append` writes, with the head for the scenario's title and below it
    only observation lines, each with the one stamp of a person or agent of the
    scenario's config; and the draft is for that note, by path and by title. This says
    what is in the root, not who put it there: the same files copied by hand pass, and
    they are the same invented people and sources.

    `seen`, if given, gets the checksum of the note as it was read here, or None when
    there was no note: a write goes on only if the server serves that same note."""
    scenario = scenario or load("scenario.json")
    want, target = seeded(scenario), scenario["first"]["draft"]
    note = os.path.join("vaults", target["vault"], target["note"])
    names = "|".join(map(re.escape, re.findall(r"^\[(?:people|agents)\.([^\]]+)\]", scenario["config"], re.M)))
    head = "---\ntitle: %s\ntype: decision\nderived: true\nauthor: (?:%s)\ncreated: (%s)\n---\n# %s\n\n## Observations\n\n" % (
        re.escape(target["title"]), names, DAY, re.escape(target["title"]))

    def pinned(text):       # an anchor as 4.3 reads it, with its whole commit: the check's own reading
        return any(len(commit or "") in (40, 64) for _, commit in map(draft.pin_of, draft.CODE.findall(text)))

    # A line as contract 4.2 writes it: text, label, stamp, then sources or the unsourced marker, then the day.
    proof = r"((?: src:\[\[[^\]\[|\n]+\]\](?: @m[0-9]+| @%s| p\.[0-9]+)?)+| \(unsourced - owner fiat, [^()\[\]\n]+\))?" % DAY
    line = re.compile(r"- \[[a-z]+\] ([^\n]+) #(?:stated|inferred|hunch) \(by:(?:%s)@[0-9a-f]{8} (%s)\)%s \(([0-9]{4}(?:-[0-9]{2}){0,2})\)"
                      % (names, DAY, proof))

    def written(text):
        """Whether a line is one `note_append` writes: the form of 4.2 with one stamp, days
        that are days, and a source, the unsourced marker or a pin behind it."""
        found = line.fullmatch(text)
        if not found or text.count("(by:") != 1 or not (found.group(3) or pinned(found.group(1))):
            return False
        if "src:[[" in found.group(1) or "@effective" in found.group(1)[1:]:
            # A citation in the text, or @effective anywhere but in front: note_append refuses a text
            # that holds either, whatever follows it, so it writes no such line.
            return False
        period = record.EFFECTIVE.match(text)       # a period the line gives itself is one of days too
        if found.group(1).startswith("@effective") and not (period and draft.a_day(period.group(1) or period.group(2)) and (
                not period.group(3) or draft.a_day(period.group(3))
                and draft.first_day(period.group(3)) > draft.first_day(period.group(2)))):
            return False
        cited = re.findall(r"\]\] @(%s)" % DAY, found.group(3) or "")
        return all(map(draft.a_day, [found.group(2), found.group(4)] + cited))
    try:
        with open(os.path.join(root, note), "rb") as f:
            data = f.read()
        text = data.decode("utf-8")
        found = re.match(head, text)
        body = text[found.end():] if found else None
        if body is None or not draft.a_day(found.group(1)) or body and not body.endswith("\n") \
                or not all(map(written, body.split("\n")[:-1])):
            return "%s is not the scenario's note as its assistants write it" % note
        if seen is not None:
            seen["checksum"] = "sha256:" + hashlib.sha256(data).hexdigest()
    except FileNotFoundError:
        if seen is not None:
            seen["checksum"] = None
    except (OSError, ValueError):
        return "%s cannot be read" % note
    for path, text in want.items():
        try:
            with open(os.path.join(root, path), newline="") as f:
                same = f.read() == text
        except (OSError, ValueError):
            same = False
        if not same:
            return "its %s is not the scenario's" % path
    vaults = {path.split("/sources/")[0] for path in want if path.startswith("vaults/")} | {os.path.join("vaults", target["vault"])}
    unread = []
    if os.path.islink(os.path.join(root, "vaults")) or os.path.islink(root):
        return "the root or its vaults directory is a link, and the scenario has none"
    for folder, dirs, files in os.walk(os.path.join(root, "vaults"), onerror=unread.append):
        for name in dirs + files:       # a link leads out of the root, and a walk does not follow it
            if os.path.islink(os.path.join(folder, name)):
                return "%s is a link, and the scenario has none" % os.path.relpath(os.path.join(folder, name), root)
        for name in files:
            path = os.path.relpath(os.path.join(folder, name), root)
            # What the server keeps in a vault's .exograph is its own: walked for links and for what
            # cannot be listed, like the rest, and not held to the scenario's files.
            if path not in want and path != note and not any(path.startswith(v + "/.exograph/") for v in vaults):
                return "%s is not part of the scenario" % path
    if unread:      # a directory that cannot be listed may hold anything
        return "%s cannot be listed" % os.path.relpath(unread[0].filename or "vaults", root)
    if a_draft is not None and (a_draft.get("vault"), a_draft.get("note")) != (target["vault"], target["note"]):
        return "the draft is not for the scenario's note, %s %s" % (target["vault"], target["note"])
    if a_draft is not None and a_draft.get("title", target["title"]) != target["title"]:
        return "the draft's title is not that of the scenario's note, %r" % target["title"]
    return None


def session(binary, root, who, may_write=False):
    return record.Client(binary, root, who["chain"], *who["client"], may_write=may_write)


def changed(base, changes):
    """A copy of a draft with one thing in it changed, as expected.json says."""
    out = copy.deepcopy(base)
    for change in changes:
        *path, last = change["at"]
        target = out
        for step in path:
            target = target[step]
        if "append" in change:
            target.setdefault(last, []).append(change["append"])
        elif "to" in change:
            target[last] = change["to"]
        else:
            del target[last]
    return out


def filled(text, ids):
    for key, ident in ids.items():
        text = text.replace("{%s}" % key, ident)
    return text


def shown(label, text, has=(), lacks=()):
    """What a person is shown is checked too, not only what the code holds: the lines of
    `has` must be lines of the text, in that order, and nothing of `lacks` may be in it.
    The order is what says which line a reason is shown under."""
    lines, out, at = [" ".join(l.split()) for l in text.splitlines()], [], 0
    for line in has:
        if line in lines[at:]:
            at = lines.index(line, at) + 1
        else:
            out.append("%s, as shown: no line %r%s" % (label, line, " after the lines before it" if line in lines else ""))
    return out + ["%s, as shown: it says %r" % (label, l) for l in lacks if any(l in line for line in lines)]


def whole(label, text, want, root):
    """What a person is shown, compared whole with what was written down beforehand: every
    line, in its place. A reason shown twice, or under another line, is a difference.

    A line's id changes with the day in its stamp, so the answer key names an id by where
    its line is: ^team/juniper/decisions/juniper-launch.md:12 is the id of line 12 of the
    note at that path under vaults/, worked out here from the file. An id shown that is no line's stays as it is,
    and is a difference; so is the id of another note's line at the same number."""
    ids = {}
    for path, content in on_disk(root).items():
        for number, line in enumerate(record.lines_of(content), 1):
            if line.startswith("- ["):
                ids.setdefault(line_id(line), "%s:%d" % (path, number))
    got = [re.sub(r"\^([0-9a-f]{12})\b", lambda m: "^" + ids.get(m.group(1), m.group(1)), line.rstrip())
           for line in text.splitlines()]
    return differ(label + ", as shown", got, want)


def planned(templates, ids):
    """Lines of the answer key as a preview shows them: a line not yet written has no id."""
    return [re.sub(r"\{([a-z0-9-]+)\}", r"<id of \1>", filled(t, ids)) for _, t in templates]


def refusals(binary, root, who, bases, cases, ids, show):
    """Each draft that leans on something unsupported must be refused for that one thing,
    with the correction expected.json gives. A check writes nothing, and cannot."""
    out = []
    for case in cases:
        with session(binary, root, who) as client:
            try:
                spoiled = changed(bases[case["base"]], json.loads(filled(json.dumps(case["change"]), ids)))
            except (LookupError, TypeError):
                out.append("refused %s: the draft it starts from does not have the part to change" % case["id"])
                continue
            checked = draft.check(client, spoiled, case.get("said", []))
        want = [{"part": case["part"], "problem": filled(case["problem"], ids), "fix": filled(case["fix"], ids)}]
        got, said = copy.deepcopy(checked["problems"]), checked["problems"]
        for g, w in zip(got, want):
            for name in ("problem", "fix"):     # an expectation that ends in ... is the start of the text
                if w[name].endswith("...") and g[name].startswith(w[name][:-3]):
                    g[name] = w[name]
        out += differ("refused %s" % case["id"], got, want)
        printed = draft.render(checked)
        out += ["refused %s: the preview does not print %r" % (case["id"], text)
                for p in said for text in ("  %s: %s" % (p["part"], p["problem"]), "      %s" % p["fix"]) if text not in printed]
        if checked["steps"] and checked["problems"] and "\nWrite " in draft.render(checked):
            out.append("refused %s: the preview still showed lines to write" % case["id"])
        show("  %s\n      %s\n      -> %s" % (case["id"], said[0]["problem"] if said else "NOT REFUSED",
                                            said[0]["fix"] if said else ""))
    return out


def plain(a_draft, said=()):
    """A draft as what it says and nothing else: no line ids, no quotes, and what the user
    said directly as the reason it becomes."""
    out = copy.deepcopy({k: v for k, v in a_draft.items() if k != "reasons"})
    reasons = copy.deepcopy(a_draft.get("reasons") or []) + [
        {"about": s["about"], "text": s["text"], "unsourced": s["where"], "date": s["date"]} for s in said]
    for part in [out.get("question"), out.get("decision")] + reasons + [
            p for name in ("options", "guesses", "next") for p in out.get(name) or []]:
        if part:
            part.pop("line", None)
            part.pop("quote", None)
    out["reasons"] = sorted(reasons, key=lambda r: (r["about"], r["text"]))
    return out


def note_file(root, want, stages):
    """What the note's file must hold after the writes of `stages`, and the id of each of
    its lines by the key of its part. The ids are hashes of the file's own lines."""
    path = os.path.join(root, "vaults", want["path"])
    with open(path) as f:
        text = f.read()
    planned = [pair for stage in stages for pair in want[stage]]
    lines = [l for l in text.splitlines() if l.startswith("- [")]
    ids = {key: line_id(line) for (key, _), line in zip(planned, lines)}
    expected = want["head"] + "".join(filled(template, ids) + "\n" for _, template in planned)
    return differ("the file %s" % want["path"], unstamped(text).splitlines(), expected.splitlines()), ids


def juniper(binary, root, scenario, expected, show, found_out, problems):
    first, second, third = scenario["first"], scenario["second"], scenario["third"]
    want = expected["scenario"]
    seed(binary, root, scenario)
    sources = on_disk(root)

    show("== The first assistant previews its draft ==\n")
    with session(binary, root, first) as client:
        for title in first["reads"]:        # what else its session looked at, and cites nowhere
            client.must("read", vault=first["draft"]["vault"], note=title)
        checked = draft.check(client, first["draft"])
        text = draft.render(checked, record.Memory(client))
        show(text)
    problems += shown("first preview", text, planned(want["file"]["first"][:-1], {}),
                      [want["file"]["first"][-1][1].split(" [[")[0]])
    problems += whole("first preview", text, want["shown"]["first preview"], root)
    problems += differ("first preview, problems", checked["problems"], [])
    problems += differ("first preview, unknown", checked["missing"], first["unknown_before_asking"])
    problems += differ("the files after a preview", on_disk(root), sources)

    show("\n== Drafts it would be refused ==\n")
    bases = {"first": first["draft"]}
    problems += refusals(binary, root, first, bases, [c for c in expected["refused"] if c["stage"] == "first"], {}, show)
    problems += differ("the files after the refused drafts", on_disk(root), sources)

    show("\n== Alice gives the reason, and it writes ==\n")
    with session(binary, root, first, may_write=True) as client:
        for title in first["reads"]:
            client.must("read", vault=first["draft"]["vault"], note=title)
        checked = draft.check(client, first["draft"], first["said"])
        with_reason = draft.render(checked, record.Memory(client))
        show(with_reason + "\n")       # the very text that is compared with the answer key below
        problems += shown("the preview with Alice's reason", with_reason, planned(want["file"]["first"], {}))
        problems += whole("the preview with Alice's reason", with_reason, want["shown"]["preview with the reason"], root)
        problems += differ("first write, unknown", checked["missing"], first["unknown_after_asking"])
        done = draft.write(client, checked, first["model"])
        show("wrote %d lines to %s %s in %d calls" % (len(done["written"]), done["vault"], done["note"], len(checked["steps"])))
        again = draft.check(client, first["draft"], first["said"])
        problems += differ("the same draft again plans nothing", (again["steps"], again["problems"]), ([], []))
    differs, ids = note_file(root, want["file"], ["first"])
    problems += differs

    show("\n== The second assistant, with no chat in common, finds the record ==\n")
    with session(binary, root, second) as client:
        places, near = record.find(client, second["find"])
        problems += differ("found by the second assistant", (places, near),
                           ([[first["draft"]["vault"], first["draft"]["note"]]], False))
        found = record.read_note(client, *places[0], today=scenario["today"]) if places else None
        if found is None:
            return
        problems += differ("the records with the second assistant's words", record.holding(found, second["find"]), [1])
        problems += differ("words with a hyphen are one word", record.holding(found, second["find_other"]), [])
        show(record.render(found))
        problems += whole("the record as the second assistant reads it", record.render(found), want["shown"]["written"], root)
        found_out["written"] = record.outline(found)
        problems += differ("the record as the second assistant reads it", found_out["written"], want["written"])
        problems += against_files("second assistant", root, found)
        problems += differ("the model and client behind each line", authors(found), written_by(want, want["authors"]["written"]))
        exported = record.as_draft(found)
        problems += differ("the record as a draft", exported, json.loads(filled(json.dumps(want["exported"]), ids)))
        # The round trip: what the second assistant gets back says what the first one put in.
        problems += differ("the round trip", plain(exported), plain(first["draft"], first["said"]))
        edited, bases["exported"] = copy.deepcopy(exported), exported
        for part, change in second["edit"].items():
            edited[part].update(change)
        checked = draft.check(client, edited)
        show("\n== It changes the decision in that draft, and previews ==\n")
        show(draft.render(checked, record.Memory(client)))
        problems += shown("second preview", draft.render(checked, record.Memory(client)), planned(want["file"]["correction"], ids))
        problems += whole("second preview", draft.render(checked, record.Memory(client)), want["shown"]["second preview"], root)
    problems += differ("second preview, problems", checked["problems"], [])
    problems += differ("second preview, unknown", checked["missing"], second["unknown"])
    problems += differ("second preview, writes", [[i["state"] for i in checked["items"] if i["key"] in step]
                                                  for step in checked["steps"]], [["replace"]])
    show("\n== Drafts it would be refused ==\n")
    bases["edited"] = edited
    problems += refusals(binary, root, second, bases, [c for c in expected["refused"] if c["stage"] == "second"], ids, show)
    problems += differ("the files before the correction", note_file(root, want["file"], ["first"])[0], [])

    with session(binary, root, second, may_write=True) as client:
        done = draft.write(client, draft.check(client, edited), second["model"])
    differs, ids = note_file(root, want["file"], ["first", "correction"])
    problems += differs

    show("\n== A later session reads the latest record ==\n")
    with session(binary, root, third) as client:
        places, near = record.find(client, third["find"])
        problems += differ("found by the later session", (places, near),
                           ([[first["draft"]["vault"], first["draft"]["note"]]], False))
        before = record.read_note(client, first["draft"]["vault"], first["draft"]["note"], today=scenario["today"])
        # Words no record holds together: the server answers with what is nearest, and says so.
        problems += differ("words that no decision record holds", (
            record.find(client, third["find_nothing"]), record.holding(before, third["find_nothing"])),
            ([[[first["draft"]["vault"], first["draft"]["note"]]], True], []))
        show(record.render(before))
        problems += whole("the record after the correction", record.render(before), want["shown"]["corrected"], root)
        # The corrected record as a draft: Friday with no reason of its own, and nothing left to write.
        problems += differ("the model and client behind each line, after the correction", authors(before),
                           written_by(want, want["authors"]["corrected"]))
        try:
            again = record.as_draft(before)
            problems += differ("the corrected record as a draft", again,
                               json.loads(filled(json.dumps(want["corrected_exported"]), ids)))
            rechecked = draft.check(client, again)
            problems += differ("the corrected record as a draft, checked", (
                rechecked["problems"], rechecked["steps"], rechecked["missing"]), ([], [], second["unknown"]))
        except Stop as why:
            problems.append("the corrected record as a draft: %s" % why)
        # A word that only the correction has, and one that only the follow-up has, find the record too.
        for words in third["find_by_part"]:
            problems += differ("found by %r" % words, (record.find(client, words), record.holding(before, words)),
                               ([[[first["draft"]["vault"], first["draft"]["note"]]], False], [1]))
    found_out["corrected"] = record.outline(before)
    problems += differ("the record after the correction", found_out["corrected"], want["corrected"])
    problems += against_files("later session", root, before)
    show("\n== A draft made before the correction is refused now ==\n")
    problems += refusals(binary, root, third, bases, [c for c in expected["refused"] if c["stage"] == "third"], ids, show)

    index = os.path.join(root, "index")
    if not os.listdir(index):
        raise Stop("%s is empty: there is no index to delete" % index)
    shutil.rmtree(index)
    sync(binary, root)
    with session(binary, root, second) as client:
        after = record.read_note(client, first["draft"]["vault"], first["draft"]["note"], today=scenario["today"])
    problems += differ("the record after the index was deleted and rebuilt", after, before)
    files = on_disk(root)
    problems += differ("the sources at the end", {p: files.get(p) for p in sources}, sources)
    problems += differ("the notes at the end", sorted(set(files) - set(sources)), [want["file"]["path"]])


# ---- the two memories written before the convention


def handoff(binary, root, scenario, expected, show, found_out, problems):
    """The memory of the handoff evaluation (issue #379): its case, written here the way
    its own sessions write it, one server for each, with no pointer but the correction's."""
    with open(os.path.join(HANDOFF, "case.json")) as f:
        case = json.load(f)
    config = "schema = 2\norganisation = %s\n" % json.dumps(case["organisation"])
    for name, person in case["people"].items():
        config += "\n[people.%s]\nteams = %s\n" % (name, json.dumps(person["teams"]))
    for name, agent in case["agents"].items():
        config += "\n[agents.%s]\nkind = %s\nowner = %s\n" % (name, json.dumps(agent["kind"]), json.dumps(agent["owner"]))
    seed(binary, root, {"config": config, "sources": [dict(s, vault=case["vault"]) for s in case["sources"]]})
    titles, ids = {}, {}
    for part in case["sessions"]:
        who = {"chain": part["for"] + [part["as"]], "client": [part["client"]["name"], part["client"]["version"]]}
        with session(binary, root, who, may_write=True) as client:
            for write in part["writes"]:
                args = {"vault": case["vault"], "note": write["note"]}
                titles.setdefault(write["note"], write.get("title"))
                ok, before = client.call("read", **args)
                if ok:
                    args["expected_checksum"] = before["loc"]["checksum"]
                else:
                    args.update(title=write["title"], type=write["type"])
                if part.get("model"):
                    args["model"] = part["model"]
                args["observations"] = [{
                    "category": l["category"], "provenance": l["provenance"], "date": l["date"], "sources": l["sources"],
                    "text": l["text"].replace("{replaces}", "[[%s#^%s]]" % (titles[write["note"]], ids.get(l.get("replaces")))),
                } for l in write["lines"]]
                done = client.must("note_append", **args)
                ids.update({l["key"]: w["line_id"] for l, w in zip(write["lines"], done["written"])})
    who = {"chain": case["reader"]["for"] + [case["reader"]["as"]], "client": ["decision-record-example", "1"]}
    with session(binary, root, who) as client:
        found = record.read_note(client, case["vault"], expected["handoff"]["note"], today=scenario["today"])
        show(record.render(found))
        problems += whole("the handoff memory of #379", record.render(found), expected["handoff"]["shown"], root)
    found_out["handoff"] = record.outline(found)
    # A search finds the note, not the record: which record has the words is worked out here.
    problems += differ("the handoff record with the words", [record.holding(found, w) for w in expected["handoff"]["find"]],
                       list(expected["handoff"]["find"].values()))
    problems += differ("the handoff memory of #379", found_out["handoff"], expected["handoff"]["record"])
    problems += against_files("handoff", root, found)


def git(directory, *args, **more):
    return subprocess.run(["git", "-C", directory, *args], check=True, text=True, stdout=subprocess.PIPE, **more).stdout.strip()


def retries(binary, root, scenario, expected, show, found_out, problems):
    """The pinned decision of issue #398, with its mirror at the revision where the code
    goes against it; then its correction, made by editing the record."""
    want = expected["retries"]
    shutil.copytree(os.path.join(RETRIES, "root"), root)
    with open(os.path.join(root, MARKER), "w") as f:
        f.write("Made by examples/decision-record/run.py from demo/decision/root.\n")
    mirror = os.path.join(root, "mirrors", want["repo"] + ".git")
    os.makedirs(mirror)
    git(mirror, "init", "-q", "--bare", "-b", "main", "--object-format=sha1")
    with open(os.path.join(RETRIES, "history.fi"), "rb") as history:
        git(mirror, "fast-import", "--quiet", "--done", stdin=history)
    git(mirror, "update-ref", "refs/heads/main", want["head"])
    sync(binary, root)
    reader = {"chain": ["person:ines"], "client": ["decision-record-example", "1"]}
    writer = {"chain": ["person:theo"], "client": ["decision-record-example", "1"]}
    with session(binary, root, reader) as client:
        found = record.read_note(client, want["vault"], want["note"], today=scenario["today"])
        show(record.render(found))
        problems += whole("the pinned decision of #398", record.render(found), want["shown"], root)
    found_out["retries"] = record.outline(found)
    problems += differ("the pinned decision of #398", found_out["retries"], want["record"])
    problems += against_files("retries", root, found)

    show("\n== Theo corrects it by editing the record ==\n")
    with session(binary, root, writer, may_write=True) as client:
        edited = record.as_draft(record.read_note(client, want["vault"], want["note"], today=scenario["today"]))
        edited["decision"].update(want["edit"])
        checked = draft.check(client, edited)
        show(draft.render(checked, record.Memory(client)))
        problems += differ("Theo's preview, problems", checked["problems"], [])
        problems += refusals(binary, root, writer, {"edited": edited}, want["refused"], {}, show)
        draft.write(client, checked)
    with session(binary, root, reader) as client:
        found = record.read_note(client, want["vault"], want["note"], today=scenario["today"])
        show("")
        show(record.render(found))
    found_out["retries_corrected"] = record.outline(found)
    problems += differ("the pinned decision, corrected", found_out["retries_corrected"], want["corrected"])
    problems += against_files("retries, corrected", root, found)


PARTS = (("scenario", "# 1. The scenario: a record written, handed over and corrected", juniper),
         ("handoff", "# 2. The memory the handoff evaluation writes (issue #379), read as it is", handoff),
         ("retries", "# 3. The pinned decision of issue #398, read as it is", retries))


def run(binary, show=print, only=None):
    """Every part, or those named, each in a temporary root of its own. Returns the
    records found and how anything differs from expected.json."""
    scenario, expected, found, problems = load("scenario.json"), load("expected.json"), {}, []
    tmp = tempfile.mkdtemp(prefix="exograph-decision-record-")
    try:
        for name, heading, part in PARTS:
            if only is None or name in only:
                show("%s%s\n" % ("\n" if found else "", heading))
                try:
                    part(binary, os.path.join(tmp, name), scenario, expected, show, found, problems)
                except Stop as why:     # what was found until then still counts
                    problems.append("%s stopped: %s" % (name, why))
    finally:
        shutil.rmtree(tmp)
    return found, problems


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", help="default: $EXOGRAPH_BINARY, target/release/exograph, else the one on PATH")
    parser.add_argument("--out", metavar="FILE", help="write the records found, as JSON")
    parser.add_argument("--seed", metavar="DIR", help="make the scenario's root in a new folder, to try decision_record.py on, and stop")
    parser.add_argument("--quiet", action="store_true", help="print only the problems and the verdict")
    args = parser.parse_args()
    binary = record.find_binary(args.binary)
    if args.seed:
        if os.path.exists(args.seed):
            sys.exit("%s exists already: give a new folder" % args.seed)
        seed(binary, os.path.abspath(args.seed), load("scenario.json"))
        print("made %s, for person:alice > agent:codex and person:bob > agent:claude-code" % args.seed)
        return 0
    found, problems = run(binary, (lambda *_: None) if args.quiet else print)
    if args.out:
        with open(args.out, "w") as f:
            f.write(record.dump(found) + "\n")
    for problem in problems:
        print("PROBLEM %s" % problem)
    print("\n%s" % ("FAIL" if problems else "PASS"))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
