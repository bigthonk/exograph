"""List the decisions of a project that a person should look at again, the most pressing first.

It only calls `search`, `links` and `status`. It never writes, and no finding says that a
decision is wrong. README.md explains the order and the words.
"""

import argparse
import datetime
import json
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import unquote

BINARY = Path(__file__).resolve().parents[2] / "rattle/rust/target/debug/exograph"

# The kinds of finding, the most pressing first. The order of the queue is this order.
KINDS = {
    "competing": "Statements that hold on the same day compete, so two readers can act differently.",
    "pointer_missing": "A replacement or objection names a line that is not there, "
                       "so the line it meant may still read as current.",
    "source_missing": "A cited source is not in the vault.",
    "code_unavailable": "The server could not compare the pinned code with the indexed head.",
    "code_gone": "The pinned file or symbol is not at the indexed head. It was renamed, moved or removed.",
    "code_changed": "The pinned symbol has other text at the indexed head.",
    "place_changed": "The pinned lines or file have other text at the indexed head. "
                     "An edit elsewhere in the file can do that.",
    "no_evidence": "The line cites no source and no code, and does not say who decided it.",
}
RANK = {kind: at for at, kind in enumerate(KINDS)}

# Tie breaks for repairs follow the severity of the underlying reference findings.
CHECKS = {
    "pointer_missing": "Check the note and line id in this vault against the intended decision.",
    "source_missing": "Check the source title in this vault and look for a move or rename.",
    "repo_unavailable": "Check the repository id, mirror access and index status before checking pins.",
    "revision_missing": "Check the full commit id and whether this mirror has its history.",
    "code_gone": "Look for a rename, move or removal at the indexed head.",
    "code_changed": "Compare the pinned symbol with its current definition.",
    "place_changed": "Compare the pinned text with the indexed file and check for unrelated edits.",
    "unknown": "Inspect the full citation on this line. For code, confirm the revision and repository status.",
}
REPAIR_RANK = {cause: at for at, cause in enumerate(CHECKS)}

CLAIMS = ["decision", "supersedes", "contradiction"]
PAGE = 100         # lines asked for in one search
SCAN = 2000        # lines read of each of the three groups in `load`
PER_ITEM = 10      # entries of any list inside one item
TEXT = 400         # characters shown of a line
CITED = 2000       # characters shown of an anchor or a source name
MORE_REASONS = 20  # reasons for partial coverage that are listed


class Failed(Exception):
    """The server refused a call."""

    def __init__(self, tool, error):
        super().__init__(f'{tool}: {error["message"]}')
        self.code = error["code"]


def client(binary, root, who):
    """Calls one tool in a process of its own and returns its answer."""
    def call(tool, **params):
        done = subprocess.run([binary, "call", "--root", root, *who, tool, json.dumps(params)],
                              capture_output=True, encoding="utf-8")
        if not done.stdout:
            raise RuntimeError(done.stderr.strip() or f"{tool} returned no answer")
        answer = json.loads(done.stdout)
        if "error" in answer:
            raise Failed(tool, answer["error"])
        if done.returncode:
            raise RuntimeError(done.stderr.strip() or f"{tool} failed")
        return answer
    return call


def was_cut(value):
    """The response cap can cut a nested list, even the anchors of one line."""
    if isinstance(value, dict):
        return value.get("cut") is True or any(map(was_cut, value.values()))
    return isinstance(value, list) and any(map(was_cut, value))


def first_day(date):
    return date and (date + "-01-01"[len(date) - 4:] if len(date) < 10 else date)


def key_of(loc):
    return loc["vault"], loc["note"], loc["line_id"]


def place_of(anchor):
    """What an anchor pins, without the commit."""
    return anchor.rsplit("@", 1)[0]


class Coverage:
    """What was read, and every reason why that may not be all."""

    def __init__(self):
        self.reasons, self.vaults, self.lines = set(), set(), 0

    def partial(self, reason):
        self.reasons.add(reason)


def scan(call, coverage, what, kinds, vault, budget):
    """Every line of these kinds that the caller may read, up to the budget, and whether complete."""
    query = dict(query=".", mode="regex", scope=["notes"], kind=kinds, verbosity="detailed")
    if vault:
        query["vault"] = [vault]
    hits, cursor, limit, complete = [], None, PAGE, True

    def gap_found(reason):
        nonlocal complete
        complete = False
        coverage.partial(reason)

    while True:
        asked = min(limit, budget - len(hits))
        try:
            page = call("search", **query, limit=asked, **({"cursor": cursor} if cursor else {}))
        except Failed as error:
            if error.code != "cursor_expired":
                raise
            gap_found(f"the project changed while its {what} were read, so run this again")
            return hits, complete
        if was_cut(page) and asked > 1:
            limit = asked // 2     # the cursor would pass over what was cut
            continue
        limit = min(PAGE, limit * 2)
        coverage.vaults.update(page.get("vaults", []))
        for gap in ("partial", "skipped", "unindexed"):
            if page.get(gap):
                gap_found(f"the search of {what} was {gap}")
        for hit in page["hits"]:
            if hit.get("line"):
                hits.append(hit)
            else:
                gap_found(f'{where(hit["loc"])} came without its details')
        if was_cut(page):
            for hit in page["hits"]:
                gap_found(f'{where(hit["loc"])} is too long to be read whole')
            if not page["hits"]:
                gap_found(f"one of the {what} is too long to be read")
        cursor = page.get("cursor")
        if not page["more"]:
            return hits, complete
        if not cursor or len(hits) >= budget or not page["hits"]:
            gap_found(f"only the first {len(hits)} {what} were read (see --scan)")
            return hits, complete


class Claim:
    """One observation line, however often its note has it."""

    def __init__(self, hit):
        line = hit["line"]
        self.key = key_of(line["loc"])
        self.vault, self.note, self.id = self.key
        self.numbers = {line["loc"]["lines"][0]}
        self.text = (hit.get("text") or [""])[0]
        self.category, self.provenance = line["category"], line["provenance"]
        self.author = line["author"]
        self.pointers = line["pointers"]
        self.sources, self.anchors = line["sources"], line["anchors"]
        self.unsourced = line.get("unsourced")
        self.replaced_by = sorted({key_of(loc) for loc in line.get("superseded_by", [])})
        valid = line.get("valid") or {}
        self.start, self.end = first_day(valid.get("from")), first_day(valid.get("to"))
        if self.start is None and self.category == "supersedes":
            self.start = first_day(line.get("written"))   # as the server dates it
        self.cut = was_cut(hit)
        self.endorsed_by, self.endorsed_targets, self.endorse_incomplete = [], [], False
        self.replacements, self.unread = [], False   # the lines that replace it, and if any is missing here
        self.state = None

    @property
    def order(self):
        return self.vault, self.note, min(self.numbers), self.id

    @property
    def confirmed(self):
        return self.provenance == "stated" or bool(self.endorsed_by)

    def started(self, on):
        return self.start is None or self.start <= on

    def own_end(self):
        """The end the line gives itself. The server also ends it with its first replacement,
        so where that can be the reason, only what the line says counts."""
        if self.unread or self.end in {other.start for other in self.replacements}:
            written = re.findall(r"@effective\[[0-9-]+,([0-9-]*)\)", self.text)
            return self.end if written and first_day(written[-1]) == self.end else None
        return self.end

    def replaced_on(self, on):
        """The replacements that have started. One without a date ends nothing."""
        return [other for other in self.replacements if other.start and other.start <= on]

    def ended_by(self, on):
        """The replacements that end this line: confirmed, or replaced by such a line in turn.
        A change that was itself replaced before its first day never took effect."""
        return [other for other in self.replaced_on(on) if other.state != "withdrawn"
                and (other.confirmed or other.state == "superseded")]

    def loc(self):
        numbers = sorted(self.numbers)
        out = {"vault": self.vault, "note": self.note, "line": numbers[0], "line_id": self.id}
        if numbers[1:]:
            fill(out, "also_at", numbers[1:])
        return out


def fill(out, name, items):
    """Puts a bounded list into `out`, and how many were left out."""
    out[name] = items[:PER_ITEM]
    if len(items) > PER_ITEM:
        out[name + "_omitted"] = len(items) - PER_ITEM


def claims_of(hits, coverage):
    claims, checksums, changed = {}, {}, False
    for hit in hits:
        loc = hit["line"]["loc"]
        if checksums.setdefault((loc["vault"], loc["note"]), loc["checksum"]) != loc["checksum"]:
            changed = True
            coverage.partial(f'{loc["vault"]}/{loc["note"]} changed while it was read, so run this again')
        claim = Claim(hit)
        if claim.key in claims:
            claims[claim.key].numbers |= claim.numbers
            claims[claim.key].cut |= claim.cut
        else:
            claims[claim.key] = claim
    return claims, changed


def pointed_at(call, coverage, claim, kind, by_id, verify_links=False):
    """The scanned lines that this one points at. Notes can hold the same line, so where the
    id alone does not tell them apart (or a partial scan may have missed a duplicate), the
    server's links do."""
    out, incomplete, named, links_failed = set(), False, None, False
    for pointer in claim.pointers:
        if pointer["type"] != kind:
            continue
        if not pointer["resolved"]:
            incomplete = True
            continue
        if kind == "endorses" and pointer.get("cut"):
            incomplete = True
            continue
        found = by_id.get((claim.vault, pointer["line_id"]), [])
        if not found:
            incomplete = True
            continue
        if len(found) > 1 or (kind == "endorses" and verify_links):
            if named is None and not links_failed:
                try:
                    answer = call("links", vault=claim.vault, note=claim.note, line_id=claim.id,
                                  direction="out", kind=["relation"], limit=200)
                    if answer["more"] or was_cut(answer):
                        raise Failed("links", {"code": "cut", "message": "more links than one answer holds"})
                    named = {key_of(edge["to"]) for edge in answer["edges"]
                             if edge["name"] == kind and "line_id" in edge["to"]}
                except Failed:
                    links_failed = True
                    if kind == "endorses":
                        coverage.partial(f"the links of {where(claim.loc())} could not be read, "
                                         "so this endorsement was not applied")
                    else:
                        coverage.partial(f"the links of {where(claim.loc())} could not be read, "
                                         "so every line it may mean is shown")
            if links_failed:
                incomplete = True
                if kind == "endorses":
                    found = []
            else:
                expected = {key for key in named if key[0] == claim.vault and key[2] == pointer["line_id"]}
                found = [key for key in found if key in expected]
                if not found or len(found) < len(expected):
                    incomplete = True
        out.update(found)
    return sorted(out), incomplete, links_failed


def replacements_first(claims):
    """The claims, each after the lines that replace it, and these too. An id is a hash of the
    line, pointers included, so no line replaces itself, however long the way round."""
    entered, out = set(), []
    for first in claims.values():
        if first.key in entered:
            continue
        entered.add(first.key)
        todo = [(first, iter(first.replacements))]
        while todo:
            claim, ahead = todo[-1]
            other = next((other for other in ahead if other.key not in entered), None)
            if other:
                entered.add(other.key)
                todo.append((other, iter(other.replacements)))
            else:
                out.append(claim)
                todo.pop()
    return out


def settle(claims, on):
    """Gives each claim its state on the day, by the rules of examples/current-answer."""
    for claim in replacements_first(claims):
        sure = [r for r in claim.replacements if r.start and r.confirmed and r.state != "withdrawn"]
        end = claim.own_end()
        if claim.start and any(r.start < claim.start for r in sure):
            claim.state = "withdrawn"
        elif claim.ended_by(on):
            claim.state = "superseded"
        elif end and (end <= on or claim.start and end <= claim.start):
            claim.state = "ended"
        elif not claim.started(on):
            claim.state = "upcoming"
        else:
            claim.state = "active"


def endorses(line, on):
    """A person stated this endorsement, and it holds on the day."""
    return (line.provenance == "stated" and line.author["kind"] == "human"
            and line.start is not None and line.start <= on
            and not (line.end and line.end <= on) and not line.replaced_on(on))


def in_force(claims, pointers, on):
    """The pointers that say which statements compete on the day: those of the lines that have
    started, then those of the lines these point at, and so on back. A change that is still to
    come says nothing yet, unless a line that has started objects to it or replaces it."""
    out, todo = [], [key for key, claim in claims.items() if claim.started(on)]
    reached = set(todo)
    while todo:
        key = todo.pop()
        for tie in pointers[key]:
            if tie[1] == "contradicts" and claims[key].state == "ended":
                continue       # an objection that is over
            out.append(tie)
            if tie[2] not in reached:
                reached.add(tie[2])
                todo.append(tie[2])
    return out


def groups_of(claims, edges):
    """Sets of claims joined by the edges, each in the order of its lines."""
    parent = {key: key for key in claims}

    def top(key):
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    for one, other in edges:
        parent[top(one)] = top(other)
    out = {}
    for claim in sorted(claims.values(), key=lambda c: c.order):
        out.setdefault(top(claim.key), []).append(claim)
    return list(out.values())


def findings_of(claim, rechecked, moved):
    """(kind, what is cited, details) for each thing about this line that asks for a look."""
    for pointer in claim.pointers:
        if pointer["type"] in ("supersedes", "contradicts") and not pointer["resolved"]:
            more = {"cited_cut": True} if pointer.get("cut") else {}
            yield "pointer_missing", f'[[{pointer["target"]}#^{pointer["line_id"]}]]', more
    for source in claim.sources:
        if not source["resolved"]:
            yield "source_missing", source["target"], {"cited_cut": True} if source.get("cut") else {}
    for pin in claim.anchors:
        if pin["drift"] == "none":
            continue
        if pin["drift"] == "changed":
            kind = "code_changed" if pin["basis"] == "symbol" else "place_changed"
        else:
            kind = {"gone": "code_gone", "unresolved": "code_unavailable"}[pin["drift"]]
        more = {"basis": pin["basis"]}
        if pin.get("cut"):
            yield kind, pin["anchor"], {**more, "cited_cut": True}
            continue
        if pin.get("head"):
            more["indexed_head"] = pin["head"]
            if pin["drift"] == "changed":
                more["at_head"] = place_of(pin["anchor"]) + "@" + pin["head"]
        if pin["drift"] != "unresolved" and place_of(pin["anchor"]) in rechecked:
            more["rechecked_by"] = rechecked[place_of(pin["anchor"])]
        elif pin["drift"] == "gone" and pin["anchor"] in moved:
            more["moved_to"], more["rechecked_by"] = moved[pin["anchor"]]
        yield kind, pin["anchor"], more
    if not (claim.sources or claim.anchors or claim.unsourced):
        more = {"rechecked_by": claim.endorsed_by[0].loc()} if claim.endorsed_by else {}
        yield "no_evidence", None, more


def rechecked_places(claim):
    """The code places of the line that a person has endorsed it with, pinned as they are now."""
    out = {}
    for by in claim.endorsed_by:
        for pin in by.anchors:
            if pin["drift"] == "none" and not pin.get("cut"):
                out.setdefault(place_of(pin["anchor"]), by.loc())
    return out


def unique_anchors(claim):
    """Distinct uncut anchors of a line, in file order; None if any anchor was cut."""
    out, seen = [], set()
    for pin in claim.anchors:
        if pin.get("cut"):
            return None
        if pin["anchor"] not in seen:
            seen.add(pin["anchor"])
            out.append(pin)
    return out


def move_proposal(by, claim, old_pin):
    """The single replacement pin that `by` links to `old_pin`, or None if absent or ambiguous."""
    if by.cut or by.unread:
        return None
    anchors = unique_anchors(by)
    if not anchors:
        return None
    old_anchor = old_pin["anchor"]
    claim_places = {place_of(pin["anchor"]) for pin in claim.anchors if not pin.get("cut")}
    if any(pin["anchor"] == old_anchor for pin in anchors):
        others = [pin for pin in anchors if pin["anchor"] != old_anchor]
        if len(others) == 1 and place_of(others[0]["anchor"]) not in claim_places:
            return others[0]
        return None
    if len(anchors) != 1 or by.endorse_incomplete or not by.endorsed_targets:
        return None
    new_pin = anchors[0]
    new_place = place_of(new_pin["anchor"])
    for target in by.endorsed_targets:
        if target.cut:
            return None
        if any(place_of(pin["anchor"]) == new_place for pin in target.anchors):
            return None
        if {pin["anchor"] for pin in target.anchors} != {old_anchor}:
            return None
    return new_pin


def anchor_basis(anchor):
    """The written granularity of an anchor: symbol, lines, or blob (file/commit)."""
    place = place_of(anchor)
    if "#" not in place:
        return "blob"
    fragment = place.split("#", 1)[1]
    return "lines" if re.fullmatch(r"L[0-9]+(-L[0-9]+)?", fragment) else "symbol"


def has_file_path(anchor, heads):
    """True if a blob anchor names a file under its longest configured repository, not a whole commit."""
    place = place_of(anchor)
    if "#" in place or heads is None:
        return False
    location = unquote(place.removeprefix("code://"))
    repo = max((r for r in heads if location == r or location.startswith(r + "/")), key=len, default=None)
    return repo is not None and location.startswith(repo + "/") and bool(location[len(repo) + 1:].strip("/"))


def compatible_shape(old_pin, new_pin, get_heads):
    """True if `new_pin` has the same written granularity as `old_pin` (and a file path for blobs)."""
    basis = old_pin["basis"]
    if anchor_basis(new_pin["anchor"]) != basis:
        return False
    if basis == "blob":
        return anchor_basis(old_pin["anchor"]) == "blob" and has_file_path(new_pin["anchor"], get_heads())
    return True


def valid_replacement(old_pin, new_pin, get_heads):
    """True if `new_pin` is a verified, unchanged replacement at the same granularity."""
    return (new_pin["drift"] == "none" and not new_pin.get("cut") and bool(new_pin.get("head"))
            and new_pin["basis"] == old_pin["basis"] and compatible_shape(old_pin, new_pin, get_heads))


def rechecked_moves(claim, get_heads, moves_complete):
    """Gone pins of an active `claim` reconciled by an unambiguous, current human move endorsement."""
    if (claim.state != "active" or not moves_complete or claim.cut
            or not claim.endorsed_by or any(by.cut for by in claim.endorsed_by)):
        return {}
    out = {}
    for pin in claim.anchors:
        if pin["drift"] != "gone" or pin.get("cut") or not pin.get("head"):
            continue
        anchor = pin["anchor"]
        if anchor in out:
            continue
        proposals = [(by, new_pin) for by in claim.endorsed_by
                     if (new_pin := move_proposal(by, claim, pin)) is not None
                     and compatible_shape(pin, new_pin, get_heads)]
        if not proposals or len({place_of(new_pin["anchor"]) for _, new_pin in proposals}) != 1:
            continue
        for by, new_pin in proposals:
            if valid_replacement(pin, new_pin, get_heads):
                out[anchor] = (new_pin["anchor"], by.loc())
                break
    return out


def listed(rows):
    """One entry for each thing cited, with every line that cites it."""
    out = {}
    for at, (claim, (kind, cited, more)) in enumerate(rows, 1):
        # Two targets shortened by the server can have the same prefix.
        separate = at if more.get("cited_cut") else 0
        found = out.setdefault(
            (RANK[kind], cited or "", more.get("moved_to", ""), json.dumps(more.get("rechecked_by")), separate),
            {"kind": kind, "why": KINDS[kind], "cited": cited, **more, "lines": []})
        if claim.loc() not in found["lines"]:
            found["lines"].append(claim.loc())
    done = []
    for _, found in sorted(out.items(), key=lambda item: item[0]):
        lines = found.pop("lines")
        fill(found, "lines", lines)
        done.append(found)
    return done


def fill_findings(item, findings):
    """Shorten citations only after grouping on the full targets."""
    fill(item, "findings", findings)
    for at, found in enumerate(item["findings"]):
        short = None
        if len(found["cited"] or "") > CITED:
            short = dict(found, cited=found["cited"][:CITED], cited_cut=True)
            short.pop("at_head", None)
        if len(found.get("moved_to") or "") > CITED:
            short = dict(short or found, moved_to=found["moved_to"][:CITED], moved_to_cut=True)
        if short is not None:
            item["findings"][at] = short


def shown(claim, on):
    text = claim.text
    out = {**claim.loc(), "state": claim.state, "text": text[:TEXT], "category": claim.category,
           "provenance": claim.provenance, "confirmed": claim.confirmed, "author": claim.author["actor"],
           "from": claim.start}
    if len(text) > TEXT:
        out["text_cut"] = True
    if claim.own_end():
        out["until"] = claim.own_end()
    if claim.replacements:
        fill(out, "replaced_by", [
            {**r.loc(), "from": r.start, "confirmed": r.confirmed, "withdrawn": r.state == "withdrawn",
             "in_effect": bool(r.start) and r.start <= on and r.state != "withdrawn"}
            for r in claim.replacements])
    return out


def competing(active, ties, claims):
    """What makes these statements compete: the pointers that join them, in words."""
    out = {"kind": "competing", "why": KINDS["competing"], "cited": None}
    ties = sorted(ties, key=lambda tie: claims[tie[0]].state != "active")   # those that still speak first
    fill(out, "lines", [claim.loc() for claim in active])
    fill(out, "because", [
        {"line": claims[one].loc(), "does": verb, "to": claims[other].loc(),
         **({"unconfirmed": "nobody stated it, and no person has endorsed it"}
            if verb == "replaces" and not claims[one].confirmed else {}),
         **({"undated": "it has no date, so it ends nothing"}
            if verb == "replaces" and claims[one].start is None else {})}
        for one, verb, other in ties])
    return out


def group_name(group):
    """A decision is known by its first line, which a later replacement does not change."""
    first = min(group, key=lambda claim: (claim.category != "decision", claim.order))
    return first.loc()


def load(call, coverage, on, vault, budget):
    """The claims the caller may read, each with its state, and the pointers between them."""
    # The replacements come first: a decision that is read then has all that was read about it.
    reviews, reviews_complete = scan(call, coverage, "endorsements", ["endorsed"], vault, budget)
    changes, changes_complete = scan(call, coverage, "replacements and objections", CLAIMS[1:], vault, budget)
    decisions, decisions_complete = scan(call, coverage, "decisions", CLAIMS[:1], vault, budget)
    lines, checksum_changed = claims_of(reviews + changes + decisions, coverage)
    # A line about a decision, or the code state it cites, can change while the decisions are read.
    again_reviews, again_reviews_complete = scan(call, coverage, "endorsements", ["endorsed"], vault, budget)
    again_changes, again_changes_complete = scan(
        call, coverage, "replacements and objections", CLAIMS[1:], vault, budget)

    def snapshot(hits):
        return {
            (key_of(hit["loc"]), hit["loc"]["lines"][0], hit["loc"]["checksum"],
             tuple((p.get("type"), p.get("target"), p.get("line_id"), p.get("resolved"), bool(p.get("cut")))
                   for p in hit["line"]["pointers"]),
             tuple(sorted(key_of(loc) for loc in hit["line"].get("superseded_by", []))),
             tuple((pin.get("anchor"), pin.get("drift"), pin.get("basis"), pin.get("head"), bool(pin.get("cut")))
                   for pin in hit["line"]["anchors"]))
            for hit in hits
        }

    first, second = snapshot(reviews + changes), snapshot(again_reviews + again_changes)
    if first != second:
        coverage.partial("endorsements, replacements or objections changed while the notes were read, "
                         "so run this again")
    if not coverage.vaults:
        coverage.partial(f"no vault{f' {vault}' if vault else ''} was read: there is none, or not for this caller")
    notes_complete = check_status(call, coverage)
    coverage.lines = sum(len(claim.numbers) for claim in lines.values())

    by_id = {}
    for key in lines:
        by_id.setdefault((key[0], key[2]), []).append(key)
    for claim in lines.values():
        for key in claim.replaced_by:
            if key in lines:
                claim.replacements.append(lines[key])
            else:
                claim.unread = True
                coverage.partial(f"a line that replaces {where(claim.loc())} was not read, "
                                 "so it is taken as not replaced")
        claim.replacements.sort(key=lambda other: other.order)
    verify_links = not (decisions_complete and changes_complete and reviews_complete and first == second)
    endorse_links_failed = False
    for by in sorted(lines.values(), key=lambda line: line.order):
        if by.category == "endorsed" and endorses(by, on):
            targets, incomplete, failed = pointed_at(
                call, coverage, by, "endorses", by_id, verify_links=verify_links)
            endorse_links_failed |= failed
            by.endorsed_targets = [lines[key] for key in targets if lines[key].category != "endorsed"]
            by.endorse_incomplete = incomplete or any(lines[key].category == "endorsed" for key in targets)
            for key in targets:
                lines[key].endorsed_by.append(by)

    claims = {key: claim for key, claim in lines.items() if claim.category != "endorsed"}
    settle(claims, on)
    pointers = {key: [] for key in claims}
    for key, claim in claims.items():
        for other in claim.replacements:
            if other.key in claims:
                pointers[other.key].append((other.key, "replaces", key))
        contradicted, _, _ = pointed_at(call, coverage, claim, "contradicts", by_id)
        for other in contradicted:
            if other in claims:
                pointers[key].append((key, "contradicts", other))
    moves_complete = (
        notes_complete and reviews_complete and changes_complete
        and again_reviews_complete and again_changes_complete
        and first == second and not checksum_changed and not endorse_links_failed
    )
    return claims, pointers, moves_complete


def about_decisions(claims, pointers):
    """The claims that lead to a decision, or to a line that is not there and may have been one."""
    out = {}
    ties = [(one, other) for ties in pointers.values() for one, _, other in ties]
    for group in groups_of(claims, ties):
        dangling = any(not p["resolved"] and p["type"] != "endorses" for c in group for p in c.pointers)
        if any(claim.category == "decision" for claim in group) or dangling:
            out.update((claim.key, claim) for claim in group)
    return out


def later_lines(claim, on):
    """The lines that ended this one, those that ended them, and so on, by key."""
    out, todo = {}, claim.ended_by(on)
    while todo:
        other = todo.pop()
        if other.key not in out:
            out[other.key] = other
            todo += other.ended_by(on)
    return out


def names_decision(claim, group, on):
    """True if what replaced this line also replaced a decision, or a later line of one, that
    does not come from this line itself."""
    later = later_lines(claim, on)
    for one in group:
        if one.category == "decision":
            for line in [one, *later_lines(one, on).values()]:
                if (line is not claim and line.key not in later
                        and any(other.key in later for other in line.ended_by(on))):
                    return True
    return False


def items_of(group, ties, claims, on, get_heads, moves_complete):
    """The open item of one decision and the one to set aside, or None for either."""
    active = [claim for claim in group if claim.state == "active"]
    now, past = [], []
    for claim in group:
        for found in findings_of(claim, rechecked_places(claim), rechecked_moves(claim, get_heads, moves_complete)):
            is_open = claim.state == "active" and "rechecked_by" not in found[2]
            if found[0] == "pointer_missing" and claim.state == "superseded":
                # What replaced it says nothing of the line it meant, unless that names a decision.
                is_open = bool(active) and not names_decision(claim, group, on)
            (now if is_open else past).append((claim, found))
    findings, work, history = listed(now), None, None
    if len(active) > 1:
        findings.insert(0, competing(active, ties, claims))
    if findings:
        work = {"decision": group_name(group), "findings": findings,
                "kinds": sorted({found["kind"] for found in findings}, key=RANK.get)}
        fill(work, "statements", [shown(claim, on) for claim in active])
        earlier = [claim for claim in group if claim.state != "active"]
        if earlier:
            fill(work, "earlier", [shown(claim, on) for claim in earlier])
    if past:
        history = {"decision": group_name(group)}
        fill_findings(history, listed(past))
        behind = {claim.key: claim for claim, _ in past}
        fill(history, "statements", [shown(claim, on) for claim in behind.values()])
    return work, history


def repository_heads(call, coverage):
    """Concise status omits healthy repositories. Only a complete list identifies absent ones."""
    try:
        status = call("status", verbosity="detailed")
    except Failed:
        coverage.partial("repository details could not be read")
        return None
    heads = {}
    for row in status["repos"]:
        indexed = heads.setdefault(row["repo"], set())
        if row.get("indexed"):
            indexed.add(row["indexed"])
    if was_cut(status) or status["server"].get("config_error") or len(heads) != status["totals"]["repos"]:
        coverage.partial("repository details were incomplete, so unavailable pins are shown separately")
        return None
    return heads


def repair_key(found, vault, heads):
    """Return a cause and its target. Never infer a shared cause from 'unresolved' alone."""
    kind, cited = found["kind"], found["cited"]
    if found.get("cited_cut"):
        return "unknown", vault, cited
    if kind in ("source_missing", "pointer_missing"):
        return kind, vault, cited
    if kind != "code_unavailable":
        return kind, "", place_of(cited)
    place, revision = cited.rsplit("@", 1)
    location = unquote(place.removeprefix("code://").split("#", 1)[0])
    if heads is not None:
        # Contract 4.3 uses the longest configured prefix on segment boundaries.
        repo = max((r for r in heads if location == r or location.startswith(r + "/")),
                   key=len, default="/".join(location.split("/", 3)[:3]))
        head = found.get("indexed_head")
        if not head and not heads.get(repo):
            return "repo_unavailable", "", repo
        # An unresolved short id may be ambiguous. Without a head, the comparison
        # itself may have failed even in an indexed repository.
        if head and head in heads.get(repo, ()) and len(revision) == len(head):
            return "revision_missing", "", f"{repo}@{revision}"
    return "unknown", "", cited


def repairs_of(items, get_heads, skip, limit):
    """Group open citations before either the decision window or the per-item cap."""
    heads = get_heads() if any("code_unavailable" in i["kinds"] for i in items) else None
    groups, affected, count = {}, set(), 0
    for item in items:
        position, decision = item["position"], item["decision"]
        for found in item["findings"]:
            if found["cited"] is None:  # competing statements and no_evidence have no broken target
                continue
            cause, vault, target = repair_key(found, decision["vault"], heads)
            key = cause, vault, target, count + 1 if cause == "unknown" else 0
            members = groups.setdefault(key, {})
            members.setdefault(position, []).append(found)
            affected.add(position)
            count += 1

    def order(key):
        return -len(groups[key]), REPAIR_RANK[key[0]], key

    page = window(sorted(groups, key=order), skip, limit)
    rows = []
    for at, key in enumerate(page["items"], page["skipped"] + 1):
        cause, vault, target, _ = key
        members = groups[key]
        row = {"position": at, "cause": cause, "target": target[:CITED], "next_check": CHECKS[cause],
               "affected": len(members), "findings": sum(map(len, members.values()))}
        if vault:
            row["vault"] = vault
        if len(target) > CITED or any(f.get("cited_cut") for findings in members.values() for f in findings):
            row["target_cut"] = True
        decisions = []
        for position, findings in members.items():
            member = {"position": position, "decision": items[position - 1]["decision"]}
            fill_findings(member, findings)
            decisions.append(member)
        fill(row, "decisions", decisions)
        rows.append(row)
    return {**page, "items": rows, "affected": len(affected), "findings": count}


def report(call, on, vault=None, limit=10, skip=0, budget=SCAN, grouped=False):
    coverage = Coverage()
    claims, pointers, moves_complete = load(call, coverage, on, vault, budget)
    decided = about_decisions(claims, pointers)
    ties = {}
    for tie in in_force(claims, pointers, on):
        ties.setdefault(tie[0], []).append(tie)
    for rows in ties.values():
        rows.sort(key=lambda tie: (tie[1], claims[tie[2]].order))

    cached_heads = []

    def get_heads():
        if not cached_heads:
            cached_heads.append(repository_heads(call, coverage))
        return cached_heads[0]

    open_items, aside, clear, lapsed = [], [], 0, 0
    joined = [(one, other) for key in decided for one, _, other in ties.get(key, [])]
    for group in groups_of(decided, joined):
        work, history = items_of(
            group, [tie for c in group for tie in ties.get(c.key, [])], claims, on, get_heads, moves_complete)
        if work:
            open_items.append(work)
        elif any(claim.category == "decision" for claim in group):
            if any(claim.state == "active" for claim in group):
                clear += 1
            else:
                lapsed += 1
        if history:
            aside.append(history)

    def place(item):
        loc = item["decision"]
        return loc["vault"], loc["note"], loc["line"], loc["line_id"]

    # Which kinds, never how many: the strongest first, then the next strongest.
    open_items.sort(key=lambda item: ([kind not in item["kinds"] for kind in KINDS], place(item)))
    aside.sort(key=place)
    for at, item in enumerate(open_items, 1):
        item["position"] = at
        item["why_here"] = why_here(at, item["kinds"], open_items[at - 2]["kinds"] if at > 1 else None)
    repairs = repairs_of(open_items, get_heads, skip, limit) if grouped else None
    for item in open_items:
        fill_findings(item, item["findings"])
    reasons = sorted(coverage.reasons)
    read = {"complete": not reasons, "reasons": reasons[:MORE_REASONS], "vaults": sorted(coverage.vaults),
            "lines": coverage.lines, "decisions_with_nothing_to_recheck": clear,
            "decisions_with_nothing_in_effect": lapsed,
            "lines_that_name_no_decision": len(claims) - len(decided)}
    if len(reasons) > MORE_REASONS:
        read["reasons_omitted"] = len(reasons) - MORE_REASONS
    return {
        "on": on, "coverage": read,
        "order": {"kinds": list(KINDS), "rule": "Decisions with the first kind come first, then by the "
                  "second kind, and so on. The number of findings does not count. Equal decisions "
                  "are in the order of vault, note and line."},
        "open": window(open_items, skip, limit),
        "set_aside": window(aside, skip, limit),
        **({"repairs": repairs} if grouped else {}),
    }


def why_here(at, kinds, before):
    """The one comparison that puts this decision after the one before it."""
    if before is None:
        return f"First of all, with {kinds[0]}, the most pressing kind found."
    more = next((kind for kind in KINDS if (kind in before) != (kind in kinds)), None)
    if more is None:
        return f"The same kinds as {at - 1}, so vault, note and line decide."
    return f"After {at - 1}, which has {more} and this does not."


def window(items, skip, limit):
    shown_items = items[skip:skip + limit]
    return {"total": len(items), "skipped": min(skip, len(items)), "items": shown_items,
            "more": max(0, len(items) - skip - limit)}


def check_status(call, coverage):
    status = call("status")
    notes_complete = True
    skipped = status["vault"]["skipped"]
    if any(skipped.values()):
        notes_complete = False
        coverage.partial(f'the server left out {skipped["oversize"]} notes that are too large and '
                         f'{skipped["unreadable"]} it could not read, in one of the vaults this caller reads')
    if status["server"].get("config_error"):
        notes_complete = False
        coverage.partial("the root's exograph.toml is not in force")
    for repo in status["repos"]:
        coverage.partial(f'the code index of {repo["repo"]} is behind or its last sync failed, '
                         "so code was compared with an older head")
    return notes_complete


def where(loc):
    line = loc["line"] if "line" in loc else loc["lines"][0] if "lines" in loc else "?"
    also = "".join(f", {number}" for number in loc.get("also_at", []))
    if loc.get("also_at_omitted"):
        also += f' and {loc["also_at_omitted"]} more'
    return f'{loc["vault"]}/{loc["note"]}:{line}{also}' + (f' #^{loc["line_id"]}' if "line_id" in loc else "")


def display(value):
    """Escapes what a terminal could act on, and keeps a literal backslash apart from that."""
    value = str(value).replace("\\", "\\\\")
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in value)


def omitted(out, name):
    if out.get(name + "_omitted"):
        print(f'     … {out[name + "_omitted"]} more {name} not shown')


def show_statements(item, name="statements"):
    for claim in item.get(name, []):
        by = claim["author"] + ("" if claim["confirmed"] else ", unconfirmed")
        since = f'from {claim["from"]}' if claim["from"] else "no date"
        until = f' until {claim["until"]}' if "until" in claim else ""
        print(display(f'     {claim["state"]} {where(claim)} by {by}, {since}{until}'))
        print("       " + display(claim["text"]) + (" …" if claim.get("text_cut") else ""))
        for by in claim.get("replaced_by", []):
            word = "replaced" if by["in_effect"] else "to be replaced"
            if by["withdrawn"]:
                word = "never replaced, as this was withdrawn before its first day:"
            print(display(f'       {word} by {where(by)} from {by["from"] or "no date"}'
                          + ("" if by["confirmed"] else ", unconfirmed")))
    omitted(item, name)


def show_findings(item):
    for found in item["findings"]:
        print(f'   {found["kind"].upper()}  {found["why"]}')
        for tie in found.get("because", []):
            print(display(f'     {where(tie["line"])} {tie["does"]} {where(tie["to"])}'
                          + "".join(f", but {tie[key]}" for key in ("unconfirmed", "undated") if key in tie)))
        omitted(found, "because")
        if found["cited"]:
            print("     cited: " + display(found["cited"]) + (" …" if found.get("cited_cut") else ""))
        if "at_head" in found:
            print("     now:   " + display(found["at_head"]))
        if "moved_to" in found:
            print("     moved: " + display(found["moved_to"]) + (" …" if found.get("moved_to_cut") else ""))
        if "rechecked_by" in found:
            print("     rechecked by " + display(where(found["rechecked_by"])))
        if found["kind"] != "competing":
            print("     by: " + display("; ".join(map(where, found["lines"]))))
            omitted(found, "lines")
    omitted(item, "findings")


def show_repairs(queue):
    print(f'\nREPAIRS ({queue["total"]}) for {queue["findings"]} reference findings '
          f'across {queue["affected"]} decisions, by affected decisions then severity')
    for row in queue["items"]:
        target = (row["vault"] + " / " if "vault" in row else "") + row["target"]
        print(f'\n{row["position"]}. {row["cause"].upper()}  ' + display(target)
              + (" …" if row.get("target_cut") else ""))
        print(f'   Decisions affected: {row["affected"]}. Findings: {row["findings"]}. {row["next_check"]}')
        for member in row["decisions"]:
            print(f'   Decision {member["position"]}. ' + display(where(member["decision"])))
            show_findings(member)
        omitted(row, "decisions")
    if queue["more"]:
        print(f'\n… {queue["more"]} more repairs. Use --skip {queue["skipped"] + len(queue["items"])}')
    print("\nINDIVIDUAL DECISIONS")


def show(out):
    read, queue, aside = out["coverage"], out["open"], out["set_aside"]
    print(f'{queue["total"]} decisions to recheck on {out["on"]}')
    if read["complete"]:
        print("Coverage: complete")
    else:
        print("Coverage: PARTIAL. There can be more to recheck, and the order can change.")
        for reason in read["reasons"]:
            print("  - " + display(reason))
        if read.get("reasons_omitted"):
            print(f'  - … {read["reasons_omitted"]} more reasons')
    print(display(f'Read: {read["lines"]} lines in {", ".join(read["vaults"]) or "no vault"}. '
                  f'{read["decisions_with_nothing_to_recheck"]} decisions had nothing to recheck, and '
                  f'{read["decisions_with_nothing_in_effect"]} have no statement in effect.'))
    print("A finding asks a person to look. It does not make a decision wrong, and nothing was written.")
    if "repairs" in out:
        show_repairs(out["repairs"])
    print("Order: " + " > ".join(out["order"]["kinds"]) + ". Then vault, note and line.")
    for item in queue["items"]:
        print(f'\n{item["position"]}. ' + display(where(item["decision"])))
        print("   Why here: " + item["why_here"])
        show_findings(item)
        print("   Statements in effect")
        show_statements(item)
        if item.get("earlier"):
            print("   Not in effect")
            show_statements(item, "earlier")
    if queue["more"]:
        print(f'\n… {queue["more"]} more. Use --skip {queue["skipped"] + len(queue["items"])}')
    print(f'\nSET ASIDE ({aside["total"]}): findings on lines that are not in effect, '
          "or that a person has rechecked")
    for item in aside["items"]:
        print("\n- " + display(where(item["decision"])))
        show_findings(item)
        show_statements(item)
    if aside["more"]:
        print(f'\n… {aside["more"]} more. Use --skip {aside["skipped"] + len(aside["items"])}')


def day(text):
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
        raise argparse.ArgumentTypeError("give a day as YYYY-MM-DD")
    try:
        return datetime.date.fromisoformat(text).isoformat()
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from None


def number(low, high):
    def read(text):
        if not re.fullmatch(r"[0-9]{1,9}", text) or not low <= int(text) <= high:
            raise argparse.ArgumentTypeError(f"give a whole number from {low} to {high}")
        return int(text)
    return read


def filled(text):
    if not text:
        raise argparse.ArgumentTypeError("cannot be empty")
    return text


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", type=filled, default=str(BINARY))
    parser.add_argument("--root", type=filled, required=True)
    parser.add_argument("--as", dest="identity", type=filled, required=True)
    parser.add_argument("--for", dest="behind", type=filled, action="append", default=[],
                        help="whom an agent acts for, as in `exograph serve`")
    parser.add_argument("--vault", type=filled, help="only this vault")
    parser.add_argument("--on", type=day, default=datetime.date.today().isoformat(),
                        help="the day the decisions should hold (default: today)")
    parser.add_argument("--limit", type=number(1, 50), default=10, help="items per queue (1 to 50)")
    parser.add_argument("--skip", type=number(0, 999999999), default=0, help="items to pass over in each queue")
    parser.add_argument("--scan", type=number(1, 20000), default=SCAN,
                        help="lines read of the endorsements, of the replacements and objections, and of the "
                             f"decisions (each 1 to 20000, default {SCAN})")
    parser.add_argument("--grouped", action="store_true", help="also rank common repairs of broken references")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    who = ["--as", args.identity] + [part for one in args.behind for part in ("--for", one)]
    try:
        call = client(str(Path(args.binary).resolve()), args.root, who)
        out = report(call, args.on, args.vault, args.limit, args.skip, args.scan, args.grouped)
    except (OSError, RuntimeError, ValueError, Failed) as error:
        parser.error(display(error))
    if args.json:
        print(json.dumps(out, indent=2))
    else:
        show(out)


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")
    main()
