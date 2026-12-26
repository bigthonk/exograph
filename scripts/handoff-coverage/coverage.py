#!/usr/bin/env python3
"""Which selected shared decisions can a successor still check once a member has left?

Reads the decisions in two local sessions, first as the successor, then as the departing
member, and writes a report for each audience. It only calls `read` and `links`.
"""

import argparse
from contextlib import contextmanager
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import sys
import threading
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples" / "why"))
import why  # noqa: E402
import mcp  # noqa: E402  (why.py puts eval/ on the path)

SESSION_SECONDS = 300
PERSON = re.compile(r"person:[a-z0-9][A-Za-z0-9-]*")
SHARED = re.compile(r"org|team/[a-z0-9][A-Za-z0-9-]*")
LINE_ID = re.compile(r"[0-9a-f]{12}")

OK, REVIEW, USAGE, INCOMPLETE = 0, 1, 2, 3

NO_LINE = "Unavailable. No observation has this ID in this note."  # why.py, after a whole scan

# An answer that is not as the contract says is missing data, never a finding.
MALFORMED = (why.CannotInspect, LookupError, TypeError, ValueError, AttributeError)


# ---- what one reader sees ----

@dataclass
class Reference:
    """One recorded citation. `state` is opens, derived, elsewhere, several, missing or unknown."""
    label: str
    state: str
    cites: str              # as written on the line. Never printed: it can be a private title
    loc: tuple = None       # where it led: vault, path and checksum, or the place in the code
    drift: str = "none"     # code only


@dataclass
class Decision:
    """One selected line. `state` is closed (the note does not open), gone (it opens without this
    line), other (the line is no decision), read or unknown."""
    state: str
    checksum: str = None
    line: int = None
    replaced: bool = False
    unsourced: bool = False
    references: list = field(default_factory=list)
    served: set = None      # notes on record as served to the writer; None when not read

    def reading(self):
        """What two readers of the same note must agree on."""
        return (self.state, self.checksum, self.line, self.replaced, self.unsourced,
                [(ref.label, ref.cites) for ref in self.references])


@dataclass
class Reading:
    started: bool
    decisions: dict         # selection -> Decision


def ask(server, args):
    """The answer of `read`, or None for `not_found`, or "ambiguous"."""
    ok, body, _ = server.call("read", args)
    if ok:
        if not (isinstance(body, dict) and isinstance(body.get("text"), str)
                and isinstance(body.get("truncated"), bool)):
            raise why.CannotInspect("no answer")
        return body
    code = body["error"]["code"]
    if code == "not_found":
        return None
    if code == "ambiguous":
        return "ambiguous"
    raise why.CannotInspect("read failed")


def find(server, vault, note, line_id):
    """The note's checksum, or None when it does not open, and the one observation with this
    id, or None when the whole note has none."""
    target = dict(vault=vault, note=note)
    body = ask(server, dict(target, max_lines=1))
    if body is None:
        return None, None
    checksum = place(body, vault)[2]
    try:
        obs = why.observation(server, target, line_id)[0]
    except why.CannotInspect as error:
        if str(error) == NO_LINE:
            return checksum, None
        raise
    if obs["loc"]["checksum"] != checksum:
        raise why.CannotInspect("the note changed")
    return checksum, obs


def place(body, vault=None):
    """Where a note was found. A cut can shorten its text, never this (contract 3.2)."""
    loc = body["loc"]
    if vault not in (None, loc["vault"]) or not mcp.CHECKSUM.fullmatch(loc["checksum"]):
        raise why.CannotInspect("not a location in this vault")
    return loc["vault"], loc["note"], loc["checksum"]


def open_source(server, vault, source):
    """A citation resolves in its own vault (contract 7.8 row 39). Only when it does not is
    the name looked up in the reader's other vaults, where it can mean another note."""
    name = source["target"]
    body = ask(server, dict(vault=vault, note=name, max_lines=1))
    if source["resolved"] != (body is not None):
        raise why.CannotInspect("two answers disagree")
    if body == "ambiguous":
        return "several", None
    if body is not None:
        loc = place(body, vault)
        return ("opens" if loc[1].startswith("sources/") else "derived"), loc
    body = ask(server, dict(note=name, max_lines=1))
    if body == "ambiguous":
        return "several", None
    return ("missing", None) if body is None else ("elsewhere", place(body))


def open_code(server, anchor):
    """The recorded place at the recorded commit, which can be shortened in the anchor."""
    body = ask(server, dict(anchor=anchor, max_lines=1))
    if body is None:
        return "missing", None
    loc = body["loc"]
    written, _, commit = anchor.rpartition("@")
    written, _, fragment = written.partition("#")  # a # in the path is escaped (contract 4.3)
    span = re.fullmatch(r"L([0-9]+)(-L[0-9]+)?", fragment)
    if (not mcp.OID.fullmatch(loc["commit"]) or not loc["commit"].startswith(commit)
            or unquote(written) != "code://" + loc["repo"] + ("/" + loc["path"] if "path" in loc else "")
            or (span and loc["lines"][0] != int(span[1]))
            # A span shorter than the symbol comes without its name.
            or (fragment and not span and loc.get("symbol", unquote(fragment)) != unquote(fragment))):
        raise why.CannotInspect("not the recorded code")
    return "opens", tuple(json.dumps(loc.get(key)) for key in ("repo", "path", "commit", "symbol", "lines"))


def open_sources(server, vault, obs):
    """Every citation of the line. `read` and `links` have to lead to the same notes."""
    targets, served = why.links(server, obs)
    served = {place({"loc": item}) for item in served if "note" in item}
    found = []
    for source in obs["sources"]:
        try:
            found.append(open_source(server, vault, source))
        except MALFORMED:
            found.append(("unknown", None))
    states = [state for state, _ in found]
    led = {loc for state, loc in found if state in ("opens", "derived")}
    cited = {place({"loc": target}, vault) for target in targets}
    # For a title that several notes share, links picks one and read picks none.
    if not led <= cited or (led != cited and not {"several", "unknown"} & set(states)):
        raise why.CannotInspect("read and links disagree")
    return found, served


def examine(server, vault, note, line_id):
    checksum, obs = find(server, vault, note, line_id)
    if obs is None:
        return Decision("gone" if checksum else "closed", checksum)
    out = Decision("read" if obs["category"] == "decision" else "other", checksum, obs["loc"]["lines"][0],
                   bool(obs.get("superseded_by")), "unsourced" in obs)
    if out.state == "other":
        return out
    try:
        found, out.served = open_sources(server, vault, obs)
    except MALFORMED:
        found = [("unknown", None)] * len(obs["sources"])
    for number, (source, (state, loc)) in enumerate(zip(obs["sources"], found), 1):
        out.references.append(Reference(f"source {number}", state, source["target"], loc))
    for number, anchor in enumerate(obs["anchors"], 1):
        try:
            state, found = open_code(server, anchor["anchor"])
        except MALFORMED:
            state, found = "unknown", None
        out.references.append(Reference(f"code reference {number}", state, anchor["anchor"], found,
                                        anchor["drift"]))
    return out


@contextmanager
def session(binary, root, reader):
    server = mcp.Server(binary, root, ["--as", reader])
    watchdog = threading.Timer(SESSION_SECONDS, server.proc.kill)
    watchdog.daemon = True
    watchdog.start()
    try:
        server.handshake(client="exograph-handoff-coverage")
        yield server
    finally:
        watchdog.cancel()
        server.close()
        server.proc.stdout.close()


def read_as(binary, root, reader, selection):
    """Everything this reader sees of the selection. What was not read stays unknown."""
    reading = Reading(False, {item: Decision("unknown") for item in selection})
    try:
        with session(binary, root, reader) as server:
            reading.started = True
            for item in selection:
                try:
                    reading.decisions[item] = examine(server, *item)
                except MALFORMED:
                    pass
    except (OSError, RuntimeError, *MALFORMED):
        pass  # refused at the start, or ended early
    return reading


# ---- what it means for the successor ----

def coverage(decision):
    """One word for a decision that was read, from this reader's answers alone."""
    states = [ref.state for ref in decision.references]
    if "unknown" in states:
        return "unknown"
    if not states:
        return "statement" if decision.unsourced else "none"
    opened = states.count("opens")
    return "all" if opened == len(states) else "some" if opened else "no"


COVERAGE = {
    "all": "Can be checked. Every recorded reference opens.",
    "some": "Can be checked in part. Not every recorded reference opens as a source or code.",
    "no": "Can't be checked. No recorded reference opens as a source or code.",
    "statement": "Can't be checked. The line says it was stated without a source.",
    "none": "Can't be checked. The line records no evidence.",
    "unknown": "Not established. A reading failed, which says nothing about the evidence.",
}

SEEN = {
    "opens": "opens",
    "derived": "leads to another memory note, not to a source",
    "elsewhere": "does not resolve, though a note of that name opens in another vault you read",
    "several": "matches more than one note",
    "missing": "does not open",
    "unknown": "not established, a reading failed",
}

SUCCESSOR_STEP = {
    "all": "Open each reference and judge whether it explains the decision.",
    "unknown": "Ask for the check to be run again.",
}
SUCCESSOR_ASK = "Ask whoever runs the handoff to go through this decision with you."

SUCCESSOR_LIMITS = """\
This report was made only from what the server answers to you. It lists the selected
decisions that opened for you. If you expected another one, ask whoever runs the handoff.
A reference that does not open may never have existed, may have been renamed, may be too
large to serve, or may be out of your reach. This report can't tell these apart. "Opens"
means that the server serves it to you. A person has to judge whether it supports the
decision."""


def shown(text):
    """Text from a note or its path, on one line and without control characters."""
    return text if text.isprintable() and not set(text) & set("\"\\") else json.dumps(text)


def heading(item, decision):
    vault, note, line_id = item
    where = f"{vault}: {shown(note)}"
    return where + (f", line {decision.line}" if decision.line else "") + f", id {line_id}"


def seen(ref):
    text = SEEN[ref.state]
    if ref.state == "opens" and ref.drift in ("changed", "gone"):
        text += f" at the recorded commit (the code has since {'changed' if ref.drift == 'changed' else 'gone'})"
    return f"{ref.label}: {text}"


def successor_report(successor, reading):
    """Takes nothing of the departing reader, so that it can't pass anything on."""
    rows = ["Evidence you can open", "Reader: " + successor, ""]
    if not reading.started:
        rows += ["Your session could not be opened, so nothing was checked.", ""]
    elif any(d.state == "unknown" for d in reading.decisions.values()):
        rows += ["A reading failed, so this list may be incomplete. Ask for another run.", ""]
    for item, decision in reading.decisions.items():
        if decision.state != "read":
            continue
        kind = coverage(decision)
        rows += [heading(item, decision), "  Note version " + decision.checksum,
                 "  " + COVERAGE[kind]]
        rows += ["  - " + seen(ref) for ref in decision.references]
        if decision.replaced:
            rows.append("  A later line replaces this one. Read that line first.")
        rows += ["  Next: " + SUCCESSOR_STEP.get(kind, SUCCESSOR_ASK), ""]
    return "\n".join(rows) + "\n" + SUCCESSOR_LIMITS + "\n"


# ---- the comparison, for the person who runs the handoff ----

RERUN = "Run the check again. The comparison is incomplete."
SHARE = ("Before the departing member leaves, ask whether the team may have this evidence. "
         "If so, they write a source for the team and a new line that cites it. "
         "Do not copy the private note or widen access to it.")
EXPLAIN = "Ask the departing member to state the reasons in a source the team can read."
REPAIR = "Look for the original with the departing member, and record a new line that cites it."
HELD = ("Check that the repository is listed and synced. If its code is gone, record a new line that "
        "cites a source the team can read.")
ASK = ("Ask the departing member directly whether private notes support this decision, "
       "or settle it from what the team can read.")
CHOICE = ("Check the vault, the path and the line ID, and whether the successor should be able "
          "to read this vault.")
JUDGE = "The successor opens each reference and judges whether it explains the decision."


def compare_reference(ours, theirs):
    """`ours` is the successor's. Returns what to say, the step, and whether it is settled.
    `theirs` is None when the departing member did not read this line."""
    code = ours.label.startswith("code")
    if ours.state == "unknown":
        return "not established for the successor, a reading failed", RERUN, False
    said = "opens for the successor" if ours.state == "opens" else \
        "leads to another memory note, not to a source" if ours.state == "derived" else \
        "does not open for the successor"
    if theirs is None:
        # What the decision's own vault and the code hold is the same for every reader.
        settled = code or ours.state in ("opens", "derived")
        return said + ("" if settled else ", and was not compared"), None, settled
    if theirs.state == "unknown":
        return said + ". The departing member's reading failed", RERUN, False
    if code or {ours.state, theirs.state} & {"opens", "derived"}:
        if (ours.state, ours.loc) != (theirs.state, theirs.loc):
            return said + ". The departing member got another answer", RERUN, False
        if ours.state == "opens":
            return said, None, True
        if code:
            return "the project does not hold this code at the recorded commit", HELD, True
        return said, REPAIR, True

    # The citation leads nowhere. The rest is about notes of that name in other vaults.
    if ours.state == "several":
        return "matches more than one note the successor can open", REPAIR, True
    if theirs.state == "several":
        return "does not resolve. The departing member can open several notes of that name", SHARE, True
    if theirs.state == "missing":
        if ours.state == "missing":
            return "opens for neither reader", REPAIR, True
        return ("does not resolve. A note of that name opens for the successor only, "
                "and may be another note"), REPAIR, True
    if ours.state == "missing":
        return "does not resolve. A note of that name opens for the departing member only", SHARE, True
    if ours.loc == theirs.loc:
        return ("does not resolve, though both readers can open the same note of that name "
                "in another vault"), REPAIR, True
    if ours.loc[:2] == theirs.loc[:2]:
        return "does not resolve. A note of that name changed between the two readings", RERUN, False
    return "does not resolve. Each reader can open a different note of that name", SHARE, True


def compare(ours, theirs, departing_started):
    """Rows, steps and exit status for one selected decision."""
    if ours.state == "unknown":
        return ["Not established for the successor. A reading failed."], [RERUN], INCOMPLETE
    same = theirs.reading() == ours.reading()
    if ours.state != "read":
        rows = {"closed": "The note does not open for the successor.",
                "gone": "The note opens for the successor, and does not hold this line.",
                "other": "The line opens for the successor, and is not recorded as a decision."}[ours.state]
        if theirs.state == "unknown":
            return ([rows, "Not established for the departing member."],
                    [RERUN if departing_started else CHOICE], INCOMPLETE)
        if "closed" not in (ours.state, theirs.state) and not same:
            return [rows, "The departing member's reading differs."], [RERUN], INCOMPLETE
        if ours.state == "closed" and theirs.state == "read":
            return [rows, "It opens for the departing member."], [
                "Decide whether the successor should be able to read this vault. "
                "This check changes no access."], REVIEW
        if theirs.state == "closed":
            return [rows, "It does not open for the departing member."], [CHOICE], REVIEW
        return [rows], [CHOICE], REVIEW

    kind = coverage(ours)
    rows, steps, settled = [COVERAGE[kind]], [], True
    pairs = theirs.references if same else [None] * len(ours.references)
    for ref, other_ref in zip(ours.references, pairs):
        said, step, done = compare_reference(ref, other_ref)
        rows.append(f"- {ref.label}: {said}")
        steps.append(step)
        settled &= done
    if not same:
        settled = False
        rows.append({"closed": "The departing member can't open this decision, so nothing was compared.",
                     "unknown": "The departing member's reading failed, so nothing was compared."}
                    .get(theirs.state, "The two readings of this line differ, so they were not compared."))
        steps.append(RERUN if departing_started and theirs.state != "closed" else ASK)
    elif ours.served is None or theirs.served is None:
        settled = False
        rows.append("The records of what the writer was served were not compared. A reading failed.")
        steps.append(RERUN)
    elif theirs.served - ours.served:
        rows.append("The writer was also served notes that only the departing member can see on record. "
                    "That does not show they were used.")
        steps += ["Ask the departing member whether the decision rests on them.", SHARE]
    if kind in ("statement", "none") and SHARE not in steps:
        steps.append(EXPLAIN)
    if ours.replaced:
        rows.append("A later line replaces this one.")
        steps.append("Check the line that replaces it as well.")
    steps = list(dict.fromkeys(step for step in steps if step))
    status = INCOMPLETE if not settled else REVIEW if steps else OK
    return rows, steps or [JUDGE], status


OPERATOR_LIMITS = """\
"Opens" means that the server served the reference. A person still has to read it and judge
whether it supports the decision. Without private access, a hidden note and a missing one
look the same. This check reads only, and proposes no change to membership or access."""


def operator_report(departing, successor, ours, theirs):
    rows = ["Handoff coverage, for the person who runs the handoff",
            "This compares two readers. Give the successor successor.txt, not this file.",
            f"Departing: {departing}", f"Successor: {successor}", ""]
    if not ours.started:
        rows += ["The successor's session did not start. Nothing below is a finding about access.", ""]
    if not theirs.started:
        rows += ["The departing member's session did not start, so nothing was compared. If they are",
                 "already out of exograph.toml, don't add them back for this check.", ""]
    status, totals = OK, {}
    for item in ours.decisions:
        mine = ours.decisions[item]
        said, steps, result = compare(mine, theirs.decisions[item], theirs.started)
        status = max(status, result)
        kind = coverage(mine) if mine.state == "read" else mine.state
        totals[kind] = totals.get(kind, 0) + 1
        rows += [heading(item, mine)] + ["  " + row for row in said]
        rows += ["  Next: " + step for step in steps] + [""]
    counts = [("all", "can be checked"), ("some", "in part"), ("no", "no reference opens"),
              ("statement", "stated without a source"), ("none", "no evidence recorded"),
              ("closed", "not open to the successor"),
              ("gone", "line not found"), ("other", "not a decision"), ("unknown", "not established")]
    rows.append(f"Selected decisions: {len(ours.decisions)}. For the successor: "
                + ", ".join(f"{totals[k]} {text}" for k, text in counts if k in totals) + ".")
    return "\n".join(rows) + "\n\n" + OPERATOR_LIMITS + "\n", status


# ---- the command ----

def write_private(path, text):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w",
                   encoding="utf-8") as f:
        f.write(text)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--departing", required=True, metavar="person:NAME")
    parser.add_argument("--successor", required=True, metavar="person:NAME")
    parser.add_argument("--decision", required=True, action="append", nargs=3,
                        metavar=("VAULT", "NOTE", "LINE_ID"),
                        help="a line in org or team/<name>; repeat for each one")
    parser.add_argument("--out", required=True, type=Path, help="a new folder, outside the root")
    args = parser.parse_args(argv)
    for reader in (args.departing, args.successor):
        if not PERSON.fullmatch(reader):
            parser.error("a reader is written person:<name>")
    if args.departing == args.successor:
        parser.error("the two readers must be different people")
    for vault, note, line_id in args.decision:
        if not SHARED.fullmatch(vault):
            parser.error("select decisions from org or team/<name> only")
        if not note.endswith(".md") or not LINE_ID.fullmatch(line_id):
            parser.error("a decision is a vault, a path ending in .md and a 12-digit line ID")
    root, out = args.root.resolve(), args.out.resolve()
    if not (root / "exograph.toml").is_file():
        parser.error("--root has no exograph.toml")
    if root == out or root in out.parents:
        parser.error("--out must be outside the root")
    try:
        out.mkdir(mode=0o700)
    except OSError:
        parser.error("--out must be a new folder in a folder that exists")

    selection = list(dict.fromkeys(map(tuple, args.decision)))
    # The successor's report is finished before the departing member's session starts.
    ours = read_as(args.binary, root, args.successor, selection)
    write_private(out / "successor.txt", successor_report(args.successor, ours))
    theirs = read_as(args.binary, root, args.departing, selection)
    report, status = operator_report(args.departing, args.successor, ours, theirs)
    write_private(out / "operator.txt", report)
    print("Wrote operator.txt, for you, and successor.txt, which may go to the successor.")
    print({OK: "Every selected decision has evidence the successor can open.",
           REVIEW: "Some decisions need a person before the handoff. See operator.txt.",
           INCOMPLETE: "The check is incomplete. See operator.txt for what was not established."}[status])
    return status


if __name__ == "__main__":
    sys.exit(main())
