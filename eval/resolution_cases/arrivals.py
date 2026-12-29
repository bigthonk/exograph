"""Does the proposed answer "the turnstile is open" survive a late report?"""

import argparse
import itertools
import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import oracle
import run

VAULT = "team/quay"
NOTE = "projects/entrance.md"
HEADER = """---
title: Entrance
type: project
derived: true
author: nora
created: 2026-01-01
---
# Entrance

## Observations

"""


@dataclass(frozen=True)
class Event:
    written: str
    effective: str
    category: str
    text: str
    author: str
    target: str = ""


EVENTS = {
    "report": Event("2026-01-10", "2026-01-10", "decision", "The turnstile is open", "scout"),
    "approval": Event("2026-01-12", "2026-01-11", "endorsed", "Confirmed open", "nora", "report"),
    "correction": Event("2026-03-10", "2026-02-16", "supersedes", "The turnstile is closed", "scout", "report"),
    "confirmation": Event("2026-03-11", "2026-02-16", "endorsed", "Confirmed closed", "nora", "correction"),
    "yes": Event("2026-02-16", "2026-02-16", "decision", "The turnstile is open", "nora"),
    "no": Event("2026-02-16", "2026-02-16", "decision", "The turnstile is closed", "omar"),
}
HISTORY = ("report", "approval", "correction", "confirmation")


@dataclass(frozen=True)
class Case:
    name: str
    on: str
    recorded: str
    state: str
    reason: str = None
    current: tuple = ()
    previous: tuple = ()
    upcoming: tuple = ()
    unconfirmed: tuple = ()
    history: tuple = HISTORY
    caller: str = "person:nora"

    def orders(self):
        return itertools.permutations(k for k in self.history if EVENTS[k].written <= self.recorded)


# Expectations are fixed per question, before choosing an insertion order.
CASES = (
    Case("empty", "2026-02-16", "2026-01-09", "unknown", "no_evidence"),
    Case("no-authority", "2026-02-16", "2026-01-10", "unknown", "unconfirmed", unconfirmed=("report",)),
    Case("as-recorded", "2026-02-16", "2026-03-09", "current", current=("report",)),
    Case("old-approval", "2026-02-16", "2026-03-10", "unknown", "unconfirmed_replacement",
         previous=("report",), unconfirmed=("correction",)),
    Case("day-before", "2026-02-15", "2026-03-11", "current", current=("report",), upcoming=("correction",)),
    Case("first-day", "2026-02-16", "2026-03-11", "current", current=("correction",), previous=("report",)),
    Case("tie", "2026-02-16", "2026-03-11", "disputed", "no_replacement",
         current=("yes", "no"), history=("yes", "no")),
    Case("out-of-reach", "2026-02-16", "2026-03-11", "unknown", "no_vault", caller="person:omar"),
)


def quote(key):
    event = EVENTS[key]
    pointer = f" [[Entrance#^{line_id(event.target)}]]" if event.target else ""
    tag = "inferred" if event.author == "scout" else "stated"
    return (f"- [{event.category}] @effective:{event.effective} {event.text}{pointer} #{tag} "
            f"(by:{event.author} {event.written}) src:[[Log {key}]] @m1 ({event.effective})")


def line_id(key):
    return oracle.digest(quote(key)[2:].encode())[:12]


def source(key):
    event = EVENTS[key]
    return f"# Log {key}\n\nm1 {event.author}: {event.text}.\n"


class Snapshot(oracle.Record):
    """Use the existing receipt rules on just the bytes visible to each caller."""

    def __init__(self, case, order):
        self.document = oracle.load()
        self.lines, self.files, self.titles, self.events = {}, {}, {}, {}
        if VAULT not in self.document["reads"][case.caller]:
            return
        self.titles[VAULT, NOTE] = "Entrance"
        self.files[VAULT, NOTE] = "sha256:" + oracle.digest(note(order).encode())
        for at, key in enumerate(order, len(HEADER.splitlines()) + 1):
            place = VAULT, f"sources/{key}.md"
            self.titles[place] = f"Log {key}"
            self.files[place] = "sha256:" + oracle.digest(source(key).encode())
            line = self.parse(VAULT, NOTE, at, quote(key))
            self.lines[line["id"]] = self.events[key] = line
        for line in self.lines.values():
            for target in line["points_at"]:
                field = {"endorsed": "endorsed_by", "supersedes": "replaced_by"}[line["category"]]
                self.lines[target][field].append(line["id"])

    def receipt(self, line, on, previous=False):
        result = super().receipt(line, on, previous)
        # The frozen examples have only stated replacements. Here an inferred
        # correction can withhold an answer before it has authority to settle it.
        if line["replaced_by"] and not self.endorsers(self.events["correction"], on):
            result["to"] = None
            if previous:
                result["ended"]["how"] = "unconfirmed replacement"
        return result

    def expected(self, case):
        # Each matching source has just one message, on line three.
        leads = [{"vault": VAULT, "note": f"sources/{k}.md", "lines": [3, 3],
                  "checksum": self.files[VAULT, f"sources/{k}.md"]}
                 for k in sorted(self.events) if "turnstile" in EVENTS[k].text]
        result = {"on": case.on, "state": case.state, "reason": case.reason, "leads": leads}
        for name in oracle.LISTS:
            result[name] = [self.receipt(self.events[key], case.on, name == "previous")
                            for key in getattr(case, name, ())]
        return result

    def last_arrival(self, on):
        """Deliberately wrong. Pick the last claim that started, even if replaced or unconfirmed."""
        for line in reversed(self.events.values()):
            if line["category"] != "endorsed" and line["from"] <= on:
                return {"state": "current", "reason": None, "current": [self.receipt(line, on)]}
        return {"state": "unknown", "reason": "no_evidence" if self.files else "no_vault", "current": []}


def note(order):
    return HEADER + "".join(quote(key) + "\n" for key in order)


def ask(binary, case, order):
    with tempfile.TemporaryDirectory(prefix="arrivals-") as work:
        home = Path(work)
        root = home / "root"
        vault = root / "vaults" / VAULT
        (vault / "projects").mkdir(parents=True)
        (vault / "sources").mkdir()
        shutil.copyfile(Path(oracle.ROOT) / "exograph.toml", root / "exograph.toml")
        env = {"PATH": os.environ["PATH"], "HOME": work, "GIT_CONFIG_NOSYSTEM": "1", "PYTHONUTF8": "1"}
        # Index each arrival, including forward pointers. Ask only after the last sync.
        for i in range(len(order) + 1):
            if i:
                key = order[i - 1]
                (vault / f"sources/{key}.md").write_bytes(source(key).encode())
            (vault / NOTE).write_bytes(note(order[:i]).encode())
            subprocess.run([binary, "sync", "--root", root, "--no-fetch"], env=env, cwd=home,
                           capture_output=True, check=True, timeout=30)
        cmd = [sys.executable, run.CLIENT, "turnstile", "--root", root, "--binary", binary,
               "--as", case.caller, "--vault", VAULT, "--on", case.on, "--settle", "0", "--json"]
        result = subprocess.run(cmd, env=env, cwd=home, capture_output=True, check=True, timeout=60)
        return run.parse(result.stdout.decode())


def decision(answer):
    """The common part both readers must get right, including the entire cited receipts."""
    return {k: answer[k] for k in ("state", "reason", "current")}


def proposal(answer):
    if answer["state"] != "current" or len(answer["current"]) != 1:
        return "inconclusive"
    revision = answer["current"][0]["id"]
    for key, verdict in (("report", "valid"), ("correction", "invalid"), ("yes", "valid"), ("no", "invalid")):
        if revision == f"{VAULT}:{NOTE}#^{line_id(key)}":
            return verdict
    return "unrecognized"


def normalized(answer):
    """The order of candidates in a dispute and of source leads is immaterial."""
    lists = {name: sorted(answer[name], key=lambda item: item["id"]) for name in oracle.LISTS}
    return dict(answer, **lists, leads=sorted(answer["leads"], key=lambda lead: lead["note"]))


def grade(case, order, actual):
    snapshot = Snapshot(case, order)
    expected = snapshot.expected(case)
    last = snapshot.last_arrival(case.on)
    row = {"case": case.name, "caller": case.caller, "on": case.on, "recorded": case.recorded,
           "order": list(snapshot.events), "expected": expected, "last": last,
           "proposal": proposal(expected), "last_proposal": proposal(last),
           "last_ok": last == decision(expected)}
    # Never reproduce a failed access check in the report. A malformed reply
    # (including a boolean in place of a line number) is also a failure.
    if oracle.misfit(actual, oracle.ANSWER) or (not snapshot.files and actual != expected):
        return dict(row, client_ok=False, client=None, client_proposal=None, differences=["invalid reply"])
    got, want = normalized(actual), normalized(expected)
    differences = [k for k in sorted(want.keys() | got.keys()) if got.get(k) != want.get(k)]
    return dict(row, client_ok=not differences, client=actual, client_proposal=proposal(actual),
                differences=differences)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True, help="path to a local exograph executable")
    parser.add_argument("--out", type=Path, help="write JSON with each order and its exact receipts")
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    rows = []
    for case in CASES:
        results = []
        for number, order in enumerate(case.orders(), 1):
            try:
                actual = ask(binary, case, order)
            except (OSError, subprocess.SubprocessError, ValueError) as error:
                print(f"{case.name} #{number} failed ({type(error).__name__})", file=sys.stderr)
                actual = None
            row = grade(case, order, actual)
            results.append(row)
            if not row["client_ok"]:
                print(f"{case.name} #{number} client mismatch in {', '.join(row['differences'])}")
        rows.extend(results)
        client = sum(r["client_ok"] for r in results)
        last = sum(r["last_ok"] for r in results)
        print(f"{case.name} ({results[0]['proposal']})  client {client}/{len(results)}  last {last}/{len(results)}")
    if args.out:
        args.out.write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
    passed = all(row["client_ok"] for row in rows) and any(
        row["case"] == "first-day" and row["last_proposal"] == "valid" and not row["last_ok"] for row in rows)
    print("PASS" if passed else "FAIL")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
