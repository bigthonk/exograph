"""The invented pottery studio that the tests and the comparison ask about. Everything is made up."""

import contextlib
from pathlib import Path
import subprocess
import sys
import tempfile

import setup_path  # noqa: F401
from fixture_root import id_of

SEALED = "ultramarine-heron"   # stands in alice's own vault only


def ref(title, line):
    return "[[%s#^%s]]" % (title, id_of(line))


def said(category, text, who, day, *cites, effective=""):
    return "- [%s] %s%s #stated (by:%s %s) %s (%s)" % (
        category, effective, text, who, day, " ".join("src:" + c for c in cites) or "(unsourced - owner fiat, desk)", day)


PORTER = said("decision", "The kiln key stays with the porter", "ada", "2026-01-10", "[[Desk book]]")
RECEPTION = said("supersedes", "Collect it from reception %s" % ref("Front desk", PORTER), "bo", "2026-03-02", "[[March meeting]]")

LIFTS_80 = said("fact", "The hoist lifts 80 kg", "ada", "2026-01-12", "[[Hoist plate]]")
LIFTS_50 = said("supersedes", "It is rated for 50 kg only %s" % ref("Hoist", LIFTS_80), "bo", "2026-04-01", "[[Inspection]]")
PALLETS = said("decision", "Pallets of 75 kg may go up", "cy", "2026-02-01", "[[Hoist#^%s]]" % id_of(LIFTS_80))

NOTICE = said("report", "The yard is shut on Sundays", "ada", "2026-02-03", "[[Council notice]]")
PAPER = said("report", "Neighbours read that the yard is shut on Sundays", "bo", "2026-02-04", "[[Council notice]]")
SHUT = said("fact", "The yard gate is locked on Sundays", "cy", "2026-02-05", "[[Digest]]", "[[Paper]]")
OPEN = said("contradiction", "The yard gate is open on Sundays %s" % ref("Gate", SHUT), "bo", "2026-02-08", "[[Sunday visit]]")

NOTES = {
    "org/desk.md": ("Front desk", PORTER + "\n" + RECEPTION),
    "org/hoist.md": ("Hoist", LIFTS_80 + "\n" + LIFTS_50),
    "org/pallets.md": ("Pallets", PALLETS),
    "org/digest.md": ("Digest", NOTICE),
    "org/paper.md": ("Paper", PAPER),
    "org/gate.md": ("Gate", SHUT + "\n" + OPEN),
    "org/classes.md": ("Classes", said("status", "Evening classes run on Wednesdays", "ada", "2026-01-05", "[[Desk book]]",
                                       effective="@effective[2026-01-05,2026-05-01) ")),
    "org/clay.md": ("Clay", said("decision", "Clay orders go to Mill Lane", "ada", "2026-03-01", "[[March meeting]]")),
    "org/wheel.md": ("Wheel", said("decision", "Wheel repairs are done by Ada", "ada", "2026-03-01", "[[March meeting]]")),
    "person/alice/clay.md": ("Old clay", said("decision", "Clay orders go to " + SEALED, "alice", "2025-01-01",
                                              effective="@effective[2025-01-01,2025-06-01) ")),
    "person/alice/wheel.md": ("My wheel", said("decision", "Wheel repairs are done by " + SEALED, "alice", "2026-03-01")),
    "org/sources/desk.md": ("Desk book", "The porter keeps the key."),
    "org/sources/march.md": ("March meeting", "Reception takes over the key."),
    "org/sources/plate.md": ("Hoist plate", "80 kg"),
    "org/sources/inspection.md": ("Inspection", "50 kg"),
    "org/sources/council.md": ("Council notice", "The yard is shut on Sundays."),
    "org/sources/visit.md": ("Sunday visit", "The gate stood open."),
}
CONFIG = ('schema = 2\norganisation = "studio"\n[people.alice]\n[people.bob]\n'
          '[legacy]\n' + "".join('%s = "human"\n' % who for who in ("ada", "bo", "cy", "alice")))

# What is asked, for which day, and what has to come: the lines that search finds and whether it marks them as
# replaced, the status,
# the lines that ask finds, by role, and what it concludes.
DAY = "2026-06-01"
CASES = {
    "corrected decision": ("Where is the kiln key?", {(PORTER, True)}, "current",
                           {(RECEPTION, "current"), (PORTER, "previous")}, ["E1 holds on 2026-06-01.", "E2 does not hold: replaced on 2026-03-02."]),
    "inherited error": ("Which pallets may go up?", {(PALLETS, False)}, "review",
                        {(PALLETS, "current"), (LIFTS_80, "basis"), (LIFTS_50, "basis_correction")},
                        ["E1 holds on 2026-06-01.",
                         "E1 rests on E2, which is replaced. That does not end E1. Check whether it still stands."]),
    "disputed sources": ("Is the yard gate open on Sundays?", {(SHUT, False), (OPEN, False)}, "disputed",
                         {(SHUT, "current"), (OPEN, "current"), (NOTICE, "basis"), (PAPER, "basis")},
                         ["E1, E2 hold on 2026-06-01. The record names no winner, and neither does this answer.",
                          "E1 cites 2 places, which lead to 1 recorded origin."]),
    "missing evidence": ("Is the green glaze safe for food?", set(), "nothing_found", set(), []),
}


def write(root, notes=None):
    (root / "exograph.toml").write_text(CONFIG, encoding="utf-8")
    for path, (title, text) in (NOTES if notes is None else notes).items():
        file = root / "vaults" / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(("# %s\n\n%s\n" % (title, text)).encode())


@contextlib.contextmanager
def studio(binary, notes=None):
    """A temporary root, indexed offline and removed at the end."""
    with tempfile.TemporaryDirectory(prefix="ask-studio-") as directory:
        root = Path(directory) / "root"
        root.mkdir()
        write(root, notes)
        subprocess.run([binary, "sync", "--root", str(root), "--no-fetch"], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        yield str(root)


if __name__ == "__main__":   # write the studio to a new directory, to try it by hand
    target = Path(sys.argv[1])
    target.mkdir(parents=True)
    write(target)
