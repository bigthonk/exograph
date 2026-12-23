"""Check the pilot's counting script on vaults written here by hand: no server, no binary.

    python3 docs/research/team/measure_test.py
"""

import contextlib
import csv
import datetime
import hashlib
import io
import json
import os
import tempfile
import unittest

import measure

START = datetime.date(2027, 3, 1)       # a Monday
CONTRACT_LINE = ("- [decision] Price lookups go through code://github.com/acme/payments/src/"
                 "price.rs#PricingClient.price@4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c "
                 "#inferred (by:claude-code@015ee0e9 2026-11-30) "
                 "src:[[Pricing review 2026-11-28]] @m4 (2026-11-28)")


class Root:
    """A root built file by file, the way contract 4, 5 and 7 lay it out."""

    def __init__(self, folder):
        self.dir = folder
        self.orders, self.ids = {}, {}
        os.makedirs(os.path.join(folder, "vaults"))

    def path(self, vault, *parts):
        return os.path.join(self.dir, "vaults", *vault.split("/"), *parts)

    def author(self, vault, label, chain, trust="credential", kind=None, owners="", salt=None,
               forged=None):
        """An author record as contract 7.5 writes it, under the id its fields hash to.
        The tests name it by `label`. `forged` changes the chain after the id is made."""
        os.makedirs(self.path(vault, ".exograph", "authors"), exist_ok=True)
        kind = kind or ("human" if len(chain) == 1 and chain[0].startswith("person:") else "ai")
        block = ["exograph-author/2", f"kind={kind}", "chain=" + " > ".join(chain),
                 f"owners={owners}", f"identity_trust={trust}", "model=", "model_trust=",
                 "harness=", "harness_trust="] + ([f"salt={salt}"] if salt else [])
        ident = hashlib.sha256("".join(line + "\n" for line in block).encode()).hexdigest()[:8]
        chain = forged or chain
        fields = ["---", "type: author", f"id: {ident}", f"kind: {kind}", f"actor: {chain[-1]}",
                  "chain: " + " > ".join(chain)]
        fields += [f"owners: {owners}"] if owners else []
        fields += [f"identity_trust: {trust}"] + ([f"salt: {salt}"] if salt else [])
        fields += ["created: 2027-03-01", "---", ""]
        with open(self.path(vault, ".exograph", "authors", ident + ".md"), "w") as file:
            file.write("\n".join(fields))
        self.ids[label] = ident
        return ident

    def line(self, text, name, label, tag="#stated"):
        return (f"- [decision] {text} {tag} (by:{name}@{self.ids.get(label, label)} 2027-03-01) "
                "(unsourced - owner fiat, x)")

    def checksum(self, vault, note, more=""):
        """The note's checksum as it is, or as it would be with `more` appended."""
        path = self.path(vault, *note.split("/"))
        data = b""
        if os.path.exists(path):
            with open(path, "rb") as file:
                data = file.read()
        elif not more:
            return None
        return "sha256:" + hashlib.sha256(data + more.encode()).hexdigest()

    def log(self, vault, session, entry):
        folder = self.path(vault, ".exograph", "writes", "2027-03")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, session + ".jsonl"), "a") as file:
            file.write((entry if isinstance(entry, str) else json.dumps(entry)) + "\n")

    def write(self, vault, note, text, author, when, session="aaaaaaaaaaaa", name="x",
              served=(), lands=True, tag="#stated"):
        """One write: the log entry, with the note's real checksums around it, and the
        line in the note unless `lands` is false. Returns the entry."""
        line = self.line(text, name, author, tag)
        order = self.orders[vault] = self.orders.get(vault, 0) + 1
        entry = {"v": 1, "id": f"{session}.{order}", "order": order, "time": when + "Z",
                 "session": session, "author": self.ids.get(author, author), "vault": vault,
                 "note": note, "before": self.checksum(vault, note),
                 "after": self.checksum(vault, note, line + "\n"), "lines": [line],
                 "served": {"code": [], "commits": [], "notes": list(served), "tools": {}}}
        self.log(vault, session, entry)
        if lands:
            self.append(vault, note, line)
        return entry

    def append(self, vault, note, line):
        path = self.path(vault, *note.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a") as file:
            file.write(line + "\n")


def served(vault, entry):
    return {"vault": vault, "path": entry["note"], "checksum": entry["after"]}


class Case(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Root(holder.name)
        self.root.author("team/harbour", "aaaaaaa1", ["person:mina"])
        self.root.author("team/harbour", "bbbbbbb1", ["person:tomas", "agent:harbour-bot"],
                         owners="agent:harbour-bot=team:harbour")
        self.root.author("person/tomas", "bbbbbbb2", ["person:tomas"])
        self.root.author("org", "ccccccc1", ["agent:harbour-bot"],
                         owners="agent:harbour-bot=team:harbour")

    def use(self, weeks=4, codes=None, session_days=()):
        return measure.use(self.root.dir, START, weeks, codes, session_days)

    def rows(self, **kwargs):
        return {(row["who"], row["week"]): (row["write_days"], row["writes"],
                                            row["shared_writes"], row["colleague_notes"])
                for row in self.use(**kwargs)["rows"]}


class Use(Case):
    def test_days_weeks_and_vault_kinds(self):
        write = self.root.write
        write("team/harbour", "a.md", "one", "aaaaaaa1", "2027-03-01T09:00:00")
        write("team/harbour", "a.md", "two", "aaaaaaa1", "2027-03-01T23:59:59")
        write("team/harbour", "a.md", "three", "aaaaaaa1", "2027-03-02T00:00:00")
        write("team/harbour", "a.md", "four", "aaaaaaa1", "2027-03-08T00:00:00")
        write("team/harbour", "b.md", "five", "bbbbbbb1", "2027-03-07T23:59:59")
        write("person/tomas", "c.md", "six", "bbbbbbb2", "2027-03-28T23:59:59")
        self.assertEqual(self.rows(), {("person:mina", 1): (2, 3, 3, 0),
                                       ("person:mina", 2): (1, 1, 1, 0),
                                       ("person:tomas", 1): (1, 1, 1, 0),
                                       ("person:tomas", 4): (1, 1, 0, 0)})

    def test_what_is_not_counted(self):
        write = self.root.write
        write("team/harbour", "a.md", "kept", "aaaaaaa1", "2027-03-01T09:00:00")
        write("team/harbour", "a.md", "never landed", "aaaaaaa1", "2027-03-01T09:01:00",
              lands=False)
        write("team/harbour", "a.md", "at the kick-off", "aaaaaaa1", "2027-03-03T00:00:00")
        write("team/harbour", "a.md", "that evening", "aaaaaaa1", "2027-03-03T23:59:59")
        write("team/harbour", "a.md", "the day before", "aaaaaaa1", "2027-02-28T23:59:59")
        write("team/harbour", "a.md", "the day after", "aaaaaaa1", "2027-03-29T00:00:00")
        write("team/harbour", "a.md", "nobody", "dddddddd", "2027-03-01T09:03:00")
        self.root.log("team/harbour", "aaaaaaaaaaaa", "{not json")
        self.root.log("team/harbour", "aaaaaaaaaaaa", {"v": 1, "id": "x.1", "note": "a.md"})
        self.root.log("team/harbour", "aaaaaaaaaaaa", [1, 2])
        kick_off = {datetime.date(2027, 3, 3)}
        result = self.use(session_days=kick_off)
        self.assertEqual(self.rows(session_days=kick_off), {("person:mina", 1): (1, 1, 1, 0)})
        self.assertEqual(result["skipped"], {
            "abandoned": 1, "damaged": 3, "rejected_authors": 0, "unknown_author": 1,
            "outside": 2, "session_day": 2})
        self.assertEqual(result["session_days"], ["2027-03-03"])
        self.assertEqual(self.rows(), {("person:mina", 1): (2, 3, 3, 0)})

    def test_an_entry_with_a_field_of_the_wrong_type_is_damaged_not_a_crash(self):
        good = self.root.write("team/harbour", "a.md", "kept", "aaaaaaa1", "2027-03-01T09:00:00",
                               served={"not": "a list"})
        changes = ({"order": "7"}, {"order": True}, {"order": 2 ** 53 + 1}, {"order": -1},
                   {"author": ["aaaaaaa1"]}, {"before": {"a": 1}}, {"after": 5},
                   {"after": None}, {"after": "sha256:abc"}, {"before": "md5:" + "0" * 64},
                   {"after": good["after"] + "\n"}, {"before": good["after"] + "\n"},
                   {"lines": ["x", 1]}, {"lines": []}, {"lines": [""]}, {"lines": ["a\nb"]},
                   {"lines": ["a\rb"]}, {"time": "2027-03-01T09:00:00Z\n"},
                   {"time": "2027-03-01 09:00"}, {"time": "2027-03-01T09:00:00+01:00"},
                   {"time": "2027-02-30T09:00:00Z"}, {"time": None}, {"id": 3}, {"id": ""},
                   {"id": good["id"] + "\n"}, {"id": "x.2"}, {"author": good["author"] + " "},
                   {"id": "aaaaaaaaaaaa.0"}, {"id": "aaaaaaaaaaaa.01"},
                   {"id": "bbbbbbbbbbbb.1"}, {"session": "bbbbbbbbbbbb"}, {"session": None},
                   {"note": "a.md\n"}, {"note": "/a.md"}, {"note": "./a.md"},
                   {"note": "b/../a.md"}, {"note": "a.md/"}, {"note": "a\x7f.md"},
                   {"note": None})
        for change in changes:
            self.root.log("team/harbour", "aaaaaaaaaaaa", dict(good, **change))
        other = dict(good, session="cccccccccccc")
        self.root.log("team/harbour", "cccccccccccc",
                      dict(other, id="cccccccccccc.2", order=2, served=[1]))
        self.root.log("team/harbour", "cccccccccccc", dict(
            other, id="cccccccccccc.3", order=3,
            served={"notes": [{"vault": "team/harbour", "path": 4, "checksum": None}, 7]}))
        self.root.log("team/harbour", "aaaaaaaaaaaa", {
            "v": 1, "write": good["id"], "vault": "team/harbour", "notes": [3, {"path": ["a"]}]})
        # A read line whose write id has a newline after it would join nothing, unseen.
        self.root.log("team/harbour", "aaaaaaaaaaaa", {
            "v": 1, "write": good["id"] + "\n", "vault": "team/harbour", "notes": []})
        self.root.log("team/harbour", "cccccccccccc",
                      dict(other, id="cccccccccccc.4", order=2 ** 53))
        result = self.use()
        self.assertEqual(result["skipped"]["damaged"], len(changes) + 1)
        # The four well-formed entries have the same note, checksums and lines: one write.
        self.assertEqual((self.rows(), result["skipped"]["abandoned"]),
                         ({("person:mina", 1): (1, 1, 1, 0)}, 3))

    def test_of_two_writes_from_one_checksum_the_one_the_note_was_found_in_landed(self):
        write = self.root.write
        write("team/harbour", "a.md", "first", "aaaaaaa1", "2027-03-01T09:00:00")
        # Two writes found the note the same. Tomas's never reached it, Mina's did; then
        # Tomas wrote the very same line again, and that one landed.
        lost = write("team/harbour", "a.md", "the same words", "bbbbbbb1", "2027-03-01T09:01:00",
                     lands=False)
        write("team/harbour", "a.md", "Mina's", "aaaaaaa1", "2027-03-01T09:02:00")
        kept = write("team/harbour", "a.md", "the same words", "bbbbbbb1", "2027-03-01T09:03:00")
        self.assertEqual((lost["lines"], lost["before"] == kept["before"]),
                         (kept["lines"], False))
        result = self.use()
        self.assertEqual(self.rows(), {("person:mina", 1): (1, 2, 2, 0),
                                       ("person:tomas", 1): (1, 1, 1, 0)})
        self.assertEqual(result["skipped"]["abandoned"], 1)
        rows, total = measure.sample(self.root.dir, START, 1, "s", 15)
        self.assertEqual((total, len({row["write_id"] for row in rows})), (3, 3))

    def test_an_author_record_that_is_not_its_id_is_no_record(self):
        root = self.root
        root.author("team/harbour", "forged", ["person:priya"], forged=["person:mina"])
        salted = root.author("team/harbour", "salted", ["person:mina"], salt="0123456789abcdef")
        self.assertNotEqual(salted, root.ids["aaaaaaa1"])
        root.write("team/harbour", "a.md", "by the forged record", "forged",
                   "2027-03-01T09:00:00", name="mina")
        root.write("team/harbour", "a.md", "by the salted one", "salted", "2027-03-01T09:01:00",
                   name="mina")
        result = self.use()
        self.assertEqual(self.rows(), {("person:mina", 1): (1, 1, 1, 0)})
        self.assertEqual((result["skipped"]["rejected_authors"],
                          result["skipped"]["unknown_author"]), (1, 1))
        counts = measure.census(root.dir)["counts"]
        self.assertEqual((counts["lines"], counts["clean"], counts["unknown_author"],
                          counts["rejected_authors"]), (2, 1, 1, 1))

    def test_a_version_1_record_is_a_chain_of_one(self):
        folder = self.root.path("team/harbour", ".exograph", "authors")
        with open(os.path.join(folder, "015ee0e9.md"), "w") as file:
            file.write("---\ntype: author\nid: 015ee0e9\nkind: ai\nprincipal: alex\n"
                       "agent: claude-code\nmodel: anthropic/claude-fable-5-2\n"
                       "model_trust: client-reported\nharness: claude-code 2.1.332\n"
                       "harness_trust: client-reported\ncreated: 2026-11-30\n---\n")
        authors, rejected = measure.read_authors(self.root.path("team/harbour"))
        self.assertEqual((authors["015ee0e9"]["chain"], rejected), (["agent:claude-code"], 0))
        # Its id does not hash a trust label, so one typed into the file proves nothing.
        with open(os.path.join(folder, "015ee0e9.md")) as file:
            text = file.read().replace("kind: ai\n", "kind: ai\nidentity_trust: credential\n")
        with open(os.path.join(folder, "015ee0e9.md"), "w") as file:
            file.write(text)
        authors, rejected = measure.read_authors(self.root.path("team/harbour"))
        self.assertEqual((authors["015ee0e9"]["identity_trust"], rejected), ("local", 0))
        self.assertEqual(measure.author_id({
            "kind": "ai", "chain": "person:alice > agent:alice-assistant > agent:review-bot",
            "owners": "agent:alice-assistant=person:alice; agent:review-bot=team:platform",
            "identity_trust": "credential", "model": "anthropic/claude-opus-5-5",
            "model_trust": "client-reported", "harness": "claude-code 2.1.334",
            "harness_trust": "client-reported"}), "6907aef2")       # contract 7.5

    def test_a_time_with_a_fraction_of_a_second_is_a_time(self):
        entry = self.root.write("team/harbour", "a.md", "kept", "aaaaaaa1", "2027-03-07T23:59:59")
        path = self.root.path("team/harbour", ".exograph", "writes", "2027-03",
                              "aaaaaaaaaaaa.jsonl")
        with open(path, "w") as file:
            file.write(json.dumps(dict(entry, time="2027-03-07T23:59:59.875Z")) + "\n")
        result = self.use()
        self.assertEqual((self.rows(), result["skipped"]["damaged"]),
                         ({("person:mina", 1): (1, 1, 1, 0)}, 0))

    def test_entries_from_before_the_order_was_logged_go_by_time_as_a_time(self):
        # The same lines twice with no `order`: the later one is the write. Mina's is
        # the later by half a second, though as text its time sorts first.
        first = self.root.write("team/harbour", "a.md", "once", "bbbbbbb1",
                                "2027-03-01T09:00:00", lands=False)
        del first["order"]
        retry = dict(first, id="bbbbbbbbbbbb.1", session="bbbbbbbbbbbb",
                     author=self.root.ids["aaaaaaa1"], time="2027-03-01T09:00:00.500Z")
        path = self.root.path("team/harbour", ".exograph", "writes", "2027-03")
        with open(os.path.join(path, "aaaaaaaaaaaa.jsonl"), "w") as file:
            file.write(json.dumps(first) + "\n")
        self.root.log("team/harbour", "bbbbbbbbbbbb", retry)
        self.root.append("team/harbour", "a.md", first["lines"][0])
        self.assertEqual(self.rows(), {("person:mina", 1): (1, 1, 1, 0)})
        self.assertLess("2027-03-01T09:00:00.500Z", "2027-03-01T09:00:00Z")
        # Every digit of a fraction counts, more of them than a float holds.
        times = ["2027-03-01T09:00:00Z", "2027-03-01T09:00:00.100000000000000001Z",
                 "2027-03-01T09:00:00.100000000000000002Z", "2027-03-01T09:00:00.15Z",
                 "2027-03-01T09:00:00.2Z", "2027-03-01T09:00:01Z"]
        keys = [measure.instant(time) for time in times]
        self.assertEqual((keys, len(set(keys))), (sorted(keys), len(times)))
        self.assertEqual(measure.instant("2027-03-01T09:00:00.10Z"),
                         measure.instant("2027-03-01T09:00:00.1Z"))

    @unittest.skipIf(os.geteuid() == 0, "root reads every folder")
    def test_a_folder_that_cannot_be_read_stops_the_count(self):
        self.root.write("team/harbour", "deep/a.md", "kept", "aaaaaaa1", "2027-03-01T09:00:00")
        for parts in ((".exograph", "writes", "2027-03"), (".exograph", "writes"),
                      (".exograph",), ("deep",)):
            folder = self.root.path("team/harbour", *parts)
            os.chmod(folder, 0)
            try:
                with self.assertRaises((measure.Problem, OSError)):
                    self.use()
                with self.assertRaises((measure.Problem, OSError)):
                    measure.census(self.root.dir)
                said = io.StringIO()
                with contextlib.redirect_stderr(said), contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(measure.main(["census", "--root", self.root.dir]), 2)
                    self.assertEqual(measure.main(["use", "--root", self.root.dir,
                                                   "--start", "2027-03-01"]), 2)
                self.assertEqual(said.getvalue().count("measure.py: cannot read"), 2)
            finally:
                os.chmod(folder, 0o700)
        self.assertEqual(self.rows(), {("person:mina", 1): (1, 1, 1, 0)})
        # Names that can be listed and not looked at: the vault would pass for no folder.
        folder = os.path.join(self.root.dir, "vaults", "team")
        os.chmod(folder, 0o400)
        try:
            with self.assertRaises(OSError):
                self.use()
            with self.assertRaises(OSError):
                measure.census(self.root.dir)
        finally:
            os.chmod(folder, 0o700)

    def test_a_pipe_is_no_note_and_a_file_is_no_place_for_vaults(self):
        self.root.write("team/harbour", "a.md", "kept", "aaaaaaa1", "2027-03-01T09:00:00")
        # A note that is a pipe would never answer: it is no note, and nothing waits on it.
        entry = self.root.write("team/harbour", "pipe.md", "never there", "aaaaaaa1",
                                "2027-03-01T09:05:00", lands=False)
        os.mkfifo(self.root.path("team/harbour", *entry["note"].split("/")))
        self.assertEqual(self.use()["skipped"]["abandoned"], 1)
        self.assertEqual(measure.census(self.root.dir)["counts"]["lines"], 1)
        # A file where the vaults of a kind should be is a root this cannot count.
        with open(os.path.join(self.root.dir, "vaults", "agent"), "x"):
            pass
        with self.assertRaisesRegex(measure.Problem, "agent is not a folder"):
            self.use()
        with self.assertRaisesRegex(measure.Problem, "agent is not a folder"):
            measure.census(self.root.dir)
        os.remove(os.path.join(self.root.dir, "vaults", "agent"))

    def test_a_retry_with_the_same_lines_counts_once(self):
        first = self.root.write("team/harbour", "a.md", "once", "aaaaaaa1",
                                "2027-03-01T09:00:00", lands=False)
        again = dict(first, id="bbbbbbbbbbbb.1", order=2, session="bbbbbbbbbbbb",
                     time="2027-03-02T09:00:00Z")
        self.root.log("team/harbour", "bbbbbbbbbbbb", again)
        self.root.append("team/harbour", "a.md", first["lines"][0])
        self.assertEqual(self.rows(), {("person:mina", 1): (1, 1, 1, 0)})
        self.assertEqual(self.use()["skipped"]["abandoned"], 1)

    def test_a_colleagues_line_in_what_the_session_was_served(self):
        write = self.root.write
        mine = write("team/harbour", "a.md", "Mina's", "aaaaaaa1", "2027-03-01T09:00:00")
        # Tomas was served the note as Mina left it, and wrote in his own vault.
        write("person/tomas", "c.md", "after reading Mina", "bbbbbbb2", "2027-03-02T09:00:00",
              served=[served("team/harbour", mine)])
        # Mina was served her own lines only: no colleague.
        write("team/harbour", "a.md", "Mina again", "aaaaaaa1", "2027-03-02T10:00:00",
              served=[served("team/harbour", mine)])
        result = self.use()
        self.assertEqual(self.rows(), {("person:mina", 1): (2, 2, 2, 0),
                                       ("person:tomas", 1): (1, 1, 0, 1)})
        self.assertEqual(result["pairs"], [{"week": 1, "reader": "person:tomas",
                                            "author": "person:mina", "writes": 1}])

    def test_the_note_is_taken_as_it_was_served(self):
        write = self.root.write
        own = write("team/harbour", "b.md", "Tomas first", "bbbbbbb1", "2027-03-01T09:00:00")
        write("team/harbour", "b.md", "Mina later", "aaaaaaa1", "2027-03-01T10:00:00")
        # Served before Mina's line was there, written after it: not a read of hers.
        write("person/tomas", "c.md", "from my own note", "bbbbbbb2", "2027-03-01T11:00:00",
              served=[served("team/harbour", own)])
        self.assertEqual(self.rows()[("person:tomas", 1)], (1, 2, 1, 0))

    def test_private_notes_and_unknown_states_are_no_colleague_read(self):
        write = self.root.write
        private = write("person/tomas", "c.md", "Tomas's own", "bbbbbbb2", "2027-03-01T09:00:00")
        write("team/harbour", "a.md", "Mina's", "aaaaaaa1", "2027-03-01T10:00:00", served=[
            served("person/tomas", private),
            {"vault": "team/harbour", "path": "a.md", "checksum": "sha256:never-logged"},
            {"vault": "team/gone", "path": "a.md", "checksum": "sha256:x"}, "damaged"])
        self.assertEqual(self.rows()[("person:mina", 1)], (1, 1, 1, 0))

    def test_a_line_from_a_session_day_still_counts_as_a_colleagues_when_read_later(self):
        write = self.root.write
        seeded = write("team/harbour", "a.md", "at the kick-off", "aaaaaaa1", "2027-03-01T10:00:00")
        write("person/tomas", "c.md", "the day after", "bbbbbbb2", "2027-03-02T09:00:00",
              served=[served("team/harbour", seeded)])
        kick_off = {datetime.date(2027, 3, 1)}
        self.assertEqual(self.rows(session_days=kick_off), {("person:tomas", 1): (1, 1, 0, 1)})
        # Mina has no row of her own that week, and is still one of the two people.
        self.assertEqual(self.use(weeks=1, session_days=kick_off)["pair_counts"],
                         {"from_week": 1, "people": 2, "distinct": 1, "possible": 2})

    def test_a_read_line_in_another_vault_completes_the_read_set(self):
        write = self.root.write
        mine = write("team/harbour", "a.md", "Mina's", "aaaaaaa1", "2027-03-01T09:00:00")
        # The team agent wrote to `org`, whose log may not name a team note (contract 7.5):
        # the note is named by a read line in the team vault's log instead.
        entry = write("org", "news.md", "for everyone", "ccccccc1", "2027-03-03T09:00:00",
                      session="cccccccccccc")
        self.root.log("team/harbour", "cccccccccccc", {
            "v": 1, "write": entry["id"], "time": "2027-03-03T09:00:00Z", "vault": "org",
            "notes": [{"path": "a.md", "checksum": mine["after"], "at": 0}]})
        result = self.use()
        self.assertEqual(self.rows()[("agent:harbour-bot", 1)], (1, 1, 1, 1))
        self.assertEqual(result["pairs"], [{"week": 1, "reader": "agent:harbour-bot",
                                            "author": "person:mina", "writes": 1}])
        self.assertEqual(result["skipped"]["damaged"], 0)
        # An agent acting alone is no member: it is in no count of pairs of people.
        self.assertEqual(result["pair_counts"]["distinct"], 0)

    def test_a_note_only_an_agent_wrote_in_is_no_colleagues(self):
        write = self.root.write
        news = write("org", "news.md", "from the bot alone", "ccccccc1", "2027-03-01T09:00:00")
        write("person/tomas", "c.md", "after the bot", "bbbbbbb2", "2027-03-02T09:00:00",
              served=[served("org", news)])
        result = self.use()
        self.assertEqual(self.rows()[("person:tomas", 1)], (1, 1, 0, 0))
        self.assertEqual(result["pairs"], [{"week": 1, "reader": "person:tomas",
                                            "author": "agent:harbour-bot", "writes": 1}])

    def test_a_read_line_completes_only_the_write_of_the_vault_it_names(self):
        write = self.root.write
        mine = write("team/harbour", "a.md", "Mina's", "aaaaaaa1", "2027-03-01T09:00:00")
        entry = write("person/tomas", "c.md", "Tomas's own", "bbbbbbb2", "2027-03-03T09:00:00")
        self.root.log("team/harbour", "aaaaaaaaaaaa", {
            "v": 1, "write": entry["id"], "time": "2027-03-03T09:00:00Z", "vault": "org",
            "notes": [{"path": "a.md", "checksum": mine["after"], "at": 0}]})
        self.assertEqual(self.rows()[("person:tomas", 1)], (1, 1, 0, 0))
        self.assertEqual(self.use()["pairs"], [])

    def test_pairs_are_by_week_and_counted_among_people_after_week_1(self):
        write = self.root.write
        mine = write("team/harbour", "a.md", "Mina's", "aaaaaaa1", "2027-03-01T09:00:00")
        for when in ("2027-03-02T09:00:00", "2027-03-09T09:00:00", "2027-03-10T09:00:00"):
            write("person/tomas", "c.md", "after Mina, " + when, "bbbbbbb2", when,
                  served=[served("team/harbour", mine)])
        result = self.use()
        self.assertEqual(result["pairs"], [
            {"week": 1, "reader": "person:tomas", "author": "person:mina", "writes": 1},
            {"week": 2, "reader": "person:tomas", "author": "person:mina", "writes": 2}])
        self.assertEqual(result["pair_counts"], {"from_week": 2, "people": 2, "distinct": 1,
                                                 "possible": 2})
        codes = {"person:mina": "M01", "person:tomas": "M02", "person:priya": "M03",
                 "agent:harbour-bot": "A01"}
        with_codes = self.use(codes=codes)
        self.assertEqual(with_codes["pair_counts"], {"from_week": 2, "people": 3, "distinct": 1,
                                                     "possible": 6})
        self.assertNotIn("pairs", with_codes)     # who read whom never goes on a sheet
        week_one_only = self.use(weeks=1)["pair_counts"]
        self.assertEqual((week_one_only["from_week"], week_one_only["distinct"]), (1, 1))

    def test_someone_who_asked_to_be_left_out(self):
        write = self.root.write
        mine = write("team/harbour", "a.md", "Mina's", "aaaaaaa1", "2027-03-09T09:00:00")
        write("person/tomas", "c.md", "after Mina", "bbbbbbb2", "2027-03-10T09:00:00",
              served=[served("team/harbour", mine)])
        result = self.use(weeks=2, codes={"person:mina": "-", "person:tomas": "M02"})
        self.assertEqual({(row["who"], row["week"]): row["writes"] for row in result["rows"]},
                         {("M02", 1): 0, ("M02", 2): 1})
        self.assertEqual(result["rows"][1]["colleague_notes"], 0)
        self.assertEqual((result["pair_counts"]["people"], result["pair_counts"]["distinct"]),
                         (1, 0))
        # Nothing in what goes to the supervisor says how much was left out.
        without = self.use(weeks=2, codes={"person:mina": "-", "person:tomas": "M02"})
        self.root.write("team/harbour", "a.md", "more of Mina's", "aaaaaaa1",
                        "2027-03-11T09:00:00")
        self.assertEqual(self.use(weeks=2, codes={"person:mina": "-", "person:tomas": "M02"}),
                         without)

    def test_everyone_who_wrote_has_a_code_whether_their_writes_count_or_not(self):
        write = self.root.write
        mine = write("team/harbour", "a.md", "at the kick-off", "aaaaaaa1", "2027-03-01T09:00:00")
        write("person/tomas", "c.md", "the week after", "bbbbbbb2", "2027-03-09T09:00:00",
              served=[served("team/harbour", mine)])
        with self.assertRaisesRegex(measure.Problem, "no row for person:mina"):
            self.use(codes={"person:tomas": "M02"}, session_days={datetime.date(2027, 3, 1)})

    def test_codes_replace_names_and_give_a_row_to_everyone(self):
        self.root.write("team/harbour", "a.md", "one", "aaaaaaa1", "2027-03-09T09:00:00")
        codes = {"person:mina": "M01", "person:tomas": "M02"}
        self.assertEqual(self.rows(weeks=2, codes=codes),
                         {("M01", 1): (0, 0, 0, 0), ("M01", 2): (1, 1, 1, 0),
                          ("M02", 1): (0, 0, 0, 0), ("M02", 2): (0, 0, 0, 0)})
        self.assertNotIn("mina", json.dumps(self.use(codes=codes)))
        with self.assertRaisesRegex(measure.Problem, "no row for person:mina"):
            self.use(codes={"person:tomas": "M02"})

    def test_a_codes_file(self):
        path = os.path.join(self.root.dir, "codes.csv")
        with open(path, "w") as file:
            file.write("person:mina,M01\nagent:harbour-bot,A01\n")
        self.assertEqual(measure.read_codes(path), {"person:mina": "M01",
                                                    "agent:harbour-bot": "A01"})
        with open(path, "w") as file:
            file.write("person:mina,-\nperson:tomas,-\nperson:priya,M103\n")
        self.assertEqual(measure.read_codes(path)["person:tomas"], "-")
        for bad in ("mina,M01\n", "person:mina\n", "person:mina,M01\nperson:mina,M02\n",
                    "person:mina,M01\nperson:tomas,M01\n", "person:mina, \n",
                    "person:mina,Mina\n", "person:mina,m01\n", "person:mina,M1\n",
                    "person:Mina Park,M01\n"):
            with open(path, "w") as file:
                file.write(bad)
            with self.assertRaises(measure.Problem, msg=bad):
                measure.read_codes(path)

    def test_a_folder_that_is_no_root(self):
        with tempfile.TemporaryDirectory() as empty:
            with self.assertRaisesRegex(measure.Problem, "no vaults/"):
                measure.use(empty, START, 4)


class Census(Case):
    def test_a_line_id_is_the_contracts(self):
        self.assertEqual(measure.line_id(CONTRACT_LINE), "7eb7bae91f7a")
        self.assertEqual(measure.line_id("  " + CONTRACT_LINE + "  "), "7eb7bae91f7a")

    def test_each_defect_the_files_can_show(self):
        root = self.root
        root.author("team/harbour", "eeeeeee1", ["person:mina"], trust="local")
        root.write("team/harbour", "a.md", "clean", "aaaaaaa1", "2027-03-01T09:00:00", name="mina")
        root.write("team/harbour", "a.md", "through the bot", "bbbbbbb1", "2027-03-01T09:01:00",
                   name="harbour-bot", tag="#inferred")
        root.write("team/harbour", "a.md", "over stdio", "eeeeeee1", "2027-03-01T09:02:00",
                   name="mina")
        root.write("team/harbour", "a.md", "another name", "aaaaaaa1", "2027-03-01T09:03:00",
                   name="tomas")
        root.write("team/harbour", "a.md", "no tag", "aaaaaaa1", "2027-03-01T09:04:00",
                   name="mina", tag="")
        # Logged for Tomas's bot, stamped for Mina: each record is sound, the two disagree.
        entry = root.write("team/harbour", "a.md", "whose", "bbbbbbb1", "2027-03-01T09:05:00",
                           lands=False)
        swapped = root.line("whose", "mina", "aaaaaaa1")
        root.log("team/harbour", "aaaaaaaaaaaa", dict(entry, id="aaaaaaaaaaaa.99", order=99,
                                                        lines=[swapped]))
        root.append("team/harbour", "a.md", swapped)
        for typed in ("- [decision] typed by hand #stated",
                      "- [decision] a stamp with no id #stated (by:mina 2027-03-01)",
                      "- [decision] an id nobody has #hunch (by:mina@ffffffff 2027-03)",
                      root.line("a forged stamp", "mina", "aaaaaaa1")):
            root.append("team/harbour", "a.md", typed)
        # None of these is an observation line of a derived note.
        root.append("team/harbour", "a.md", "- [ ] a checkbox\n- [x] done\n- plain bullet\n"
                    "```\n- [decision] inside a fence #stated\n```\n~~~~\n- [fact] and here\n~~~~")
        root.append("team/harbour", "a.md", "````markdown\n```\n- [fact] a fence in a fence\n"
                    "~~~~\n- [fact] still inside\n```` not a close\n- [fact] nor here\n`````")
        root.append("team/harbour", "sources/raw.md", "- [decision] an immutable source #stated")
        root.append("team/harbour", ".exograph/notes.md", "- [decision] not a note #stated")
        root.append("team/harbour", "front.md", "---\ntitle: - [decision] in frontmatter\n---\n"
                    + root.line("after frontmatter", "mina", "aaaaaaa1"))
        root.append("person/tomas", "c.md", "- [decision] private, and not looked at")
        result = measure.census(root.dir, listed=True)
        self.assertEqual(result["counts"], {
            "lines": 11, "clean": 2, "unstamped": 1, "no_author_id": 1, "unknown_author": 1,
            "stamp_mismatch": 1, "unlogged": 5, "log_mismatch": 1, "local_identity": 1,
            "no_provenance": 1, "rejected_authors": 0})
        self.assertEqual(len(result["places"]), 9)

        self.assertEqual({key for place in result["places"] for key in place},
                         {"vault", "line_id", "defects"})
        only = measure.census(root.dir, wanted=["person/tomas"])
        self.assertEqual((only["counts"]["lines"], only["counts"]["unstamped"]), (1, 1))
        self.assertNotIn("places", only)
        with self.assertRaisesRegex(measure.Problem, "no vault team/harbor"):
            measure.census(root.dir, wanted=["team/harbor"])

    def test_a_line_copied_by_hand_is_logged_once_and_there_twice(self):
        root = self.root
        entry = root.write("team/harbour", "a.md", "said once", "aaaaaaa1", "2027-03-01T09:00:00",
                           name="mina")
        root.append("team/harbour", "a.md", entry["lines"][0])
        counts = measure.census(root.dir)["counts"]
        self.assertEqual((counts["lines"], counts["clean"], counts["unlogged"]), (2, 1, 1))
        # The same words written twice through the server are two writes, and both clean.
        root.write("team/harbour", "b.md", "said twice", "aaaaaaa1", "2027-03-01T09:01:00",
                   name="mina")
        root.write("team/harbour", "b.md", "said twice", "aaaaaaa1", "2027-03-01T09:02:00",
                   name="mina")
        counts = measure.census(root.dir)["counts"]
        self.assertEqual((counts["lines"], counts["clean"], counts["unlogged"]), (4, 3, 1))


class Sample(Case):
    def setUp(self):
        super().setUp()
        for number in range(30):
            self.root.write("team/harbour", "a.md", f"week one, line {number}", "aaaaaaa1",
                            "2027-03-02T09:00:00", name="mina")
        self.root.write("team/harbour", "a.md", "week two", "bbbbbbb1", "2027-03-09T09:00:00",
                        name="harbour-bot", tag="#inferred")
        self.root.write("team/harbour", "a.md", "at a session", "aaaaaaa1",
                        "2027-03-10T09:00:00")
        self.root.write("person/tomas", "c.md", "private", "bbbbbbb2", "2027-03-09T09:00:00")

    def test_the_draw_is_fixed_by_the_seed_and_the_week(self):
        first, total = measure.sample(self.root.dir, START, 1, "pilot-a", 15)
        again, _ = measure.sample(self.root.dir, START, 1, "pilot-a", 15)
        other, _ = measure.sample(self.root.dir, START, 1, "pilot-b", 15)
        self.assertEqual((len(first), total), (15, 30))
        self.assertEqual(first, again)
        self.assertNotEqual([row["text"] for row in first], [row["text"] for row in other])
        self.assertEqual(len({row["text"] for row in first}), 15)
        self.assertEqual([row["row"] for row in first], list(range(1, 16)))

    def test_only_the_weeks_shared_lines_from_days_with_no_session(self):
        session = {datetime.date(2027, 3, 10)}
        self.assertEqual(measure.sample(self.root.dir, START, 2, "pilot-a", 15)[1], 2)
        rows, total = measure.sample(self.root.dir, START, 2, "pilot-a", 15, None, session)
        self.assertEqual((len(rows), total), (1, 1))
        row = rows[0]
        self.assertEqual(
            (row["vault"], row["note"], row["actor"], row["chain"], row["owners"],
             row["identity_trust"], row["kind"], row["provenance"], row["written"]),
            ("team/harbour", "a.md", "agent:harbour-bot", "person:tomas > agent:harbour-bot",
             "agent:harbour-bot=team:harbour", "credential", "ai", "inferred", "2027-03-09"))
        self.assertEqual(row["line_id"], measure.line_id(row["text"]))
        self.assertEqual(measure.sample(self.root.dir, START, 3, "pilot-a", 15), ([], 0))
        private, _ = measure.sample(self.root.dir, START, 2, "pilot-a", 15, ["person/tomas"])
        self.assertEqual([row["vault"] for row in private], ["person/tomas"])
        with self.assertRaisesRegex(measure.Problem, "no vault team/other"):
            measure.sample(self.root.dir, START, 2, "pilot-a", 15, ["team/other"])

    def sheet(self, rows, columns=measure.TEAM_SHEET):
        path = os.path.join(self.root.dir, "sheet.csv")
        with open(path, "w", newline="") as file:
            measure.write_sheet(rows, columns, file)
        return path

    def test_the_sheet_that_leaves_the_team(self):
        rows, _ = measure.sample(self.root.dir, START, 2, "pilot-a", 15, None,
                                 {datetime.date(2027, 3, 10)})
        rows[0].update(judged_by="self", code="wrong_for", cause="client_setup",
                       notes="Tomas says he never asked the bot")
        stripped = measure.strip(self.sheet(rows), "pilot-a")
        self.assertEqual(stripped, [{
            "series": "pilot-a", "week": 2, "week_lines": 1, "week_drawn": 1, "row": 1,
            "vault_kind": "team",
            "actor_kind": "agent", "chain_length": 2, "identity_trust": "credential",
            "provenance": "inferred", "judged_by": "self", "code": "wrong_for",
            "cause": "client_setup"}])
        self.assertEqual(list(stripped[0]), measure.SHEET)
        with self.assertRaisesRegex(measure.Problem, "not a team sheet"):
            measure.strip(self.sheet(stripped, measure.SHEET), "pilot-a")
        self.assertEqual(measure.rate([self.sheet(stripped, measure.SHEET)])["errors"], 1)
        with self.assertRaisesRegex(measure.Problem, "not a sample sheet: it has no column"):
            measure.rate([self.sheet([{"row": "1", "judged_by": "self"}], ["row", "judged_by"])])

    def test_the_rows_that_leave_are_in_another_order_and_numbered_again(self):
        rows, _ = measure.sample(self.root.dir, START, 1, "pilot-a", 15)
        for row in rows:
            row.update(judged_by="self", code="ok")
        rows[6].update(code="wrong_actor", cause="shared_token")
        orders = set()
        for _ in range(20):
            stripped = measure.strip(self.sheet(rows), "pilot-a")
            self.assertEqual([row["row"] for row in stripped], list(range(1, 16)))
            self.assertEqual(sorted(row["code"] for row in stripped),
                             ["ok"] * 14 + ["wrong_actor"])
            orders.add(next(row["row"] for row in stripped if row["code"] == "wrong_actor"))
        self.assertGreater(len(orders), 1)      # row 7 of the team's sheet is not row 7 here
        # A sheet that lost a row in editing is not a smaller draw.
        with self.assertRaisesRegex(measure.Problem, "does not hold rows 1 to 15"):
            measure.strip(self.sheet(rows[:6] + rows[7:]), "pilot-a")
        stripped = self.sheet(measure.strip(self.sheet(rows), "pilot-a"), measure.SHEET)
        self.assertEqual(measure.rate([stripped])["errors"], 1)
        with open(stripped) as file:
            kept = [line for line in file if ",wrong_actor," not in line]
        with open(stripped, "w") as file:
            file.writelines(kept)
        with self.assertRaisesRegex(measure.Problem, "does not hold rows 1 to 15"):
            measure.rate([stripped])

    def test_a_sheet_with_a_row_cut_short_is_refused(self):
        rows, _ = measure.sample(self.root.dir, START, 1, "pilot-a", 15)
        for row in rows:
            row.update(judged_by="self", code="wrong_actor", cause="shared_token")
        stripped = self.sheet(measure.strip(self.sheet(rows), "pilot-a"), measure.SHEET)
        with open(stripped) as file:
            lines = file.read().split("\n")
        self.assertTrue(lines[3].endswith(",self,wrong_actor,shared_token"))
        for cut in (lines[3][:-len(",wrong_actor,shared_token")], lines[3] + ",more"):
            with open(stripped, "w") as file:
                file.write("\n".join(lines[:3] + [cut] + lines[4:]))
            with self.assertRaisesRegex(measure.Problem, "line 4: the row has not the cells"):
                measure.rate([stripped])

    def test_the_lines_of_someone_left_out_are_not_drawn(self):
        self.root.author("team/harbour", "bbbbbbb2", ["person:tomas"])
        self.root.write("team/harbour", "a.md", "Tomas, in week one", "bbbbbbb2",
                        "2027-03-03T09:00:00")
        # A line whose author record is gone: nobody can say it is not Mina's.
        self.root.write("team/harbour", "a.md", "nobody's, by the files", "0123abcd",
                        "2027-03-03T09:01:00")
        codes = {"person:mina": "-", "person:tomas": "M02"}
        everyone, total = measure.sample(self.root.dir, START, 1, "pilot-a", 100)
        rows, left = measure.sample(self.root.dir, START, 1, "pilot-a", 100, codes=codes)
        self.assertEqual((total, len(everyone), left), (32, 32, 1))
        self.assertEqual([(row["chain"], row["text"].split(" (by:")[0], row["week_lines"],
                           row["week_drawn"]) for row in rows],
                         [("person:tomas", "- [decision] Tomas, in week one #stated", 1, 1)])
        # With nobody left out, the line without an author is drawn like any other.
        self.assertEqual(measure.sample(self.root.dir, START, 1, "pilot-a", 100,
                                        codes=dict(codes, **{"person:mina": "M01"}))[1], 32)
        # Everyone with a line has a code, as for the count of use.
        with self.assertRaisesRegex(measure.Problem, "no row for person:tomas"):
            measure.sample(self.root.dir, START, 1, "pilot-a", 100, codes={"person:mina": "-"})
        # What the command says of the draw gives no number of what was kept back.
        path = os.path.join(self.root.dir, "codes.csv")
        with open(path, "w") as file:
            file.write("person:mina,-\nperson:tomas,M02\n")
        said = io.StringIO()
        with contextlib.redirect_stderr(said), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(measure.main(["sample", "--root", self.root.dir, "--start",
                                           "2027-03-01", "--week", "1", "--seed", "pilot-a",
                                           "--codes", path]), 0)
        self.assertEqual(said.getvalue(), "1 of the 1 lines of week 1 that can be drawn\n")

    def test_a_logged_line_that_is_no_observation_of_the_note_is_not_drawn(self):
        entry = self.root.write("team/harbour", "fenced.md", "kept as it was", "aaaaaaa1",
                                "2027-03-16T09:00:00")
        other = self.root.write("team/harbour", "fenced.md", "put in a fence by hand",
                                "aaaaaaa1", "2027-03-16T09:01:00")
        with open(self.root.path("team/harbour", "fenced.md"), "w") as file:
            file.write("\n".join([entry["lines"][0], "```", other["lines"][0], "```", ""]))
        rows, total = measure.sample(self.root.dir, START, 3, "pilot-a", 15)
        self.assertEqual((total, [row["text"] for row in rows]), (1, entry["lines"]))
        self.assertEqual(measure.census(self.root.dir)["counts"]["lines"], 33)

    def test_an_agent_is_an_agent_whatever_kind_its_table_gives_it(self):
        self.root.author("team/harbour", "reviewer", ["agent:reviewer"], kind="human",
                         owners="agent:reviewer=person:mina")
        self.root.write("team/harbour", "a.md", "reviewed", "reviewer", "2027-03-16T09:00:00",
                        name="reviewer")
        rows, _ = measure.sample(self.root.dir, START, 3, "pilot-a", 15)
        self.assertEqual((rows[0]["kind"], rows[0]["actor"]), ("human", "agent:reviewer"))
        self.assertEqual(measure.strip(self.sheet(rows), "pilot-a")[0]["actor_kind"], "agent")

    def test_nothing_typed_into_a_sheet_leaves_the_team(self):
        rows, _ = measure.sample(self.root.dir, START, 1, "pilot-a", 3)
        for change, message in (({"identity_trust": "Tomas"}, "identity_trust is credential"),
                                ({"provenance": "Tomas said so"}, "provenance is stated"),
                                ({"series": "Mina Park"}, "the series is lowercase"),
                                ({"series": "mina"}, "the series is not pilot-a"),
                                ({"week": "Mina"}, "week is a number"),
                                ({"week_lines": ""}, "week_lines is a number"),
                                ({"row": "2"}, "has this row twice"),
                                ({"vault": "Mina"}, "not one the script wrote"),
                                ({"actor": "Mina"}, "not one the script wrote")):
            bad = [dict(rows[0], **change)] + rows[1:]
            with self.assertRaisesRegex(measure.Problem, message):
                measure.strip(self.sheet(bad), "pilot-a")
        with self.assertRaisesRegex(measure.Problem, "the series is lowercase"):
            measure.strip(self.sheet(rows), "Mina")
        with self.assertRaisesRegex(measure.Problem, "the seed is the series' name"):
            measure.sample(self.root.dir, START, 1, "Pilot A", 3)

    def test_a_checkbox_in_the_log_is_no_line_to_judge(self):
        entry = self.root.write("team/harbour", "todo.md", "x", "aaaaaaa1", "2027-03-16T09:00:00")
        path = self.root.path("team/harbour", ".exograph", "writes", "2027-03",
                              "aaaaaaaaaaaa.jsonl")
        with open(path, "a") as file:
            for number, box in enumerate(("- [x] done", "- [ ] to do", "- relates_to [[A]]"), 80):
                self.root.append("team/harbour", "todo.md", box)
                file.write(json.dumps(dict(entry, id=f"aaaaaaaaaaaa.{number}", order=number,
                                           before=entry["after"], lines=[box],
                                           after=self.root.checksum("team/harbour", "todo.md")))
                           + "\n")
        rows, total = measure.sample(self.root.dir, START, 3, "pilot-a", 15)
        self.assertEqual((total, [row["text"] for row in rows]), (1, entry["lines"]))
        self.assertEqual(measure.census(self.root.dir, ["team/harbour"])["counts"]["lines"], 33)

    def test_a_person_writing_directly(self):
        rows, _ = measure.sample(self.root.dir, START, 1, "pilot-a", 1)
        stripped = measure.strip(self.sheet(rows), "pilot-a")[0]
        self.assertEqual((stripped["actor_kind"], stripped["chain_length"]), ("person", 1))

    def test_codes_and_causes_are_checked(self):
        rows, _ = measure.sample(self.root.dir, START, 1, "pilot-a", 3)
        for change, message in (({"code": "wrong"}, "code is ok, wrong_actor"),
                                ({"code": "wrong_actor", "cause": "aliens"}, "cause is shared"),
                                ({"code": "ok", "cause": "hand_edit"}, "only to an error"),
                                ({"cause": "hand_edit"}, "only to an error"),
                                ({"code": "ok", "judged_by": "Mina"}, "judged_by is self, other")):
            bad = [dict(rows[0], **change)] + rows[1:]
            with self.assertRaisesRegex(measure.Problem, message):
                measure.rate([self.sheet(bad)])

    def test_the_rate_and_its_interval(self):
        rows, _ = measure.sample(self.root.dir, START, 1, "pilot-a", 10)
        for row, code in zip(rows, ["ok"] * 5 + ["wrong_actor", "wrong_kind", "wrong_source",
                                                 "cannot_tell", ""]):
            row["code"] = code
        rows[5]["cause"] = "shared_token"
        result = measure.rate([self.sheet(rows)])
        self.assertEqual((result["series"], result["judged"], result["errors"],
                          result["cannot_tell"], result["not_judged"]), ("pilot-a", 8, 3, 1, 1))
        self.assertEqual(result["weeks"], [{
            "week": 1, "week_lines": 30, "drawn": 10, "judged": 8, "errors": 3, "whole": False,
            "interval_95": measure.interval(3, 8)}])
        self.assertEqual(result["weighted_rate"], 0.375)
        self.assertEqual((result["weighted_covers"], result["weeks_without_rows"]),
                         ({"lines": 30, "of_lines": 30}, [2, 3, 4]))
        self.assertEqual((result["causes"]["shared_token"], result["causes"]["unknown"]), (1, 2))
        self.assertEqual(sum(result["codes"].values()), 9)

    def week(self, number, lines, codes, name):
        rows = [dict.fromkeys(measure.SHEET, "") | {
            "series": "pilot-a", "week": number, "week_lines": lines,
            "week_drawn": len(codes), "row": row,
            "identity_trust": "credential", "provenance": "stated", "judged_by": "other",
            "code": code} for row, code in enumerate(codes, 1)]
        path = os.path.join(self.root.dir, name)
        with open(path, "w", newline="") as file:
            measure.write_sheet(rows, measure.SHEET, file)
        return path

    def test_a_week_with_many_lines_weighs_more_than_one_with_few(self):
        busy = self.week(1, 1500, ["wrong_actor"] * 15, "week1.csv")
        quiet = [self.week(number, 15, ["ok"] * 15, f"week{number}.csv") for number in (2, 3, 4)]
        result = measure.rate([busy] + quiet)
        self.assertEqual((result["errors"], result["judged"]), (15, 60))
        self.assertEqual(result["weighted_rate"], round(1500 / 1545, 4))
        self.assertEqual([week["interval_95"] for week in result["weeks"]],
                         [measure.interval(15, 15)] + [measure.interval(0, 15)] * 3)
        self.assertEqual([week["whole"] for week in result["weeks"]], [False, True, True, True])
        with self.assertRaisesRegex(measure.Problem, "more rows than lines"):
            measure.rate([self.week(4, 2, ["ok"] * 3, "four.csv")])
        self.assertNotIn("interval_95", result)
        nothing = self.week(5, 40, ["cannot_tell", ""], "week5.csv")
        # A sheet of a week outside the weeks reported would change the rate unseen.
        with self.assertRaisesRegex(measure.Problem, "week 5 is not one of weeks 1 to 4"):
            measure.rate([busy] + quiet + [nothing])
        with self.assertRaisesRegex(measure.Problem, "--weeks is at least 1"):
            measure.rate([busy], 0)
        result = measure.rate([busy, nothing], 5)
        self.assertEqual((result["weeks_with_nothing_judged"], result["weighted_rate"],
                          result["weeks"][1]["interval_95"]), ([5], 1.0, None))
        # The estimate says how much of the pilot it rests on, and which weeks gave no row.
        self.assertEqual(result["weighted_covers"], {"lines": 1500, "of_lines": 1540})
        self.assertEqual(measure.rate([busy, nothing], 6)["weeks_without_rows"], [2, 3, 4, 6])
        self.assertEqual(result["weeks_without_rows"], [2, 3, 4])

    def test_sheets_are_of_one_series_and_each_row_is_given_once(self):
        first = self.week(1, 30, ["ok"] * 15, "week1.csv")
        with self.assertRaisesRegex(measure.Problem, "in more than one sheet"):
            measure.rate([first, first])
        other = self.week(2, 30, ["ok"] * 15, "week2.csv")
        with open(other) as file:
            text = file.read().replace("pilot-a", "pilot-b")
        with open(other, "w") as file:
            file.write(text)
        with self.assertRaisesRegex(measure.Problem, "more than one series"):
            measure.rate([first, other])
        again = self.week(1, 31, ["ok"], "again.csv")
        with open(again) as file:
            text = file.read().replace("pilot-a,1,31,1,1,", "pilot-a,1,31,15,16,")
        with open(again, "w") as file:
            file.write(text)
        with self.assertRaisesRegex(measure.Problem, "two numbers of lines"):
            measure.rate([first, again])

    def test_intervals(self):
        self.assertEqual(measure.interval(3, 10), [0.0667, 0.6525])
        self.assertEqual(measure.interval(0, 60), [0.0, 0.0596])
        self.assertEqual(measure.interval(60, 60), [0.9404, 1.0])
        self.assertEqual(measure.interval(1, 1), [0.025, 1.0])
        self.assertIsNone(measure.interval(0, 0))


class Sheets(unittest.TestCase):
    """The blank sheets of field/ have the columns the script and MEASURES.md give them."""

    def header(self, name):
        folder = os.path.join(os.path.dirname(os.path.abspath(__file__)), "field")
        with open(os.path.join(folder, name), newline="") as file:
            rows = list(csv.reader(file))
        self.assertEqual(len(rows), 1, f"{name} is not blank")
        return rows[0]

    def test_the_script_and_the_sheets_agree(self):
        self.assertEqual(self.header("attribution.csv"), measure.SHEET)
        self.assertEqual(self.header("census.csv"), ["series", "week", "lines", "clean",
                                                     *measure.DEFECTS, "rejected_authors"])
        weeks = self.header("weeks.csv")
        self.assertEqual(weeks[:7], ["series", "member", "week", "write_days", "writes",
                                     "shared_writes", "colleague_notes"])
        for name in ("series.csv", "members.csv", "exercises.csv", "incidents.csv"):
            self.assertEqual(self.header(name)[0], "series")

    def test_a_stripped_sheet_has_no_column_that_could_name_someone(self):
        self.assertEqual(set(measure.SHEET) & {"vault", "note", "line_id", "write_id", "actor",
                                               "chain", "owners", "text", "written", "notes"},
                         set())


class CommandLine(Case):
    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = measure.main(list(argv))
        return status, out.getvalue(), err.getvalue()

    def test_each_command(self):
        root = self.root
        root.write("team/harbour", "a.md", "one", "aaaaaaa1", "2027-03-01T09:00:00", name="mina")
        status, out, _ = self.run_main("use", "--root", root.dir, "--start", "2027-03-01")
        self.assertEqual((status, json.loads(out)["rows"][0]["who"]), (0, "person:mina"))
        self.assertEqual(json.loads(out)["weeks"], 8)
        status, out, _ = self.run_main("use", "--root", root.dir, "--start", "2027-03-01",
                                       "--session-day", "2027-03-01")
        self.assertEqual((status, json.loads(out)["rows"]), (0, []))
        status, out, _ = self.run_main("census", "--root", root.dir, "--list")
        self.assertEqual((status, json.loads(out)["counts"]["clean"]), (0, 1))
        status, out, err = self.run_main("sample", "--root", root.dir, "--start", "2027-03-01",
                                         "--week", "1", "--seed", "s")
        self.assertEqual((status, err), (0, "1 of the 1 lines of week 1 that can be drawn\n"))
        self.assertEqual(next(csv.reader(io.StringIO(out))), measure.TEAM_SHEET)
        sheet = os.path.join(root.dir, "team.csv")
        with open(sheet, "w") as file:
            file.write(out.replace(",,,,\n", ",self,ok,,\n"))
        status, out, err = self.run_main("strip", sheet, "--series", "t")
        self.assertEqual((status, out, err), (2, "", f"measure.py: {sheet}, row 1: the series "
                                                     "is not t\n"))
        status, out, _ = self.run_main("strip", "--series", "s", sheet)
        self.assertEqual((status, out.splitlines()[0]), (0, ",".join(measure.SHEET)))
        self.assertNotIn("mina", out)
        self.assertNotIn("a.md", out)
        status, out, _ = self.run_main("rate", sheet)
        self.assertEqual((status, json.loads(out)["judged"]), (0, 1))
        codes = os.path.join(root.dir, "codes.csv")
        with open(codes, "w") as file:
            file.write("person:mina,M01\nperson:tomas,M02\nagent:harbour-bot,A01\n")
        status, out, _ = self.run_main("use", "--root", root.dir, "--start", "2027-03-01",
                                       "--weeks", "1", "--codes", codes)
        self.assertEqual((status, [row["who"] for row in json.loads(out)["rows"]]),
                         (0, ["A01", "M01", "M02"]))
        for name in ("mina", "tomas", "harbour", "a.md"):
            self.assertNotIn(name, out)

    def test_what_the_caller_got_wrong(self):
        for argv, message in (
                (("use", "--root", self.root.dir, "--start", "1 March"), "not a day"),
                (("use", "--root", self.root.dir, "--start", "2027-03-01", "--session-day",
                  "Monday"), "not a day"),
                (("use", "--root", self.root.dir, "--start", "2027-03-01", "--weeks", "0"),
                 "--weeks is at least 1"),
                (("sample", "--root", self.root.dir, "--start", "2027-03-01", "--week", "0",
                  "--seed", "s"), "at least 1"),
                (("use", "--root", os.path.join(self.root.dir, "none"), "--start",
                  "2027-03-01"), "no vaults/")):
            status, out, err = self.run_main(*argv)
            self.assertEqual((status, out), (2, ""))
            self.assertIn(message, err)


if __name__ == "__main__":
    unittest.main()
