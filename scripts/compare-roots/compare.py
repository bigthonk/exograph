#!/usr/bin/env python3
"""Compare two snapshots made by snapshot.py. Reads three files and prints a report.

It opens no root, runs nothing, sends nothing and writes no file. Which vault and note of
one root answers to which of the other comes from a map that a person wrote.
Python 3.9 or later, standard library only.
"""

import argparse
import json
import re
import sys

SNAPSHOT = "exograph-root-snapshot/1"
MAP = "exograph-root-map/1"
REPORT = "exograph-root-comparison/1"
SIDES = ("left", "right")
LINEAGE = ("replaced_by", "disputed_by", "endorsed_by")
CLASSES = ("shared", "divergent", "lookalike", "unresolved")

WHY = {
    "one_write": "one write, held by both roots",
    "mapped": "the map says these notes are the same",
    "map_disagrees": "the map says that they are one note",
    "separate_writes": "each root recorded it in a write of its own",
    "no_write_left": "the left root has no write record for it",
    "no_write_right": "the right root has no write record for it",
    "one_write_two_lines": "one write, and the lines differ now",
    "maybe_missing_left": "the left snapshot may not show every later line about it",
    "maybe_missing_right": "the right snapshot may not show every later line about it",
    "not_open_left": "a citation does not open to the left reader",
    "not_open_right": "a citation does not open to the right reader",
    "same_bytes": "the same bytes",
    "same_path_only": "the same path, and different bytes",
}


class Bad(Exception):
    """An input is not what it should be. Nothing was compared."""


# ---- reading the inputs ----

VAULT = re.compile(r"(?:org|(?:team|person|agent)/[a-z0-9][a-z0-9-]*)\Z")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")
WRITE = re.compile(r"[0-9a-f]{12}\.[0-9]+\Z")


def text(value):
    return isinstance(value, str) and value != ""


def like(pattern):
    return lambda value: isinstance(value, str) and pattern.match(value) is not None


def count(value):
    return type(value) is int and value >= 0


def number(value):
    return type(value) is int and value >= 1


def or_null(test):
    return lambda value: value is None or test(value)


def each(test):
    return lambda value: isinstance(value, list) and all(test(v) for v in value)


def fields(**tests):
    return lambda value: (isinstance(value, dict) and value.keys() == tests.keys()
                          and all(test(value[name]) for name, test in tests.items()))


def once(test, key):
    """A list whose items all differ in `key`."""
    return lambda value: each(test)(value) and len({key(v) for v in value}) == len(value)


BY = each(fields(note=text, line=number, digest=like(DIGEST)))
LINE = fields(
    line=number, digest=like(DIGEST), words=like(DIGEST), category=text,
    provenance=or_null(text), effective=each(text), said=or_null(text),
    write=or_null(like(WRITE)), code=each(text), unopened=count,
    documents=each(fields(vault=like(VAULT), note=text, checksum=like(DIGEST))),
    replaced_by=BY, disputed_by=BY, endorsed_by=BY,
    hidden=fields(replaced_by=count, disputed_by=count, endorsed_by=count))
NOTE = fields(note=text, checksum=like(DIGEST), lines=once(LINE, lambda v: v["line"]))
IS_SNAPSHOT = fields(
    format=lambda v: v == SNAPSHOT, root=text, reader=each(text), under=each(text), skipped=count,
    vaults=once(fields(
        vault=like(VAULT), open=lambda v: type(v) is bool, notes=once(NOTE, lambda v: v["note"])),
        lambda v: v["vault"]))
PLACE = fields(vault=like(VAULT), note=text)
IS_MAP = fields(
    format=lambda v: v == MAP, left=text, right=text,
    vaults=each(fields(left=like(VAULT), right=like(VAULT))),
    notes=each(fields(left=PLACE, right=PLACE)))


def unique(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ValueError("a name appears twice in one object")
    return found


def load(path, test, what):
    try:
        with open(path, "rb") as file:
            value = json.loads(file.read().decode("utf-8"), object_pairs_hook=unique)
    except (OSError, ValueError, RecursionError) as error:
        raise Bad("cannot read %s: %s" % (shown(path), error))
    if not test(value):
        raise Bad("%s is not %s" % (shown(path), what))
    return value


def check_map(mapping, left, right):
    if left["root"] == right["root"]:
        raise Bad("both snapshots call their root %s. Give each root a name of its own"
                  % shown(left["root"]))
    for side, snapshot in zip(SIDES, (left, right)):
        if mapping[side] != snapshot["root"]:
            raise Bad("the map's %s root is %s, and the %s snapshot is of %s"
                      % (side, shown(mapping[side]), side, shown(snapshot["root"])))
        vaults = [pair[side] for pair in mapping["vaults"]]
        if len(set(vaults)) != len(vaults):
            raise Bad("the map pairs a %s vault twice" % side)
    pairs = {(p["left"], p["right"]) for p in mapping["vaults"]}
    if not pairs:
        raise Bad("the map pairs no vault")
    for pair in mapping["notes"]:
        if (pair["left"]["vault"], pair["right"]["vault"]) not in pairs:
            raise Bad("the map pairs notes of vaults it does not pair: %s and %s" % (
                shown(pair["left"]["vault"]), shown(pair["right"]["vault"])))


# ---- comparing one pair of vaults ----

def index(lines, key):
    found = {}
    for line in lines:
        found.setdefault(line[key], []).append(line)
    return found


def loc(line):
    """The citation of an observation, as the contract writes one (3.2)."""
    return {"vault": line["vault"], "note": line["note"], "checksum": line["checksum"],
            "lines": [line["line"]] * 2, "line_id": line["digest"][7:19]}


def by_loc(vault, by):
    return {"vault": vault, "note": by["note"], "lines": [by["line"]] * 2,
            "line_id": by["digest"][7:19]}


def no_write(left, right):
    return [why for why, lines in (("no_write_left", left), ("no_write_right", right))
            if any(line["write"] is None for line in lines)]


def one_write(left, right):
    return ({line["write"] for line in left} & {line["write"] for line in right}) - {None}


def is_in(line, records, side):
    return any(line is x for record in records for x in record[side])


class Pair:
    """Two vaults that the map pairs, both open to their readers."""

    def __init__(self, left, right, skipped, mapped):
        self.vaults, self.skipped, self.mapped = (left, right), skipped, mapped
        self.names = (left["vault"], right["vault"])
        self.lines = tuple([
            {**line, "vault": vault["vault"], "note": note["note"], "checksum": note["checksum"]}
            for note in vault["notes"] for line in note["lines"]] for vault in self.vaults)

    def records(self, left, right):
        """Of lines with the same bytes: each record that both sides hold, as (its lines on the
        left, its lines on the right, what says that it is one)."""
        found = []
        for write in sorted(one_write(left, right)):
            found.append(([x for x in left if x["write"] == write],
                          [x for x in right if x["write"] == write], "one_write"))
        mapped = []
        for a, b in sorted(self.mapped):
            ours = [x for x in left if x["note"] == a and not is_in(x, found, 0)]
            theirs = [x for x in right if x["note"] == b and not is_in(x, found, 1)]
            # Where both sides have write ids they differ, and a map cannot make them one.
            if ours and theirs and not (any(x["write"] for x in ours)
                                        and any(x["write"] for x in theirs)):
                mapped.append((ours, theirs, "mapped"))
        return found + mapped

    def record_row(self, left, right, why):
        """One record in both roots: is the same known of it on both sides?"""
        differs, certain, doubts = [], False, []
        for name in LINEAGE:
            said = [{by["digest"]: by for line in lines for by in line[name]}
                    for lines in (left, right)]
            only = [sorted(said[side].keys() - said[1 - side].keys()) for side in (0, 1)]
            if any(only):
                differs.append({"what": name, **{
                    SIDES[side]: [by_loc(self.names[side], said[side][d]) for d in only[side]]
                    for side in (0, 1)}})
            for side, lines in enumerate((left, right)):
                hidden = any(line["hidden"][name] for line in lines)
                lacks = bool(only[1 - side])
                if lacks and not hidden and not self.skipped[side]:
                    certain = True
                elif lacks or hidden:
                    doubts.append("maybe_missing_" + SIDES[side])
        evidence = self.evidence(left, right)
        if evidence["verdict"] in ("partly", "different"):
            differs.append({"what": "documents"})
            certain = True
        doubts += ["not_open_" + side for side in SIDES if evidence["unopened_" + side]]
        verdict = "divergent" if certain else "unresolved" if doubts else "shared"
        return self.row(verdict, [why, *dict.fromkeys(doubts)], left, right, differs)

    def evidence(self, left, right):
        """Whether both cite the same documents and code. Code is compared as cited."""
        sets = [({d["checksum"] for x in lines for d in x["documents"]},
                 {c for x in lines for c in x["code"]}) for lines in (left, right)]
        cited = [docs | code for docs, code in sets]
        unopened = [sum(x["unopened"] for x in lines) for lines in (left, right)]
        both = cited[0] & cited[1]
        if any(unopened):
            verdict = "unknown"
        elif not any(cited):
            verdict = "none"
        elif cited[0] == cited[1]:
            verdict = "same"
        else:
            verdict = "partly" if both else "different"
        return {"verdict": verdict, "both": len(both),
                "left_only": len(cited[0] - both), "right_only": len(cited[1] - both),
                "unopened_left": unopened[0], "unopened_right": unopened[1]}

    def row(self, verdict, why, left, right, differs):
        return {"class": verdict, "why": why, "category": left[0]["category"],
                "left": [loc(x) for x in left], "right": [loc(x) for x in right],
                "differs": differs, "evidence": self.evidence(left, right)}

    def compare_lines(self):
        rows, alone = [], []
        digests = [index(lines, "digest") for lines in self.lines]
        words = [index(lines, "words") for lines in self.lines]
        for digest in digests[0].keys() & digests[1].keys():
            sides = [digests[0][digest], digests[1][digest]]
            found = self.records(*sides)
            rows += [self.record_row(*record) for record in found]
            rest = [[x for x in sides[side] if not is_in(x, found, side)] for side in (0, 1)]
            if any(rest):
                left, right = rest[0] or sides[0], rest[1] or sides[1]
                why = no_write(left, right)
                rows.append(self.row("unresolved" if why else "lookalike",
                                     why or ["separate_writes"], left, right, []))
        for key in words[0].keys() & words[1].keys():
            sides = [words[0][key], words[1][key]]
            new = [[x for x in sides[side] if x["digest"] not in digests[1 - side]]
                   for side in (0, 1)]
            if not any(new):
                continue
            left, right = new[0] or sides[0], new[1] or sides[1]
            differs = [{"what": "provenance"}] if (
                {x["provenance"] for x in left} != {x["provenance"] for x in right}) else []
            if ({(*x["effective"], x["said"]) for x in left}
                    != {(*x["effective"], x["said"]) for x in right}):
                differs.append({"what": "dates"})
            if one_write(left, right):
                verdict, why = "unresolved", ["one_write_two_lines"]
            elif no_write(left, right):
                verdict, why = "unresolved", no_write(left, right)
            else:
                verdict, why = "lookalike", ["separate_writes"]
            rows.append(self.row(verdict, why, left, right, differs))
        for side in (0, 1):
            alone.append([x for x in self.lines[side]
                          if x["digest"] not in digests[1 - side]
                          and x["words"] not in words[1 - side]])
        return rows, alone

    def compare_notes(self):
        """Notes that share a line, their bytes or their path, or that the map pairs."""
        notes = [{n["note"]: n for n in vault["notes"]} for vault in self.vaults]
        digests = [{name: {x["digest"] for x in n["lines"]} for name, n in side.items()}
                   for side in notes]
        found = {pair for pair in self.mapped if pair[0] in notes[0] and pair[1] in notes[1]}
        found |= {(name, name) for name in notes[0].keys() & notes[1].keys()}
        for of in (lambda name, side: digests[side][name],
                   lambda name, side: {notes[side][name]["checksum"]}):
            holders = {}
            for name in notes[1]:
                for key in of(name, 1):
                    holders.setdefault(key, []).append(name)
            found |= {(name, other) for name in notes[0] for key in of(name, 0)
                      for other in holders.get(key, [])}
        rows = []
        for names in found:
            a, b = notes[0][names[0]], notes[1][names[1]]
            left, right = digests[0][names[0]], digests[1][names[1]]
            both, same = left & right, a["checksum"] == b["checksum"]
            linked = {(x["digest"], x["write"]) for x in a["lines"] if x["write"]} & {
                (x["digest"], x["write"]) for x in b["lines"]}
            apart = a["lines"] and b["lines"] and not (
                no_write(a["lines"], b["lines"]) or one_write(a["lines"], b["lines"]))
            if names in self.mapped and apart:
                verdict, why = "lookalike", ["separate_writes", "map_disagrees"]
            elif linked or names in self.mapped:
                verdict = "shared" if same else "divergent"
                why = ["one_write" if linked else "mapped"]
            elif one_write(a["lines"], b["lines"]):
                verdict, why = "unresolved", ["one_write_two_lines"]
            else:
                # A note without observations has no write record either.
                why = [w for w, lines in (("no_write_left", a["lines"]),
                                          ("no_write_right", b["lines"]))
                       if not lines or any(x["write"] is None for x in lines)]
                verdict = "unresolved" if why else "lookalike"
                why = why or ["separate_writes"]
            rows.append({
                "class": verdict, "why": why, "same_bytes": same,
                "same_path": names[0] == names[1],
                "left": {"vault": self.names[0], "note": a["note"], "checksum": a["checksum"]},
                "right": {"vault": self.names[1], "note": b["note"], "checksum": b["checksum"]},
                "lines": {"both": len(both), "left_only": len(left - both),
                          "right_only": len(right - both)}})
        return rows, [[n for name, n in notes[side].items() if name not in {f[side] for f in found}]
                      for side in (0, 1)]

    def compare_documents(self):
        """The documents that lines of both sides cite. Only bytes make two of them one."""
        cited = [{(d["vault"], d["note"], d["checksum"]) for x in lines for d in x["documents"]}
                 for lines in self.lines]
        rows = []

        def place(document):
            return dict(zip(("vault", "note", "checksum"), document))

        for checksum in {d[2] for d in cited[0]} & {d[2] for d in cited[1]}:
            rows.append({"class": "shared", "why": ["same_bytes"], **{
                SIDES[side]: [place(d) for d in sorted(cited[side]) if d[2] == checksum]
                for side in (0, 1)}})
        for a in cited[0]:
            for b in cited[1]:
                if a[1] == b[1] and a[2] != b[2]:
                    rows.append({"class": "unresolved", "why": ["same_path_only"],
                                 "left": [place(a)], "right": [place(b)]})
        return rows


# ---- the report ----

def in_order(rows):
    return sorted(rows, key=lambda row: (CLASSES.index(row["class"]),
                                         json.dumps([row["left"], row["right"]], sort_keys=True)))


def compare(left, right, mapping, one_sided=False):
    snapshots = (left, right)
    held = [{v["vault"]: v for v in s["vaults"]} for s in snapshots]
    gaps, vaults = [], []
    for side, snapshot in zip(SIDES, snapshots):
        if snapshot["skipped"]:
            gaps.append({"side": side, "what": "skipped_files", "count": snapshot["skipped"]})
    for side in (0, 1):
        mapped = {pair[SIDES[side]] for pair in mapping["vaults"]}
        for vault in sorted(held[side].keys() - mapped):
            gaps.append({"side": SIDES[side], "what": "vault_not_mapped", "vault": vault})
    for names in sorted((p["left"], p["right"]) for p in mapping["vaults"]):
        row = {"left": names[0], "right": names[1], "compared": True}
        for side in (0, 1):
            vault = held[side].get(names[side])
            if vault is None or not vault["open"]:
                row["compared"] = False
                gaps.append({"side": SIDES[side], "vault": names[side],
                             "what": "vault_not_in_snapshot" if vault is None else "vault_not_open"})
        pairs = {(p["left"]["note"], p["right"]["note"]) for p in mapping["notes"]
                 if (p["left"]["vault"], p["right"]["vault"]) == names}
        if row["compared"]:
            for side in (0, 1):
                notes = {n["note"] for n in held[side][names[side]]["notes"]}
                for note in sorted({p[side] for p in pairs} - notes):
                    gaps.append({"side": SIDES[side], "what": "mapped_note_not_in_snapshot",
                                 "vault": names[side], "note": note})
            pair = Pair(held[0][names[0]], held[1][names[1]],
                        [s["skipped"] for s in snapshots], pairs)
            for side in (0, 1):
                for what, number in (
                        ("citations_not_open", sum(x["unopened"] for x in pair.lines[side])),
                        ("later_lines_not_shown",
                         sum(sum(x["hidden"].values()) for x in pair.lines[side]))):
                    if number:
                        gaps.append({"side": SIDES[side], "what": what, "vault": names[side],
                                     "count": number})
            lines, lines_alone = pair.compare_lines()
            notes, notes_alone = pair.compare_notes()
            row.update(lines=in_order(lines), notes=in_order(notes),
                       documents=in_order(pair.compare_documents()))
            row["only_in"] = {SIDES[side]: {
                "lines": len(lines_alone[side]), "notes": len(notes_alone[side])}
                for side in (0, 1)}
            if one_sided:
                for side in (0, 1):
                    row["only_in"][SIDES[side]].update(
                        line_list=[loc(x) for x in lines_alone[side]],
                        note_list=[{"vault": names[side], "note": n["note"],
                                    "checksum": n["checksum"]} for n in notes_alone[side]])
        vaults.append(row)
    done = [v for v in vaults if v["compared"]]
    return {
        "format": REPORT,
        **{side: {k: s[k] for k in ("root", "reader", "under")}
           for side, s in zip(SIDES, snapshots)},
        "complete": not gaps, "gaps": gaps, "vaults": vaults,
        "totals": {part: {c: sum(row["class"] == c for v in done for row in v[part])
                          for c in CLASSES} for part in ("lines", "notes", "documents")},
    }


GAPS = {
    "skipped_files": "the server skipped %(count)d files somewhere in this reader's vaults",
    "citations_not_open": "%(count)d citations in %(vault)s do not open to this reader",
    "later_lines_not_shown": "%(count)d later lines about lines of %(vault)s are not shown: they are "
                             "outside --under, or do not resolve",
    "vault_not_mapped": "%(vault)s is in the snapshot and not in the map",
    "vault_not_in_snapshot": "%(vault)s is in the map and not in the snapshot",
    "vault_not_open": "%(vault)s is not open to this reader, or there is no such vault",
    "mapped_note_not_in_snapshot": "%(note)s in %(vault)s is in the map and not in the snapshot",
}
LINEAGE_TEXT = {"replaced_by": "replaced by", "disputed_by": "disputed by",
                "endorsed_by": "endorsed by"}
OTHER_TEXT = {"provenance": "provenance tags", "dates": "dates",
              "documents": "documents its citation opens"}
EVIDENCE = {
    "same": "both cite the same evidence",
    "partly": "they share some of their evidence",
    "different": "they cite different evidence",
    "none": "neither cites a document or code",
    "unknown": "a citation does not open, so the evidence cannot be compared",
}


def shown(value):
    """Text from a file, with what a terminal would obey or hide spelled out."""
    return "".join(c if c.isprintable() else c.encode("unicode_escape").decode() for c in value)


def cite(place):
    line = ":%d ^%s" % (place["lines"][0], place["line_id"]) if "lines" in place else ""
    return shown(place["note"]) + line


def cites(places):
    return ", ".join(cite(p) for p in places) or "nothing in this snapshot"


def render(report):
    out = []
    for side in SIDES:
        about = report[side]
        under = ", only under " + ", ".join(map(shown, about["under"])) if about["under"] else ""
        out.append("%-6s %s, read as %s%s" % (
            side, shown(about["root"]), shown(" > ".join(about["reader"])), under))
    out.append("Two separate roots. This compares records and merges none.")
    for vault in report["vaults"]:
        out += ["", "%s = %s" % (vault["left"], vault["right"])]
        if not vault["compared"]:
            out.append("  not compared, see what is missing below")
            continue
        for part in ("lines", "notes", "documents"):
            if vault[part]:
                out.append("  " + part)
            for row in vault[part]:
                left, right = ([row[s]] if isinstance(row[s], dict) else row[s] for s in SIDES)
                out.append("    %-10s %s  =  %s" % (row["class"], cites(left), cites(right)))
                out.append("               " + "; ".join(WHY[w] for w in row["why"]))
                for differs in row.get("differs", []):
                    if differs["what"] in LINEAGE_TEXT:
                        for side in SIDES:
                            if differs[side]:
                                out.append("               only the %s snapshot shows it %s %s" % (
                                    side, LINEAGE_TEXT[differs["what"]], cites(differs[side])))
                    else:
                        out.append("               the %s differ" % OTHER_TEXT[differs["what"]])
                if part == "lines":
                    out.append("               " + EVIDENCE[row["evidence"]["verdict"]])
                if part == "notes":
                    out.append("               %s, %s bytes, %d lines in both, %d only left, "
                               "%d only right" % (
                                   "same path" if row["same_path"] else "other path",
                                   "same" if row["same_bytes"] else "other",
                                   *(row["lines"][k] for k in ("both", "left_only", "right_only"))))
        for side in SIDES:
            only = vault["only_in"][side]
            out.append("  only in the %s snapshot: %d lines, %d notes" % (
                side, only["lines"], only["notes"]))
            for place in only.get("line_list", []) + only.get("note_list", []):
                out.append("    " + cite(place))
    out += ["", "What is only in one snapshot was not seen in the other. That does not say it was "
            "deleted, or that it never existed there."]
    if report["complete"]:
        out.append("No known gaps. A reader is never told about a vault that is closed to them.")
    else:
        out.append("INCOMPLETE:")
        for gap in report["gaps"]:
            out.append("  %-6s %s" % (gap["side"], GAPS[gap["what"]] % {
                k: shown(v) if isinstance(v, str) else v for k, v in gap.items()}))
    for part, totals in report["totals"].items():
        out.append("%-10s %s" % (part, ", ".join("%d %s" % (totals[c], c) for c in CLASSES)))
    return "\n".join(out) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("left", help="a snapshot")
    parser.add_argument("right", help="the other snapshot")
    parser.add_argument("--map", required=True, help="which vaults and notes answer to each other")
    parser.add_argument("--one-sided", action="store_true",
                        help="also list what only one snapshot holds")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        left = load(args.left, IS_SNAPSHOT, "a snapshot of snapshot.py")
        right = load(args.right, IS_SNAPSHOT, "a snapshot of snapshot.py")
        mapping = load(args.map, IS_MAP, "a map as the README describes one")
        check_map(mapping, left, right)
    except Bad as bad:
        print("compare: %s" % bad, file=sys.stderr)
        return 2
    report = compare(left, right, mapping, args.one_sided)
    if args.json:
        json.dump(report, sys.stdout, indent=1, sort_keys=True)
        print()
    else:
        sys.stdout.write(render(report))
    return 0 if report["complete"] else 1


if __name__ == "__main__":
    sys.exit(main())
