#!/usr/bin/env python3
"""Compare two snapshots made by snapshot.py. Reads three files and prints a report.

It opens no root, runs nothing, sends nothing and writes no file. Which vault and note of
one root answers to which of the other comes from a map that a person wrote.
Python 3.9 or later, standard library only.
"""

import argparse
import collections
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
    "alike_later": "later lines are the same on both sides, and may not be the same records",
    "some_alike_later": "some later lines are the same on both sides, and may not be the same "
                        "records",
    "lost_left": "in the left root it points at no line, or its pointer does not resolve",
    "lost_right": "in the right root it points at no line, or its pointer does not resolve",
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


BY = each(fields(note=text, line=number))
LINE = fields(
    line=number, digest=like(DIGEST), words=like(DIGEST), category=text,
    provenance=or_null(text), effective=each(text), said=or_null(text),
    write=or_null(like(WRITE)), code=each(text), unopened=count,
    documents=each(fields(vault=like(VAULT), note=text, checksum=like(DIGEST))),
    replaced_by=BY, disputed_by=BY, endorsed_by=BY, lost=count,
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


def refers_within(snapshot):
    """Whether every later line that a line names is itself in the snapshot."""
    for vault in snapshot["vaults"]:
        held = {(note["note"], line["line"]) for note in vault["notes"] for line in note["lines"]}
        if any((by["note"], by["line"]) not in held for note in vault["notes"]
               for line in note["lines"] for name in LINEAGE for by in line[name]):
            return False
    return True


def is_snapshot(value):
    return IS_SNAPSHOT(value) and refers_within(value)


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
    for side in SIDES:
        notes = [(p[side]["vault"], p[side]["note"]) for p in mapping["notes"]]
        if len(set(notes)) != len(notes):
            raise Bad("the map pairs a %s note twice" % side)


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


def no_write(left, right):
    return [why for why, lines in (("no_write_left", left), ("no_write_right", right))
            if any(line["write"] is None for line in lines)]


def one_write(left, right):
    return ({line["write"] for line in left} & {line["write"] for line in right}) - {None}


def cited(line):
    return {d["checksum"] for d in line["documents"]} | set(line["code"])


class Pair:
    """Two vaults that the map pairs, both open to their readers."""

    def __init__(self, left, right, skipped, mapped):
        self.vaults, self.skipped, self.mapped = (left, right), skipped, mapped
        self.names = (left["vault"], right["vault"])
        self.lines = tuple([
            {**line, "vault": vault["vault"], "note": note["note"], "checksum": note["checksum"]}
            for note in vault["notes"] for line in note["lines"]] for vault in self.vaults)
        self.at = tuple({(x["note"], x["line"]): x for x in lines} for lines in self.lines)
        self.digests = tuple(index(lines, "digest") for lines in self.lines)
        self.records = self.find_records()

    def find_records(self):
        """Every record that both sides hold, as (its lines on the left, its lines on the right,
        what says that it is one). A line gets the number of its record, or None."""
        records, mates = [], dict(self.mapped)  # check_map: each note is paired once
        for lines in self.lines:
            for line in lines:
                line["record"] = None

        def add(left, right, why):
            for line in left + right:
                line["record"] = len(records)
            records.append((left, right, why))

        for digest in sorted(self.digests[0].keys() & self.digests[1].keys()):
            left, right = self.digests[0][digest], self.digests[1][digest]
            for write in sorted(one_write(left, right)):
                add([x for x in left if x["write"] == write],
                    [x for x in right if x["write"] == write], "one_write")
            for names in sorted((x["note"], mates[x["note"]]) for x in left if x["note"] in mates):
                pair = [[x for x in lines if x["note"] == name]
                        for lines, name in zip((left, right), names)]
                # With several equal lines in a note, a map does not say which is which. Where
                # both have a write id the ids differ, and a map cannot make them one. A line that
                # was matched by its write id stays with that record.
                if ([len(lines) for lines in pair] == [1, 1] and no_write(*pair)
                        and all(line["record"] is None for lines in pair for line in lines)):
                    add(*pair, "mapped")
        return records

    def record_row(self, left, right, why):
        """One record in both roots: is the same known of it on both sides?"""
        differs, certain, doubts, found = [], False, [], []
        for name in LINEAGE:
            later = [list({(by["note"], by["line"]): self.at[side][by["note"], by["line"]]
                           for line in lines for by in line[name]}.values())
                     for side, lines in enumerate((left, right))]
            found.append((name, *self.unmatched(*later)))
        # Equal later lines that may be other records are a doubt. They are "the later lines"
        # only when no later line of any kind is listed as one that the other side cannot match.
        alike_how = "some_alike_later" if any(groups for _, groups, _ in found) else "alike_later"
        for name, groups, alike in found:
            if alike:
                doubts.append(alike_how)
            for counted, *sides in groups:
                differs.append({"what": name, "alike": counted, "left": [loc(x) for x in sides[0]],
                                "right": [loc(x) for x in sides[1]]})
            only = [[x for group in groups for x in group[1 + side]] for side in (0, 1)]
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
        for side, lines in zip(SIDES, (left, right)):
            if any(line["lost"] for line in lines):
                doubts.append("lost_" + side)
            if evidence["unopened_" + side]:
                doubts.append("not_open_" + side)
        verdict = "divergent" if certain else "unresolved" if doubts else "shared"
        return self.row(verdict, [why, *dict.fromkeys(doubts)], left, right, differs)

    @staticmethod
    def unmatched(left, right):
        """Of the later lines of each side, those the other side has no counterpart for, and
        whether some lines may be counterparts and are not known to be. They come in groups of
        (counted, left lines, right lines). The first group, if any, has the lines that surely
        have no counterpart. A doubt is about equal lines only, so each digest whose lines can
        be paired in part is a group of its own, with `counted` set: not every line of a side in
        it has a counterpart, and which one has none is not known."""
        only, groups, alike = [[], []], [], False
        records = [{x["record"] for x in lines} for lines in (left, right)]
        for side, lines in enumerate((left, right)):
            only[side] = [x for x in lines
                          if x["record"] is not None and x["record"] not in records[1 - side]]
        rest = [index([x for x in lines if x["record"] is None], "digest")
                for lines in (left, right)]
        for digest in sorted(rest[0].keys() | rest[1].keys()):
            sides = [found.get(digest, []) for found in rest]
            # Two lines without a common record can be one only if a write id is missing. This
            # many pairs can be made, each line used once.
            without = [sum(x["write"] is None for x in lines) for lines in sides]
            having = [len(lines) - n for lines, n in zip(sides, without)]
            first, second = min(having[0], without[1]), min(having[1], without[0])
            pairs = first + second + min(without[0] - second, without[1] - first)
            over = [lines if len(lines) > pairs else [] for lines in sides]
            if pairs == 0:
                for side in (0, 1):
                    only[side] += over[side]
            else:
                alike = True
                if any(over):
                    groups.append((True, *over))
        return ([(False, *only)] if any(only) else []) + groups, alike

    def evidence(self, left, right):
        """Whether both cite the same documents and code. Code is compared as cited."""
        kinds = [{frozenset(cited(x)) for x in lines} for lines in (left, right)]
        sets = [set().union(*kind) for kind in kinds]
        unopened = [sum(x["unopened"] for x in lines) for lines in (left, right)]
        both = sets[0] & sets[1]
        # The same bytes behind other paths can be a renamed document. One path with other bytes
        # is not, even when the documents only changed places.
        paths = [{(d["note"], d["checksum"]) for x in lines for d in x["documents"]}
                 for lines in (left, right)]
        moved = any(a[0] == b[0] and a[1] != b[1] for a in paths[0] for b in paths[1])
        if any(unopened):
            verdict = "unknown"
        elif not any(sets):
            verdict = "none"
        elif any(len(kind) > 1 for kind in kinds):
            verdict = "mixed"
        elif sets[0] == sets[1] and not moved:
            verdict = "same"
        else:
            verdict = "partly" if both else "different"
        return {"verdict": verdict, "both": len(both),
                "left_only": len(sets[0] - both), "right_only": len(sets[1] - both),
                "unopened_left": unopened[0], "unopened_right": unopened[1]}

    @staticmethod
    def stands(ours, theirs):
        """How a line of the left stands to a line of the right with the same words, when the
        two are not one record. A line is given as (whether it is in no record, its write id).
        The class and why, or None for two lines that each have their row as part of a record
        that both roots hold."""
        if not (ours[0] or theirs[0]):
            return None
        if ours[1] is None or theirs[1] is None:
            return ("unresolved", *(why for why, line in (
                ("no_write_left", ours), ("no_write_right", theirs)) if line[1] is None))
        if ours[1] == theirs[1]:
            return "unresolved", "one_write_two_lines"  # with equal bytes they are a record
        return "lookalike", "separate_writes"

    def other_rows(self, left, right):
        """Rows for the lines with one text that are not one record of both sides. Every pair of
        a left and a right line is in one row, unless both lines are part of a record: a line
        that is in no record meets every line of the other side, whatever else is there. Lines
        are in one row when they stand alike to every line of the other side. So no row mixes
        lines that are known to be apart with lines of which that cannot be told."""
        def kind(line):
            return line["record"] is None, line["write"]

        kinds = [list(dict.fromkeys(kind(x) for x in lines)) for lines in (left, right)]
        alike = ({k: tuple(self.stands(k, other) for other in kinds[1]) for k in kinds[0]},
                 {k: tuple(self.stands(other, k) for other in kinds[0]) for k in kinds[1]})
        groups = ({}, {})
        for side, lines in enumerate((left, right)):
            for line in lines:
                groups[side].setdefault(alike[side][kind(line)], []).append(line)
        rows = []
        for ours in groups[0].values():
            for theirs in groups[1].values():
                how = self.stands(kind(ours[0]), kind(theirs[0]))
                if how:
                    both, differs = ours + theirs, []
                    if len({x["provenance"] for x in both}) > 1:
                        differs.append({"what": "provenance"})
                    if len({(*x["effective"], x["said"]) for x in both}) > 1:
                        differs.append({"what": "dates"})
                    rows.append(self.row(how[0], list(how[1:]), ours, theirs, differs))
        return rows

    def row(self, verdict, why, left, right, differs):
        return {"class": verdict, "why": why, "category": left[0]["category"],
                "left": [loc(x) for x in left], "right": [loc(x) for x in right],
                "differs": differs, "evidence": self.evidence(left, right)}

    def compare_lines(self):
        rows = [self.record_row(*record) for record in self.records]
        words = [index(lines, "words") for lines in self.lines]
        for key in words[0].keys() & words[1].keys():
            rows += self.other_rows(words[0][key], words[1][key])
        # A line in no record has a row with every line of the other side that has its words.
        alone = [[x for x in self.lines[side]
                  if x["record"] is None and x["words"] not in words[1 - side]]
                 for side in (0, 1)]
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
            same = a["checksum"] == b["checksum"]
            left, right = (collections.Counter(x["digest"] for x in n["lines"]) for n in (a, b))
            both = sum((left & right).values())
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
                "lines": {"both": both, "left_only": len(a["lines"]) - both,
                          "right_only": len(b["lines"]) - both}})
        paired = [{names[side] for names in found} for side in (0, 1)]
        return rows, [[n for name, n in notes[side].items() if name not in paired[side]]
                      for side in (0, 1)]

    def compare_documents(self):
        """The documents that lines of both sides cite. Only bytes make two of them one."""
        opened = [{(d["vault"], d["note"], d["checksum"]) for x in lines for d in x["documents"]}
                 for lines in self.lines]
        rows = []

        def place(document):
            return dict(zip(("vault", "note", "checksum"), document))

        for checksum in {d[2] for d in opened[0]} & {d[2] for d in opened[1]}:
            rows.append({"class": "shared", "why": ["same_bytes"], **{
                SIDES[side]: [place(d) for d in sorted(opened[side]) if d[2] == checksum]
                for side in (0, 1)}})
        for a in opened[0]:
            for b in opened[1]:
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
        if held[side].keys() - mapped:
            gaps.append({"side": SIDES[side], "what": "vaults_not_mapped",
                         "count": len(held[side].keys() - mapped)})
    for names in sorted((p["left"], p["right"]) for p in mapping["vaults"]):
        row = {"left": names[0], "right": names[1], "compared": True}
        for side in (0, 1):
            vault = held[side].get(names[side])
            if vault is None or not vault["open"]:
                row["compared"] = False
                gaps.append({"side": SIDES[side], "vault": names[side],
                             "what": "vault_not_in_snapshot" if vault is None
                             else "vault_not_open"})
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
                        ("pointers_lost", sum(x["lost"] for x in pair.lines[side])),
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
        # Not what --under names: that may be a note of a vault that is not compared.
        **{side: {"root": s["root"], "reader": s["reader"], "part": bool(s["under"])}
           for side, s in zip(SIDES, snapshots)},
        "complete": not gaps, "gaps": gaps, "vaults": vaults,
        "totals": {part: {c: sum(row["class"] == c for v in done for row in v[part])
                          for c in CLASSES} for part in ("lines", "notes", "documents")},
    }


GAPS = {
    "skipped_files": "the server skipped %(count)d files somewhere in this reader's vaults",
    "citations_not_open": "%(count)d citations in %(vault)s do not open to this reader",
    "pointers_lost": "%(count)d pointers of lines in %(vault)s are missing or do not resolve",
    "later_lines_not_shown": "%(count)d times a line of %(vault)s is named by a later line that is "
                             "outside --under or does not resolve",
    "vaults_not_mapped": "%(count)d vaults of the snapshot are not in the map",
    "vault_not_in_snapshot": "%(vault)s is in the map and not in the snapshot",
    "vault_not_open": "%(vault)s is not open to this reader, or there is no such vault",
    "mapped_note_not_in_snapshot": "%(note)s in %(vault)s is in the map and not in the snapshot",
}
LINEAGE_TEXT = {"replaced_by": "replaced by", "disputed_by": "disputed by",
                "endorsed_by": "endorsed by"}
MORE = ("more than the other,", "more than the other can match,")
OTHER_TEXT = {"provenance": "provenance tags", "dates": "dates",
              "documents": "documents its citation opens"}
EVIDENCE = {
    "same": "both cite the same evidence",
    "partly": "they share some of their evidence",
    "different": "they cite different evidence",
    "mixed": "lines of one side cite different evidence",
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
        out.append("%-6s %s, read as %s%s" % (
            side, shown(about["root"]), shown(" > ".join(about["reader"])),
            ", only the part that --under kept" if about["part"] else ""))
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
                        for side, other in zip(SIDES, reversed(SIDES)):
                            if differs[side]:
                                # Of lines that are alike it is not known which have no
                                # counterpart. With both sides listed, each has more than the
                                # other can match, and that does not say which has more.
                                how = "only" if not differs["alike"] else MORE[bool(differs[other])]
                                out.append("               %s the %s snapshot shows it %s %s" % (
                                    how, side, LINEAGE_TEXT[differs["what"]],
                                    cites(differs[side])))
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
        left = load(args.left, is_snapshot, "a snapshot of snapshot.py")
        right = load(args.right, is_snapshot, "a snapshot of snapshot.py")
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
