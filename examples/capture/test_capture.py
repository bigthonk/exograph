#!/usr/bin/env python3
"""Checks capture.py against a real `exograph serve`.

    python3 examples/capture/test_capture.py [--binary <exograph>] [unittest arguments]

Every test copies fixture/ to a temporary root, runs capture.py as a person would (its
own process, answers typed on standard input), and then looks for itself: at the files,
and through clients of its own, which share no code with capture.py. Python 3.9 or
later and eval/mcp.py of this repository; nothing else, and no network. POSIX only.
"""
import datetime
import fcntl
import json
import os
import pty
import select
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
CAPTURE = os.path.join(HERE, "capture.py")
FLAKY = os.path.join(HERE, "flaky_server.py")
BINARY = os.environ.get("EXOGRAPH_BINARY") or os.path.join(REPO, "target", "release", "exograph")
sys.path[:0] = [os.path.join(REPO, "eval"), HERE]
import capture as client  # noqa: E402  (only for Receipt, which calls one function of it)
import mcp  # noqa: E402
import pending  # noqa: E402  (only for Record)

PROMPT = "anything else to cancel: "
WAIT = 120          # seconds one step of capture.py may take on a busy machine
FRIDAY = "The Juniper launch moves to Friday"
CALL = "planning call, 21 December"
MINE = ["--note", "decisions/launch.md", "--title", "Juniper launch", "--i-decided", CALL, FRIDAY]


def today():
    return datetime.date.today().isoformat()


def own_line(author, text=FRIDAY, where=CALL, category="decision", name="alice"):
    """A person's own decision as contract 4.2 writes it."""
    return "- [%s] %s #stated (by:%s@%s %s) (unsourced - owner fiat, %s) (%s)" % (
        category, text, name, author, today(), where, today())


def record(root):
    """Everything a root keeps: each file and folder outside the derived index and the
    lock, hidden ones included."""
    out = {}
    for folder, dirs, files in os.walk(root):
        if folder == root:
            dirs[:] = [d for d in dirs if d != "index"]
            files = [f for f in files if f != ".lock"]
        out[os.path.relpath(folder, root) + os.sep] = None
        for name in files:
            with open(os.path.join(folder, name), "rb") as f:
                out[os.path.relpath(os.path.join(folder, name), root)] = f.read()
    return out


def files_with(root, words):
    """The files of a root, index included, that hold one of the words as it was typed;
    and how many files of the index were looked through. It finds a copy of what was
    sent, in a note, a log or the activity file. It does not read an index's own form
    of a text."""
    found, indexed = [], 0
    for folder, _, names in os.walk(root):
        for name in names:
            path = os.path.join(folder, name)
            indexed += os.path.relpath(path, root).split(os.sep)[0] == "index"
            with open(path, "rb") as f:
                data = f.read()
            found += [path for word in words if word.encode() in data]
    return found, indexed


class Reader:
    """A client of the test's own: one `exograph serve` as one person."""

    def __init__(self, root, who, binary=None):
        self.server = mcp.Server(binary or BINARY, root, ["--as", who])
        self.server.handshake("capture-test", "1")

    def call(self, tool, **args):
        deadline = time.monotonic() + WAIT
        while True:
            ok, body, _ = self.server.call(tool, args)
            if ok or body["error"]["code"] != "not_indexed" or time.monotonic() > deadline:
                return ok, body
            time.sleep(0.2)

    def line(self, vault, note, number):
        """The typed line at a line number, with its text; None when nothing is there."""
        ok, body = self.call("read", vault=vault, note=note, lines=[number, number], verbosity="detailed")
        if not ok:
            return None
        for line in body.get("lines") or []:
            return dict(line, text=body["text"].rstrip("\n"))
        return None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.server.close()
        self.server.proc.stdout.close()


class Run:
    """capture.py as its own process: what it shows is read up to each question, and the
    answers are typed one at a time."""

    def __init__(self, root, args, who="person:alice", binary=None, env=None, json=True, stdin=subprocess.PIPE):
        argv = [sys.executable, "-B", CAPTURE, "--binary", binary or BINARY, "--root", root,
                "--as", who, "--wait", str(WAIT)] + (["--json"] if json else []) + list(args)
        self.proc = subprocess.Popen(argv, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        # What the person is shown: standard error with --json, else standard output.
        self.screen = self.proc.stderr if json else self.proc.stdout
        self.shown = ""

    def until_asked(self):
        """What was shown since the last answer, up to the next question."""
        start, deadline = len(self.shown), time.monotonic() + WAIT
        fd = self.screen.fileno()
        while not self.shown[start:].endswith(PROMPT):
            if not select.select([fd], [], [], max(0, deadline - time.monotonic()))[0]:
                raise AssertionError("no question within %d s; shown: %s" % (WAIT, self.shown[start:]))
            data = os.read(fd, 65536)
            if not data:
                raise AssertionError("capture.py ended without asking; shown: %s" % self.shown[start:])
            self.shown += data.decode()
        return self.shown[start:]

    def answer(self, text):
        self.proc.stdin.write((text + "\n").encode())
        self.proc.stdin.flush()

    def end(self, *answers):
        """Types the remaining answers, closes the input, and returns the exit code, the
        JSON printed and everything shown."""
        typed = "".join(a + "\n" for a in answers).encode() if self.proc.stdin else None
        out, err = self.proc.communicate(typed, timeout=WAIT * 2)
        if self.screen is self.proc.stdout:
            self.shown += out.decode()
            return self.proc.returncode, err.decode(), self.shown
        self.shown += err.decode()
        return self.proc.returncode, (json.loads(out) if out.strip() else None), self.shown


    def kill_at(self, path):
        """Kills the client once its server made this file, which is where it is to be cut off.
        The client is this process's own child, so its id cannot be another's."""
        deadline = time.monotonic() + WAIT
        while not os.path.exists(path):
            if self.proc.poll() is not None or time.monotonic() > deadline:
                raise AssertionError("capture.py was not cut off; exit code %s, shown: %s" % (self.proc.poll(), self.end()[2]))
            time.sleep(0.02)
        self.proc.kill()


def capture(root, args, answers=("yes",), **how):
    return Run(root, args, **how).end(*answers)


class Case(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="exograph-capture-")
        self.root = os.path.join(self.tmp, "a root")       # a space: nothing goes through a shell
        shutil.copytree(os.path.join(HERE, "fixture"), self.root)
        # A state folder of the test's own: nothing is kept in, or read from, the person's.
        self.state = tempfile.mkdtemp(prefix="exograph-capture-state-")
        kept = mock.patch.dict(os.environ, XDG_STATE_HOME=self.state)
        kept.start()
        self.addCleanup(kept.stop)

    def tearDown(self):
        shutil.rmtree(self.tmp)
        shutil.rmtree(self.state)

    def pending(self):
        """What the client keeps of writes that are not settled, by file name."""
        folder = os.path.join(self.state, "exograph-capture")
        out = {}
        for name in os.listdir(folder) if os.path.isdir(folder) else []:
            with open(os.path.join(folder, name), "rb") as f:
                out[name] = f.read()
        return out

    def file(self, vault, note):
        with open(os.path.join(self.root, "vaults", vault, note), encoding="utf-8") as f:
            return f.read()

    def seed(self, who, vault, note, text, title=None):
        """One line by another client, the way an assistant would write it."""
        with Reader(self.root, who) as c:
            args = {"vault": vault, "note": note,
                    "observations": [{"category": "decision", "text": text, "provenance": "stated",
                                      "unsourced": "standup"}]}
            ok, body = c.call("read", vault=vault, note=note)
            if ok:
                args["expected_checksum"] = body["loc"]["checksum"]
            else:
                args["title"] = title or "Juniper launch"
            ok, body = c.call("note_append", **args)
            self.assertTrue(ok, body)
            return body

    def written(self, code, receipt, shown):
        self.assertEqual((code, receipt and receipt["outcome"]), (0, "written"), shown)
        self.assertEqual(self.pending(), {})        # settled, so nothing is kept of it
        return receipt

    def unproven(self, code, receipt, shown):
        """The write got no answer and one new line reads like it: shown, and not called written."""
        self.assertEqual((code, receipt["outcome"], receipt["answer"]), (3, "unknown", None), shown)
        self.assertEqual((receipt["recovery"]["outcome"], len(receipt["recovery"]["matches"])), ("ambiguous", 1), shown)
        self.assertIn("no proof that this write made it", shown)
        after = shown[shown.rindex("Looking at the note with a second client."):]
        self.assertNotIn("Nothing was written", after)
        self.assertNotIn("Written", after)
        self.assertEqual(list(self.pending()), [receipt["recovery"]["attempt"] + ".json"])
        match = receipt["recovery"]["matches"][0]
        self.assertIn(match["text"], shown)
        self.assertIn("%s in %s, line %d, line id %s, write id %s," % (
            match["note"], match["vault"], match["line"], match["line_id"], match["write_id"]), shown)
        return match


class Preview(Case):
    def test_shows_who_where_what_and_the_line_before_asking(self):
        run = Run(self.root, MINE)
        shown = run.until_asked()
        self.assertFalse(os.path.exists(os.path.join(self.root, "vaults", "person", "alice", "decisions")))
        code, receipt, _ = run.end("yes")
        receipt = self.written(code, receipt, shown)
        author = receipt["author"]["id"]
        self.assertIn("(by:alice@%s " % author, self.file("person/alice", "decisions/launch.md"))
        for part in ("Acting as    person:alice (human), author id %s\n" % author, "identity local, no login",
                     "Destination  person/alice, your private vault\n",
                     'Note         decisions/launch.md, a new note titled "Juniper launch"\n',
                     "Category     decision\n",
                     "Source       none: your own decision, on your word. Said at: %s\n" % CALL,
                     "Line         %s\n" % own_line(author)):
            self.assertIn(part, shown)
        self.assertNotIn("SHARED", shown)

    def test_without_json_everything_is_on_standard_output(self):
        run = Run(self.root, MINE, json=False)
        shown = run.until_asked()
        self.assertIn("Line         - [decision] %s #stated (by:alice@" % FRIDAY, shown)
        code, errors, shown = run.end("yes")
        self.assertEqual((code, errors), (0, ""), shown)
        text = self.file("person/alice", "decisions/launch.md").splitlines()
        self.assertIn("Written, and read back by a second client.", shown)
        self.assertIn("  Note         decisions/launch.md, line %d\n" % len(text), shown)
        self.assertIn("  Line         %s\n" % text[-1], shown)
        code, errors, shown = Run(self.root, MINE, json=False).end("no")
        self.assertEqual((code, errors), (1, ""), shown)
        self.assertIn("Cancelled. Nothing was written.", shown)
        self.assertEqual(self.file("person/alice", "decisions/launch.md").splitlines(), text)

    def test_a_terminal_without_the_character_shows_its_number_and_the_line_is_whole(self):
        text = "The launch moves \u2014 to Friday"
        run = Run(self.root, MINE[:-1] + [text], json=False, env=dict(os.environ, PYTHONIOENCODING="ascii"))
        shown = run.until_asked()
        self.assertIn("Line         - [decision] The launch moves \\u2014 to Friday #stated", shown)
        code, errors, shown = run.end("yes")
        self.assertEqual((code, errors), (0, ""), shown)
        self.assertIn("Written, and read back by a second client.", shown)
        self.assertIn("- [decision] %s #stated" % text, self.file("person/alice", "decisions/launch.md"))

    def test_a_source_cited_whole_is_shown_by_how_it_starts(self):
        run = Run(self.root, ["--note", "a.md", "--title", "A", "--category", "fact",
                              "--source", "sources/notebook.md", "Thursday was still open on the 20th"])
        shown = run.until_asked()
        self.assertIn("sources/notebook.md in person/alice, all 3 lines of it: no message cited. It starts:\n"
                      "               # Notebook 2026-12-20\n", shown)
        receipt = self.written(*run.end("yes"))
        self.assertTrue(receipt["text"].endswith(" src:[[sources/notebook.md]] (%s)" % today()), receipt["text"])
        with Reader(self.root, "person:alice") as c:
            line = c.line("person/alice", "a.md", receipt["line"])
        self.assertEqual(line["sources"], [{"target": "sources/notebook.md", "resolved": True}])

    def test_a_day_other_than_today(self):
        run = Run(self.root, MINE[:4] + ["--date", "2026-12-21"] + MINE[4:])
        shown = run.until_asked()
        receipt = self.written(*run.end("yes"))
        self.assertTrue(receipt["text"].endswith("(unsourced - owner fiat, %s) (2026-12-21)" % CALL), receipt["text"])
        self.assertIn("Line         %s\n" % receipt["text"], shown)

    def test_shows_the_message_a_source_is_cited_for(self):
        run = Run(self.root, ["--vault", "team/juniper", "--note", "launch.md", "--title", "Juniper launch",
                              "--source", "Launch call 2026-12-21", "--at", "m2", FRIDAY])
        shown = run.until_asked()
        code, receipt, _ = run.end("yes")
        receipt = self.written(code, receipt, shown)
        for part in ("team/juniper", "SHARED", "sources/launch-call.md",
                     "m2 Alice: then the Juniper launch moves to Friday.", receipt["text"]):
            self.assertIn(part, shown)
        self.assertNotIn("m1 Bob", shown)
        self.assertEqual(receipt["text"],
                         "- [decision] %s #stated (by:alice@%s %s) src:[[Launch call 2026-12-21]] @m2 (%s)"
                         % (FRIDAY, receipt["author"]["id"], today(), today()))


class Written(Case):
    def test_a_new_note_in_the_private_vault_by_default(self):
        team = record(os.path.join(self.root, "vaults", "team"))
        receipt = self.written(*capture(self.root, MINE))
        author = receipt["author"]
        self.assertEqual((receipt["vault"], receipt["note"]), ("person/alice", "decisions/launch.md"))
        self.assertEqual((author["chain"], author["kind"], author["identity_trust"]),
                         (["person:alice"], "human", "local"))
        self.assertEqual(receipt["text"], own_line(author["id"]))
        text = self.file("person/alice", "decisions/launch.md")
        self.assertEqual(text.splitlines()[receipt["line"] - 1], receipt["text"])
        self.assertIn("title: Juniper launch\n", text)
        self.assertEqual(record(os.path.join(self.root, "vaults", "team")), team)
        self.assertFalse(os.path.exists(os.path.join(self.root, "vaults", "org")))

    def test_another_client_finds_the_same_author_vault_and_line_id(self):
        receipt = self.written(*capture(self.root, MINE))
        self.assertEqual(receipt["read_back"]["as"], "person:alice")
        with Reader(self.root, "person:alice") as c:
            line = c.line("person/alice", "decisions/launch.md", receipt["line"])
            self.assertEqual(line["loc"]["line_id"], receipt["line_id"])
            self.assertEqual(line["loc"]["vault"], receipt["vault"])
            self.assertEqual(line["author"], receipt["author"])
            self.assertEqual(line["text"], receipt["text"])
            self.assertEqual(line["write_id"], receipt["write_id"])
            self.assertEqual((line["provenance"], line["unsourced"]), ("stated", CALL))
            ok, hits = c.call("search", query="Juniper launch Friday", scope=["notes"], verbosity="detailed")
            self.assertIn(receipt["line_id"], [h["loc"].get("line_id") for h in hits["hits"]], hits)
        with Reader(self.root, "person:bob") as c:      # a private vault stays private
            ok, body = c.call("read", vault="person/alice", note="decisions/launch.md")
            self.assertEqual((ok, body["error"]["code"]), (False, "not_found"))

    def test_a_teammate_reads_a_shared_line_with_its_source(self):
        receipt = self.written(*capture(self.root, [
            "--vault", "team/juniper", "--note", "launch.md", "--title", "Juniper launch",
            "--source", "Launch call 2026-12-21", "--at", "m2", FRIDAY]))
        with Reader(self.root, "person:bob") as c:
            line = c.line("team/juniper", "launch.md", receipt["line"])
        self.assertEqual(line["loc"]["line_id"], receipt["line_id"])
        self.assertEqual(line["author"]["chain"], ["person:alice"])
        self.assertEqual(line["author"]["id"], receipt["author"]["id"])
        self.assertEqual(line["sources"], [{"target": "Launch call 2026-12-21", "at": "m2", "resolved": True}])
        with Reader(self.root, "person:carol") as c:    # not in the team
            self.assertIsNone(c.line("team/juniper", "launch.md", receipt["line"]))
        # The write's log names the source the person was shown as what the session was served.
        log = [json.loads(l) for p, data in record(self.root).items() if "/.exograph/writes/" in p and data
               for l in data.decode().splitlines()]
        self.assertEqual([(e["id"], e["lines"]) for e in log], [(receipt["write_id"], [receipt["text"]])])
        self.assertEqual([n["path"] for n in log[0]["served"]["notes"]], ["sources/launch-call.md"])

    def test_a_line_another_open_server_has_yet_to_index_is_waited_for(self):
        self.seed("person:alice", "person/alice", "decisions/launch.md", "The launch is on Thursday")
        with Reader(self.root, "person:alice") as c:        # it holds the index, and looks every few seconds
            self.assertTrue(c.call("status")[0])
            receipt = self.written(*capture(self.root, MINE[:2] + MINE[4:]))
        self.assertTrue(receipt["write_id"])

    def test_an_append_changes_no_existing_byte(self):
        self.seed("person:alice", "person/alice", "decisions/launch.md", "The launch is on Thursday")
        before = self.file("person/alice", "decisions/launch.md")
        run = Run(self.root, ["--note", "decisions/launch.md", "--i-decided", CALL, FRIDAY])
        shown = run.until_asked()
        self.assertIn("existing note", shown)
        self.assertNotIn("new note", shown)
        receipt = self.written(*run.end("yes"))
        after = self.file("person/alice", "decisions/launch.md")
        self.assertEqual(after, before + receipt["text"] + "\n")
        self.assertEqual(receipt["line"], len(after.splitlines()))

    def long_note(self, lines=1200):
        """A note of more lines than one `read` returns, written by hand."""
        text = "---\ntitle: Log\ntype: note\n---\n# Log\n\n## Observations\n\n" + "".join(
            "- [fact] Entry %d of the log, with a form feed \x0c and a line separator \u2028 in it #stated "
            "(by:alice 2026-12-01) (unsourced - owner fiat, desk) (2026-12-01)\n" % n for n in range(lines))
        path = os.path.join(self.root, "vaults", "person", "alice", "log.md")
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        return text

    def test_a_note_longer_than_one_read(self):
        before = self.long_note()
        run = Run(self.root, ["--note", "log.md", "--i-decided", CALL, FRIDAY])
        self.assertIn("existing note of 1208 lines", run.until_asked())
        receipt = self.written(*run.end("yes"))
        self.assertEqual(receipt["line"], 1209)
        self.assertEqual(self.file("person/alice", "log.md"), before + receipt["text"] + "\n")

    def test_a_note_with_more_text_than_one_answer_holds(self):
        # Six lines of 60,000 characters: over the 256 KiB of an answer, in fewer lines than a page.
        before = "# Wide\n\n## Observations\n\n" + "".join("- [fact] %d %s\n" % (n, "wide " * 12000) for n in range(6))
        with open(os.path.join(self.root, "vaults", "person", "alice", "wide.md"), "w", encoding="utf-8") as f:
            f.write(before)
        run = Run(self.root, ["--note", "wide.md", "--i-decided", CALL, FRIDAY])
        self.assertIn("existing note of 10 lines", run.until_asked())
        receipt = self.written(*run.end("yes"))
        self.assertEqual(receipt["line"], 11)
        self.assertEqual(self.file("person/alice", "wide.md"), before + receipt["text"] + "\n")

    def test_the_words_arrive_as_typed_through_no_shell(self):
        text = "Don't run `rm -rf $HOME`; \"quotes\" && $(date) stay | as typed > here"
        where = "Alice's desk; 5 o'clock & after"
        receipt = self.written(*capture(self.root, ["--note", "odd name's $(x).md", "--title", "Odd; `title`",
                                                    "--category", "rule", "--i-decided", where, text]))
        self.assertEqual(receipt["text"], own_line(receipt["author"]["id"], text, where, "rule"))
        self.assertIn("\ntitle: Odd; `title`\n", self.file("person/alice", "odd name's $(x).md"))
        self.assertEqual(sorted(os.listdir(self.tmp)), ["a root"])       # nothing ran `$(x)` or `rm`

    def test_the_root_that_init_makes(self):
        root = os.path.join(self.tmp, "fresh")
        subprocess.run([BINARY, "init", "--root", root, "--name", "alice", "--no-clients"],
                       check=True, capture_output=True)
        receipt = self.written(*capture(root, MINE))
        self.assertEqual((receipt["vault"], receipt["author"]["chain"]), ("person/alice", ["person:alice"]))
        with open(os.path.join(root, "vaults", "person", "alice", "decisions", "launch.md"), encoding="utf-8") as f:
            self.assertEqual(f.read().splitlines()[receipt["line"] - 1], receipt["text"])
        shutil.rmtree(root)

    def test_several_words_need_no_quotes(self):
        receipt = self.written(*capture(self.root, MINE[:-1] + FRIDAY.split()))
        self.assertEqual(receipt["text"], own_line(receipt["author"]["id"]))

    def test_nothing_is_claimed_beyond_the_one_line(self):
        code, receipt, shown = capture(self.root, MINE)
        receipt = self.written(code, receipt, shown)
        text = self.file("person/alice", "decisions/launch.md")
        self.assertEqual([l for l in text.splitlines() if l.startswith("- ")], [receipt["text"]])
        logs = [p for p in record(self.root) if "/.exograph/writes/" in p and p.endswith(".jsonl")]
        self.assertEqual(len(logs), 1, logs)
        entries = [json.loads(l) for l in record(self.root)[logs[0]].decode().splitlines()]
        self.assertEqual([e["lines"] for e in entries], [[receipt["text"]]])
        for word in ("approv", "endors", "confirmed by", "agreed"):
            self.assertNotIn(word, (shown + json.dumps(receipt)).lower())


class Cancelled(Case):
    def cancelled(self, args, answers, **how):
        before = record(self.root)
        code, receipt, shown = capture(self.root, args, answers, **how)
        self.assertEqual((code, receipt["outcome"]), (1, "cancelled"), shown)
        self.assertIn("Nothing was written", shown)
        self.assertEqual(record(self.root), before)

    def test_no_leaves_no_record(self):
        self.cancelled(MINE, ["no"])

    def test_the_words_of_a_cancelled_line_are_in_no_file_of_the_root(self):
        # The index is left out of `record`: the Rust implementation keeps there, for a day,
        # which tools were called and for which note (contract 7.8, row 100). The words of
        # the line, its title and where it was said are sent only after yes.
        words = ["Quince", "Rowan", "Sorrel"]
        self.cancelled(["--note", "decisions/launch.md", "--title", words[0], "--i-decided", words[1], words[2]], ["no"])
        self.seed("person:bob", "team/juniper", "launch.md", "The launch is on Thursday")
        self.cancelled(["--vault", "team/juniper", "--note", "launch.md", "--source", "Launch call 2026-12-21",
                        "--at", "m2", words[2]], ["no"])
        found, indexed = files_with(self.root, words)
        self.assertEqual(found, [])
        self.assertGreater(indexed, 0)      # the server's index is there, and was looked through
        # The same search after a yes finds the words where a write puts them.
        self.written(*capture(self.root, ["--note", "decisions/launch.md", "--title", words[0], "--i-decided", words[1], words[2]]))
        found = {os.path.relpath(p, self.root) for p in files_with(self.root, words)[0]}
        self.assertIn(os.path.join("vaults", "person", "alice", "decisions", "launch.md"), found)
        self.assertTrue(any("/.exograph/writes/" in p for p in found), found)

    def test_closing_the_input_leaves_no_record(self):
        self.cancelled(MINE, [])

    def test_only_the_whole_word_yes_writes(self):
        for answer in ("y", "Yes please", "", "yes yes", "ok"):
            self.cancelled(MINE, [answer])

    def test_cancelling_an_append_or_a_shared_line_leaves_no_record(self):
        self.seed("person:alice", "person/alice", "decisions/launch.md", "The launch is on Thursday")
        self.cancelled(["--note", "decisions/launch.md", "--i-decided", CALL, FRIDAY], ["no"])
        self.cancelled(["--vault", "team/juniper", "--note", "launch.md", "--title", "Juniper launch",
                        "--source", "Launch call 2026-12-21", "--at", "m2", FRIDAY], ["no"])

    def test_a_closed_input_leaves_no_record(self):
        before = record(self.root)
        argv = [sys.executable, "-B", CAPTURE, "--binary", BINARY, "--root", self.root, "--as", "person:alice",
                "--json", "--wait", str(WAIT)] + MINE
        proc = subprocess.run(argv, capture_output=True, timeout=WAIT, preexec_fn=lambda: os.close(0))     # `<&-`
        self.assertEqual((proc.returncode, json.loads(proc.stdout)), (1, {"outcome": "cancelled"}), proc.stderr)
        self.assertEqual(record(self.root), before)

    def test_an_interrupt_at_the_question_leaves_no_record(self):
        before = record(self.root)
        run = Run(self.root, MINE)
        run.until_asked()
        run.proc.send_signal(2)
        code, receipt, shown = run.end()
        self.assertEqual((code, receipt["outcome"]), (1, "cancelled"), shown)
        self.assertEqual(record(self.root), before)


class Stale(Case):
    SHARED = ["--vault", "team/juniper", "--note", "launch.md", "--source", "Launch call 2026-12-21",
              "--at", "m2", FRIDAY]

    def start(self):
        """Alice is asked about an append to the team's note; then Bob writes to it."""
        self.seed("person:bob", "team/juniper", "launch.md", "The launch is on Thursday")
        run = Run(self.root, self.SHARED)
        first = run.until_asked()
        self.seed("person:bob", "team/juniper", "launch.md", "Marketing needs two days of notice")
        self.between = self.file("team/juniper", "launch.md")
        self.record = record(self.root)
        return run, first

    def nothing_of_alice(self):
        """After a write the server refused as stale: no file changed, the logs and author
        records included, and the words of the line that was sent are in no file."""
        self.assertEqual(record(self.root), self.record)
        found, indexed = files_with(self.root, [FRIDAY])
        self.assertEqual(found, [])
        self.assertGreater(indexed, 0)

    def test_a_changed_note_is_read_again_and_asked_about_again(self):
        run, first = self.start()
        run.answer("yes")
        second = run.until_asked()
        self.assertEqual(self.file("team/juniper", "launch.md"), self.between)     # nothing yet
        self.assertIn("Nothing was written", second)
        self.assertIn("Marketing needs two days of notice", second)
        self.assertNotIn("Marketing", first)
        self.assertIn("existing note", second)
        self.assertNotEqual(first.split("sha256:")[1][:12], second.split("sha256:")[1][:12])
        receipt = self.written(*run.end("yes"))
        self.assertEqual(self.file("team/juniper", "launch.md"), self.between + receipt["text"] + "\n")

    def test_what_others_wrote_reaches_the_terminal_without_control_characters(self):
        self.seed("person:bob", "team/juniper", "launch.md", "The launch is on Thursday")
        run = Run(self.root, self.SHARED)
        run.until_asked()
        with open(os.path.join(self.root, "vaults", "team", "juniper", "launch.md"), "a", encoding="utf-8") as f:
            f.write("- [fact] A hand edit \x1b[2Jwith an escape and a \u202e reversal\n")
        run.answer("yes")
        second = run.until_asked()
        self.assertIn("A hand edit \\x1b[2Jwith an escape and a \\u202e reversal", second)
        self.assertNotIn("\x1b", second)
        self.assertNotIn("\u202e", second)
        run.end("no")

    def test_a_yes_typed_ahead_at_a_terminal_does_not_answer_the_second_question(self):
        self.seed("person:bob", "team/juniper", "launch.md", "The launch is on Thursday")
        keys, terminal = pty.openpty()
        try:
            run = Run(self.root, self.SHARED, stdin=terminal)
            run.until_asked()
            self.seed("person:bob", "team/juniper", "launch.md", "Marketing needs two days of notice")
            between = self.file("team/juniper", "launch.md")
            os.write(keys, b"yes\nyes\n")          # the second one before the second question is there
            run.until_asked()
            os.write(keys, b"no\n")                # had the second yes been taken, this would come too late
            code, receipt, shown = run.end()
            self.assertEqual((code, receipt["outcome"]), (1, "cancelled"), shown)
            self.assertEqual(self.file("team/juniper", "launch.md"), between)
        finally:
            os.close(keys)
            os.close(terminal)

    def test_no_answer_to_a_write_the_server_refused_as_stale_is_not_called_unwritten(self):
        # The note changed, the write was refused for it, and that answer never came. The
        # client cannot know the write was refused: the note is not as it was shown.
        self.seed("person:bob", "team/juniper", "launch.md", "The launch is on Thursday")
        env = dict(os.environ, CAPTURE_REAL_BINARY=BINARY, CAPTURE_DROP="after", CAPTURE_MARK="")
        run = Run(self.root, self.SHARED, binary=FLAKY, env=env)
        run.until_asked()
        self.seed("person:bob", "team/juniper", "launch.md", "Marketing needs two days of notice")
        between = self.file("team/juniper", "launch.md")
        code, receipt, shown = run.end("yes")
        self.assertEqual((code, receipt["outcome"]), (3, "unknown"), shown)
        self.assertIn("not as you were shown it", shown)
        self.assertNotIn("Nothing was written", shown)
        self.assertEqual(self.file("team/juniper", "launch.md"), between)

    def test_no_answer_to_the_write_after_the_second_yes_is_settled_against_the_changed_note(self):
        self.seed("person:bob", "team/juniper", "launch.md", "The launch is on Thursday")
        env = dict(os.environ, CAPTURE_REAL_BINARY=BINARY, CAPTURE_DROP="after-second", CAPTURE_MARK="")
        run = Run(self.root, self.SHARED, binary=FLAKY, env=env)
        run.until_asked()
        self.seed("person:bob", "team/juniper", "launch.md", "Marketing needs two days of notice")
        between = self.file("team/juniper", "launch.md")
        run.answer("yes")
        run.until_asked()
        match = self.unproven(*run.end("yes"))
        self.assertEqual(self.file("team/juniper", "launch.md"), between + match["text"] + "\n")

    def test_a_change_that_looks_like_a_header_of_the_comparison_is_shown(self):
        self.seed("person:alice", "person/alice", "decisions/launch.md", "The launch is on Thursday")
        path = os.path.join(self.root, "vaults", "person", "alice", "decisions", "launch.md")
        with open(path, "a", encoding="utf-8") as f:
            f.write("-- a rule\n")
        run = Run(self.root, ["--note", "decisions/launch.md", "--i-decided", CALL, FRIDAY])
        run.until_asked()
        with open(path, encoding="utf-8") as f:
            text = f.read()
        with open(path, "w", encoding="utf-8") as f:
            f.write(text.replace("-- a rule\n", "++ another\n"))
        run.answer("yes")
        second = run.until_asked()
        self.assertIn("  - -- a rule\n", second)
        self.assertIn("  + ++ another\n", second)
        run.end("no")

    def test_every_changed_line_is_shown_before_the_second_question(self):
        self.seed("person:bob", "team/juniper", "launch.md", "The launch is on Thursday")
        run = Run(self.root, self.SHARED)
        run.until_asked()
        with open(os.path.join(self.root, "vaults", "team", "juniper", "launch.md"), "a", encoding="utf-8") as f:
            f.write("".join("- [fact] Hand-written line %d\n" % n for n in range(60)))
        run.answer("yes")
        second = run.until_asked()
        for n in range(60):
            self.assertIn("  + - [fact] Hand-written line %d\n" % n, second)
        run.end("no")

    def test_one_yes_does_not_cover_the_changed_note(self):
        run, _ = self.start()
        code, receipt, shown = run.end("yes")       # and then the input ends
        self.assertEqual((code, receipt["outcome"]), (1, "cancelled"), shown)
        self.assertEqual(self.file("team/juniper", "launch.md"), self.between)
        self.nothing_of_alice()

    def test_no_to_the_changed_note_writes_nothing(self):
        run, _ = self.start()
        code, receipt, shown = run.end("yes", "no")
        self.assertEqual((code, receipt["outcome"]), (1, "cancelled"), shown)
        self.assertEqual(self.file("team/juniper", "launch.md"), self.between)
        self.nothing_of_alice()

    def test_a_note_someone_made_meanwhile_is_shown_before_it_is_added_to(self):
        run = Run(self.root, ["--vault", "team/juniper", "--note", "launch.md", "--title", "Juniper launch",
                              "--i-decided", CALL, FRIDAY])
        self.assertIn("new note", run.until_asked())
        self.seed("person:bob", "team/juniper", "launch.md", "The launch is on Thursday", title="Launch plan")
        between = self.file("team/juniper", "launch.md")
        run.answer("yes")
        second = run.until_asked()
        self.assertEqual(self.file("team/juniper", "launch.md"), between)
        self.assertIn("The launch is on Thursday", second)
        self.assertIn("existing note", second)
        receipt = self.written(*run.end("yes"))
        self.assertEqual(self.file("team/juniper", "launch.md"), between + receipt["text"] + "\n")
        self.assertIn("title: Launch plan\n", between)

    def test_a_note_that_went_away_is_not_made_again_without_a_title(self):
        self.seed("person:alice", "person/alice", "decisions/launch.md", "The launch is on Thursday")
        run = Run(self.root, ["--note", "decisions/launch.md", "--i-decided", CALL, FRIDAY])
        run.until_asked()
        os.remove(os.path.join(self.root, "vaults", "person", "alice", "decisions", "launch.md"))
        code, receipt, shown = run.end("yes", "yes")
        self.assertEqual((code, receipt["outcome"]), (1, "not_written"), shown)
        self.assertIn("--title", shown)
        self.assertFalse(os.path.exists(os.path.join(self.root, "vaults", "person", "alice", "decisions", "launch.md")))


class Refused(Case):
    def refused(self, args, expect, who="person:alice", code=1, answers=("yes",)):
        before = record(self.root)
        got, receipt, shown = capture(self.root, args, answers, who=who)
        self.assertEqual(got, code, shown)
        if code == 1:
            self.assertEqual(receipt["outcome"], "not_written", shown)
        self.assertIn(expect, shown)
        self.assertNotIn(PROMPT if "asked" not in expect else "\0", shown)
        self.assertEqual(record(self.root), before)
        return shown

    def test_no_evidence_and_no_decision_of_ones_own(self):
        self.refused(["--note", "decisions/launch.md", "--title", "Juniper launch", FRIDAY],
                     "--source or --i-decided", code=2)

    def test_not_both_kinds_of_evidence(self):
        self.refused(["--note", "a.md", "--title", "A", "--source", "Notebook 2026-12-20", "--i-decided", CALL, FRIDAY],
                     "not allowed with", code=2)

    def test_a_source_that_does_not_exist(self):
        self.refused(["--wait", "10", "--note", "a.md", "--title", "A", "--source", "Board minutes", FRIDAY],
                     "no source 'Board minutes' in person/alice")
        self.refused(["--note", "a.md", "--title", "A", "--source", "sources/minutes.md", FRIDAY], "sources/minutes.md")

    def test_a_source_of_another_vault(self):
        # The call's notes are the team's; the private vault has no such source.
        self.refused(["--wait", "10", "--note", "a.md", "--title", "A", "--source", "Launch call 2026-12-21", FRIDAY],
                     "no source 'Launch call 2026-12-21' in person/alice")

    def test_a_note_is_not_a_source(self):
        self.seed("person:alice", "person/alice", "decisions/launch.md", "The launch is on Thursday")
        self.refused(["--note", "a.md", "--title", "A", "--source", "decisions/launch.md", FRIDAY],
                     "is a note, not a source")
        self.refused(["--note", "a.md", "--title", "A", "--source", "Juniper launch", FRIDAY],
                     "is a note, not a source")

    def test_a_message_the_source_does_not_have(self):
        self.refused(["--vault", "team/juniper", "--note", "a.md", "--title", "A",
                      "--source", "Launch call 2026-12-21", "--at", "m9", FRIDAY], "m9")

    def test_a_fact_is_not_decided_by_saying_so(self):
        self.refused(["--note", "a.md", "--title", "A", "--category", "fact", "--i-decided", CALL, FRIDAY],
                     "decision or rule", code=2)

    def test_a_review_of_someone_elses_line_is_not_written_here(self):
        for category in ("endorsed", "supersedes", "superseded", "contradiction"):
            self.refused(["--note", "a.md", "--title", "A", "--category", category, "--i-decided", CALL, FRIDAY],
                         "--category %s reviews a line someone wrote" % category, code=2)
            self.refused(["--note", "a.md", "--title", "A", "--category", category, "--source", "sources/notebook.md",
                          FRIDAY], "--category %s reviews a line someone wrote" % category, code=2)

    def test_an_assistant_is_not_a_person_at_the_terminal(self):
        self.refused(MINE, "not for an agent", who="agent:alice-assistant", code=2)

    def test_a_name_with_a_capital_is_refused_with_the_reason(self):
        self.refused(MINE, "a name with a capital has a vault no tool call can name", who="person:mcKay", code=2)

    def test_a_person_the_root_does_not_know(self):
        self.refused(MINE, "person:mallory", who="person:mallory")

    def test_a_vault_out_of_reach(self):
        self.refused(["--vault", "person/bob"] + MINE, "person/bob")
        self.refused(["--vault", "team/juniper"] + MINE, "team/juniper", who="person:carol")
        self.refused(["--vault", "agent/alice-assistant"] + MINE, "agent/alice-assistant")

    def test_a_new_note_needs_a_title(self):
        self.refused(["--note", "decisions/launch.md", "--i-decided", CALL, FRIDAY], "--title")

    def test_a_path_the_server_would_read_another_way(self):
        for path in ("./a.md", "/a.md", "a/../b.md", "a//b.md", "a.txt", "sources/a.md"):
            self.refused(["--note", path, "--title", "A", "--i-decided", CALL, FRIDAY],
                         "--note takes a path inside the vault", code=2)

    def test_a_day_the_calendar_does_not_have(self):
        for day in ("2026-13-01", "2026-02-30", "26-12-21", "tomorrow"):
            self.refused(["--date", day] + MINE, "--date takes a real", code=2)

    def test_a_refusal_after_yes_makes_no_vault(self):
        self.assertFalse(os.path.exists(os.path.join(self.root, "vaults", "org")))
        self.refused(["--vault", "org", "--note", "a.md", "--title", "A", "--i-decided", CALL, "Friday #hunch"],
                     "asked, and the server refused", answers=("yes",))
        self.assertFalse(os.path.exists(os.path.join(self.root, "vaults", "org")))

    def test_what_the_server_refuses_after_yes_is_not_written(self):
        shown = self.refused(["--note", "a.md", "--title", "A", "--i-decided", CALL, "Friday #hunch"],
                             "asked, and the server refused", answers=("yes",))
        self.assertIn("provenance", shown)
        self.assertIn("Nothing was written", shown)


class NoAnswer(Case):
    """The server stops answering at the write. flaky_server.py stands in for the binary."""

    def flaky(self, drop, args=MINE, timeout="20"):
        env = dict(os.environ, CAPTURE_REAL_BINARY=BINARY, CAPTURE_DROP=drop,
                   CAPTURE_MARK=os.path.join(self.tmp, "mark") if drop.endswith("blind") else "")
        return capture(self.root, ["--timeout", timeout] + list(args), binary=FLAKY, env=env)

    def test_written_without_an_answer_is_found_by_the_second_client(self):
        code, receipt, shown = self.flaky("after")
        match = self.unproven(code, receipt, shown)
        self.assertIn("no answer", shown.lower())
        self.assertEqual(match["text"], own_line(match["author"]["id"]))
        with Reader(self.root, "person:alice") as c:
            line = c.line("person/alice", "decisions/launch.md", match["line"])
        self.assertEqual((line["loc"]["line_id"], line["write_id"]), (match["line_id"], match["write_id"]))

    def test_not_written_without_an_answer_is_said_to_be_not_written(self):
        self.seed("person:alice", "person/alice", "decisions/launch.md", "The launch is on Thursday")
        before = record(self.root)
        code, receipt, shown = self.flaky("before", MINE[:2] + MINE[4:])
        self.assertEqual((code, receipt["outcome"]), (1, "not_written"), shown)
        self.assertIn("No answer to the write", shown)
        self.assertEqual(record(self.root), before)
        self.assertEqual(self.pending(), {})        # that server was stopped: it cannot land any more

    def test_a_new_note_that_is_not_there_settles_nothing(self):
        # The same, but no note was there and none is: a file the server cannot read looks the same.
        before = record(self.root)
        code, receipt, shown = self.flaky("before")
        self.assertEqual((code, receipt["outcome"], receipt["answer"]), (3, "unknown", None), shown)
        found = receipt["recovery"]
        self.assertEqual((found["outcome"], found["looked"], found["unchanged"]), ("unobserved", True, False), shown)
        self.assertIn("finds no note decisions/launch.md, as before the write", shown)
        self.assertNotIn("Nothing was written", shown)
        self.assertEqual((record(self.root), list(self.pending())), (before, [found["attempt"] + ".json"]))
        # Giving the command again makes the note, which only a free path allows: that settles both.
        self.written(*capture(self.root, MINE))

    def test_an_earlier_line_with_the_same_words_is_not_taken_for_the_new_one(self):
        self.written(*capture(self.root, MINE))
        before = record(self.root)
        code, receipt, shown = self.flaky("before", MINE[:2] + MINE[4:])
        self.assertEqual((code, receipt["outcome"]), (1, "not_written"), shown)
        self.assertIn("No answer to the write", shown)
        self.assertIn("with no line added", shown)          # it holds these words already
        self.assertNotIn("without the line", shown + receipt["reason"])
        self.assertEqual(record(self.root), before)
        match = self.unproven(*self.flaky("after", MINE[:2] + MINE[4:]))
        self.assertEqual(match["line"], len(self.file("person/alice", "decisions/launch.md").splitlines()))

    def test_a_long_note_is_looked_through_to_its_end(self):
        Written.long_note(self)
        match = self.unproven(*self.flaky("after", ["--note", "log.md", "--i-decided", CALL, FRIDAY]))
        self.assertEqual(match["line"], 1209)
        self.assertEqual(self.file("person/alice", "log.md").split("\n")[1208], match["text"])

    def test_a_server_that_hangs_is_stopped_and_the_note_looked_at(self):
        code, receipt, shown = self.flaky("hang", timeout="3")
        self.unproven(code, receipt, shown)
        self.assertIn("no answer to tools/call within 3 seconds, so the server was stopped", shown)

    def test_a_note_that_is_gone_when_looked_for_leaves_it_unknown(self):
        self.seed("person:alice", "person/alice", "decisions/launch.md", "The launch is on Thursday")
        code, receipt, shown = self.flaky("after-then-gone", MINE[:2] + MINE[4:])
        self.assertEqual((code, receipt["outcome"]), (3, "unknown"), shown)
        self.assertIn("not known whether the line was written", shown)
        self.assertNotIn("Nothing was written", shown)
        logs = [p for p in record(self.root) if "/.exograph/writes/" in p and p.endswith(".jsonl")]
        self.assertEqual(len(logs), 2, logs)        # the write happened: the seed's log and this one's

    def test_a_note_made_and_gone_again_is_told_as_seen(self):
        # There was no note, the write made it, and it went away before anyone looked.
        code, receipt, shown = self.flaky("after-then-gone")
        self.assertEqual((code, receipt["outcome"]), (3, "unknown"), shown)
        self.assertIn("finds no note decisions/launch.md, as before the write", receipt["reason"])
        self.assertNotIn("Nothing was written", shown)      # it was, and nobody here can know
        self.assertEqual(len(self.pending()), 1)
        self.assertTrue([p for p in record(self.root) if "/.exograph/writes/" in p and p.endswith(".jsonl")])

    def test_a_server_stopped_for_being_late_writes_nothing_afterwards(self):
        self.seed("person:alice", "person/alice", "decisions/launch.md", "The launch is on Thursday")
        before = record(self.root)
        # A process the stand-in started would pass the write on after six seconds. The
        # client stops the stand-in after three, and that process with it. The same when
        # the stand-in itself has ended by then.
        for drop in ("late", "late-and-gone"):
            code, receipt, shown = self.flaky(drop, MINE[:2] + MINE[4:], timeout="3")
            self.assertEqual((code, receipt["outcome"]), (1, "not_written"), shown)
            self.assertIn("No answer to the write", shown)
            self.assertIn("exactly as you were shown it", shown)
            self.assertNotIn("Nothing was written", shown)      # what was seen, not what was done
            self.assertEqual("stopped" in shown, drop == "late", shown)
            self.assertTrue(receipt["reason"].startswith("no answer to the write"), receipt)
        time.sleep(7)
        self.assertEqual(record(self.root), before)

    def unseen(self, args=(), who="person:alice", **streams):
        """capture.py with a yes waiting on its input and nowhere to show anything."""
        argv = [sys.executable, "-B", CAPTURE, "--binary", BINARY, "--root", self.root, "--as", who,
                "--wait", str(WAIT)] + list(args) + MINE
        return subprocess.run(argv, input=b"yes\n", timeout=WAIT, **streams)

    def test_what_cannot_be_shown_is_not_asked_about(self):
        before = record(self.root)
        # Standard output is a pipe whose reader has gone, as with `| true`.
        gone, kept = os.pipe()
        os.close(gone)
        proc = self.unseen(stdout=kept, stderr=subprocess.PIPE)
        self.assertEqual((proc.returncode, proc.stderr), (1, b""))
        # The same when the client has only an error to print: no traceback.
        proc = self.unseen(who="person:mallory", stdout=kept, stderr=subprocess.PIPE)
        os.close(kept)
        self.assertEqual((proc.returncode, proc.stderr), (1, b""))
        # Standard output is closed, as with `>&-`.
        proc = self.unseen(stderr=subprocess.PIPE, preexec_fn=lambda: os.close(1))
        self.assertEqual((proc.returncode, proc.stderr), (1, b""))
        # With --json what is shown goes to standard error: closed, as with `2>&-`.
        proc = self.unseen(["--json"], stdout=subprocess.PIPE, preexec_fn=lambda: os.close(2))
        self.assertEqual((proc.returncode, json.loads(proc.stdout)["outcome"]), (1, "not_written"), proc.stdout)
        self.assertEqual(record(self.root), before)

    def test_a_reader_that_goes_away_after_yes_does_not_change_the_outcome(self):
        run = Run(self.root, MINE, json=False)
        run.until_asked()
        run.proc.stdout.close()         # the receipt has nowhere to go
        run.answer("yes")
        self.assertEqual(run.proc.wait(timeout=WAIT), 0)
        self.assertEqual(run.proc.stderr.read(), b"")
        run.proc.stderr.close()
        run.proc.stdin.close()
        self.assertIn(FRIDAY, self.file("person/alice", "decisions/launch.md"))
        # Nobody read the receipt, so the write can still be looked for.
        self.assertEqual(len(self.pending()), 1)
        code, out, shown = Run(self.root, ["--recover"]).end()
        self.assertEqual((code, out["writes"][0]["outcome"], self.pending()), (0, "confirmed", {}), shown)

    def test_a_receipt_in_json_that_nobody_reads_settles_nothing(self):
        for args, left in ((MINE, 1), (["--recover"], 1)):
            run = Run(self.root, args)
            if args is MINE:
                run.until_asked()
            run.proc.stdout.close()
            run.proc.stdin.write(b"yes\n")
            run.proc.stdin.close()
            self.assertIn("WRITTEN" if args is MINE else "CONFIRMED", (run.shown + run.proc.stderr.read().decode()).upper())
            run.proc.stderr.close()
            self.assertEqual((run.proc.wait(timeout=WAIT), len(self.pending())), (0, left))
        # Nor does an earlier write that is confirmed on the way to a question answered with no.
        run = Run(self.root, MINE[:2] + MINE[4:])
        self.assertIn("CONFIRMED", run.until_asked())
        run.proc.stdout.close()
        run.proc.stdin.write(b"no\n")
        run.proc.stdin.close()
        self.assertEqual((run.proc.wait(timeout=WAIT), len(self.pending())), (1, 1))
        run.proc.stderr.close()
        self.assertEqual(Run(self.root, ["--recover"]).end()[0], 0)
        self.assertEqual(self.pending(), {})

    def test_a_link_to_the_root_that_moves_does_not_move_the_look(self):
        self.seed("person:alice", "person/alice", "decisions/launch.md", "The launch is on Thursday")
        other, link = os.path.join(self.tmp, "other"), os.path.join(self.tmp, "link")
        shutil.copytree(self.root, other)
        os.symlink(self.root, link)
        env = dict(os.environ, CAPTURE_REAL_BINARY=BINARY, CAPTURE_DROP="hang", CAPTURE_MARK="")
        run = Run(link, ["--timeout", "5"] + MINE[:2] + MINE[4:], binary=FLAKY, env=env)
        run.until_asked()
        run.answer("yes")
        deadline = time.monotonic() + WAIT
        while FRIDAY not in self.file("person/alice", "decisions/launch.md"):
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        os.remove(link)
        os.symlink(other, link)
        self.unproven(*run.end())           # and not "exactly as you were shown it", which the other one is

    def test_an_internal_error_is_settled_by_looking(self):
        self.seed("person:alice", "person/alice", "decisions/launch.md", "The launch is on Thursday")
        append = MINE[:2] + MINE[4:]
        before = record(self.root)
        code, receipt, shown = self.flaky("internal-before", append)
        self.assertEqual((code, receipt["outcome"]), (1, "not_written"), shown)
        self.assertTrue(receipt["reason"].startswith("the server failed during the write"), receipt)
        self.assertIn("The server failed during the write", shown)
        self.assertEqual(record(self.root), before)
        match = self.unproven(*self.flaky("internal-after", append))
        self.assertEqual(self.file("person/alice", "decisions/launch.md").splitlines()[-1], match["text"])

    def test_an_error_that_is_no_known_refusal_is_settled_by_looking(self):
        match = self.unproven(*self.flaky("no-code-after"))
        self.assertEqual(self.file("person/alice", "decisions/launch.md").splitlines()[-1], match["text"])

    def test_a_second_client_that_cannot_read_leaves_it_unknown(self):
        code, receipt, shown = self.flaky("after-then-blind")
        self.assertEqual((code, receipt["outcome"]), (3, "unknown"), shown)
        self.assertIn("not known", shown)
        self.assertNotIn("Nothing was written", shown)


class Disagreement(Case):
    """The server's answer and the second client's reading differ. Neither is believed."""

    def flaky(self, drop, wait=()):
        env = dict(os.environ, CAPTURE_REAL_BINARY=BINARY, CAPTURE_DROP=drop, CAPTURE_MARK="")
        return capture(self.root, list(wait) + MINE, binary=FLAKY, env=env)

    def test_a_line_id_the_second_client_does_not_find(self):
        code, receipt, shown = self.flaky("other-id", ["--wait", "1"])      # it will not be found: a short wait
        self.assertEqual((code, receipt["outcome"]), (3, "unknown"), shown)
        self.assertIn("000000000000", shown)
        self.assertNotIn("Nothing was written", shown)
        self.assertNotIn("Written", shown)
        code, out, shown = Run(self.root, ["--recover"]).end()
        self.assertEqual((code, out["writes"][0]["outcome"]), (3, "confirmed"), shown)
        self.assertIn("its line id is not the one the server answered with, 000000000000", shown)

    def test_a_vault_other_than_the_one_answered(self):
        code, receipt, shown = self.flaky("other-vault")
        self.assertEqual((code, receipt["outcome"]), (3, "written"), shown)
        self.assertEqual(receipt["vault"], "person/alice")      # where the second client read it
        self.assertIn("DIFFERENT", shown)
        self.assertIn("vault", receipt["differs"][0])
        self.still_different(1)

    def test_an_author_other_than_the_one_shown(self):
        code, receipt, shown = self.flaky("other-author")
        self.assertEqual((code, receipt["outcome"]), (3, "written"), shown)
        self.assertIn("author id 00000000\n", shown)           # what the person was shown
        self.assertNotEqual(receipt["author"]["id"], "00000000")
        self.assertEqual(receipt["differs"], ["its author is person:alice (%s), not the one you were shown"
                                              % receipt["author"]["id"]])
        # The write is proven, and what was different is not forgotten for that.
        [found] = self.still_different(2)
        self.assertIn("its author is not the one you were shown, person:alice (00000000)", found["differs"][0])

    def still_different(self, count):
        """What --recover says of a line that was not as shown: its write is proven, and it stays."""
        for _ in range(2):
            code, out, shown = Run(self.root, ["--recover"]).end()
            [found] = out["writes"]
            self.assertEqual((code, found["outcome"], len(found["differs"]), len(self.pending())), (3, "confirmed", count, 1), shown)
            self.assertIn("  DIFFERENT: when it was written, the server's answer was not all as you were shown", shown)
        return out["writes"]


class Recover(Case):
    """A write whose end nobody saw, looked for by a client started later. Looking writes
    nothing, and nothing but the write id of an answer is called proof."""

    APPEND = MINE[:2] + MINE[4:]
    SOURCED = ["--vault", "team/juniper", "--note", "launch.md", "--title", "Juniper launch",
               "--source", "Launch call 2026-12-21", "--at", "m2", FRIDAY]
    SHARED = ["--vault", "team/juniper", "--note", "launch.md", "--i-decided", CALL, FRIDAY]

    def env(self, drop, stop=""):
        return dict(os.environ, CAPTURE_REAL_BINARY=BINARY, CAPTURE_DROP=drop, CAPTURE_STOP=stop,
                    CAPTURE_MARK=os.path.join(self.tmp, "mark") if drop.startswith("answered") else "")

    def cut_off(self, drop, args=MINE):
        """A capture whose client is killed. It leaves one record more."""
        before = set(self.pending())
        stop = os.path.join(self.tmp, "stop %d" % len(before))
        run = Run(self.root, args, binary=FLAKY, env=self.env(drop, stop))
        run.until_asked()
        run.answer("yes")
        run.kill_at(stop)
        code, receipt, shown = run.end()
        self.assertEqual((code, receipt), (-9, None), shown)
        [new] = set(self.pending()) - before
        return new[:-len(".json")]

    def recover(self, *more, who="person:alice", wait="5", **how):
        """--recover with no answer to give, and the root as it was afterwards."""
        before = record(self.root)
        code, out, shown = Run(self.root, ["--wait", wait, *more, "--recover"], who=who, **how).end()
        self.assertEqual(record(self.root), before, "looking wrote something")
        self.assertNotIn(PROMPT, shown)
        self.assertEqual(out["outcome"], "looked", shown)
        return code, out["writes"], shown

    def lines(self, vault="person/alice", note="decisions/launch.md", text=FRIDAY):
        return [l for l in self.file(vault, note).splitlines() if text in l]

    def test_cut_off_before_the_write_was_sent(self):
        before = record(self.root)
        ident = self.cut_off("before-then-kill")
        self.assertEqual(record(self.root), before)
        code, [found], shown = self.recover()
        self.assertEqual((code, found["attempt"], found["outcome"], found["looked"], found["matches"]),
                         (3, ident, "unobserved", True, []), shown)
        self.assertIn("UNOBSERVED: the server finds no note decisions/launch.md, as before the write", shown)
        self.assertEqual(list(self.pending()), [ident + ".json"])      # looking settles nothing by itself

    def test_cut_off_after_the_write_landed_is_cited_and_not_claimed(self):
        ident = self.cut_off("after-then-kill")
        code, [found], shown = self.recover()
        self.assertEqual((code, found["attempt"], found["outcome"]), (3, ident, "ambiguous"), shown)
        [match] = found["matches"]
        with Reader(self.root, "person:alice") as c:
            line = c.line("person/alice", "decisions/launch.md", match["line"])
        self.assertEqual((match["text"], match["line_id"], match["write_id"], match["author"], match["checksum"]),
                         (line["text"], line["loc"]["line_id"], line["write_id"], line["author"], line["loc"]["checksum"]))
        for part in (match["text"], match["write_id"], "decisions/launch.md in person/alice, line %d" % match["line"],
                     "no proof that this write made it"):
            self.assertIn(part, shown)
        self.assertNotIn("CONFIRMED", shown)
        self.assertEqual(self.lines(), [match["text"]])
        self.assertEqual(self.recover()[1], [found])        # and again, the same

    def test_an_answer_that_was_kept_confirms_the_line_after_a_restart(self):
        ident = self.cut_off("answered-then-kill")
        code, [found], shown = self.recover()
        self.assertEqual((code, found["attempt"], found["outcome"]), (0, ident, "confirmed"), shown)
        self.assertEqual([m["text"] for m in found["matches"]], self.lines())
        self.assertIn("CONFIRMED: the line carries the write id the server answered with", shown)
        self.assertEqual(self.pending(), {})
        self.assertEqual(self.recover()[:2], (0, []))

    def test_what_the_answer_said_otherwise_is_known_after_the_client_was_killed(self):
        self.cut_off("answered-otherwise-then-kill")
        code, [found], shown = self.recover()
        self.assertEqual((code, found["outcome"], len(found["differs"]), len(self.pending())), (3, "confirmed", 1, 1), shown)
        self.assertIn("DIFFERENT: when it was written, the server's answer was not all as you were shown", shown)
        # A new write of the same words does not settle it either.
        run = Run(self.root, self.APPEND)
        self.assertIn("DIFFERENT", run.until_asked())
        code, receipt, shown = run.end("yes")
        self.assertEqual((code, receipt["outcome"], len(self.pending())), (0, "written", 1), shown)

    def test_a_confirmed_line_whose_source_is_gone_is_told_as_different(self):
        self.cut_off("answered-then-kill", self.SOURCED)
        code, [found], shown = self.recover("--state", self.copy_of_state())
        self.assertEqual((code, found["outcome"], found["differs"]), (0, "confirmed", []), shown)
        folder = os.path.join(self.root, "vaults/team/juniper/sources")
        for name in os.listdir(folder):
            os.remove(os.path.join(folder, name))
        with Reader(self.root, "person:alice") as c:        # a server knows it once the index does
            deadline = time.monotonic() + WAIT
            while c.line("team/juniper", "launch.md", found["matches"][0]["line"])["sources"][0]["resolved"]:
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.2)
        code, [found], shown = self.recover()
        self.assertEqual((code, found["outcome"], len(self.pending())), (3, "confirmed", 1), shown)
        self.assertEqual(found["differs"], ["its source does not resolve to a note under sources/"])

    def copy_of_state(self):
        return shutil.copytree(os.path.join(self.state, "exograph-capture"), os.path.join(self.tmp, "state copy"))

    def test_an_answer_that_could_not_be_read_back_is_confirmed_later_among_equal_lines(self):
        self.written(*capture(self.root, MINE))
        code, receipt, shown = capture(self.root, ["--wait", "2"] + self.APPEND, binary=FLAKY, env=self.env("answered-then-blind"))
        self.assertEqual((code, receipt["outcome"]), (3, "unknown"), shown)
        by_hand = self.lines()[0]
        with open(os.path.join(self.root, "vaults/person/alice/decisions/launch.md"), "a", encoding="utf-8") as f:
            f.write(by_hand + "\n")
        code, [found], shown = self.recover()
        self.assertEqual((code, found["outcome"]), (0, "confirmed"), shown)
        self.assertEqual([m["write_id"] for m in found["matches"]], [receipt["answer"]["write_id"]])
        self.assertEqual(len(self.lines()), 3)

    def test_an_answered_line_that_was_removed_since_is_not_called_unwritten(self):
        self.written(*capture(self.root, MINE))
        before = self.file("person/alice", "decisions/launch.md")
        self.cut_off("answered-then-kill", self.APPEND)
        for text, said in ((before, "and the note is as it was before the write"),
                           (before + "\nMore.\n", "but the note is not as you were shown it")):
            with open(os.path.join(self.root, "vaults/person/alice/decisions/launch.md"), "w", encoding="utf-8") as f:
                f.write(text)
            code, [found], shown = self.recover()
            self.assertEqual((code, found["outcome"], found["looked"]), (3, "unobserved", True), shown)
            self.assertEqual(found["unchanged"], text == before)
            self.assertIn("the server answered that it wrote the line, as write ", found["reason"])
            self.assertIn(said, found["reason"])

    def test_the_same_line_landing_first_from_another_capture_is_not_claimed(self):
        # Two captures of the same words are both at the question. One lands, so the other is
        # refused for the changed note, and that answer is lost: the line there is not its own.
        self.seed("person:alice", "person/alice", "decisions/launch.md", "The launch is on Thursday")
        late = Run(self.root, self.APPEND, binary=FLAKY, env=self.env("after"))
        late.until_asked()
        code, receipt, shown = capture(self.root, self.APPEND)
        self.assertEqual((code, receipt["outcome"]), (0, "written"), shown)
        match = self.unproven(*late.end("yes"))
        self.assertEqual(match["write_id"], receipt["write_id"])        # the other one's, and shown as such
        code, [found], shown = self.recover()
        self.assertEqual((code, found["outcome"]), (3, "ambiguous"), shown)
        self.assertEqual(len(self.lines()), 1)

    def test_two_identical_writes_at_once_of_which_no_answer_came(self):
        self.seed("person:alice", "person/alice", "decisions/launch.md", "The launch is on Thursday")
        stops = [os.path.join(self.tmp, "stop %s" % n) for n in "ab"]
        runs = [Run(self.root, self.APPEND, binary=FLAKY, env=self.env("after-then-kill", stop)) for stop in stops]
        for run in runs:
            run.until_asked()
        for run in runs:
            run.answer("yes")
        for run, stop in zip(runs, stops):
            run.kill_at(stop)
        self.assertEqual([run.end()[0] for run in runs], [-9, -9])
        code, found, shown = self.recover()
        self.assertEqual((code, [f["outcome"] for f in found]), (3, ["ambiguous"] * 2), shown)
        self.assertEqual(found[0]["matches"], found[1]["matches"])      # one landed, and either may be it
        self.assertEqual(len(self.lines()), 1)

    def test_two_equal_new_lines_are_both_shown(self):
        self.cut_off("after-then-kill")
        self.seed("person:alice", "person/alice", "decisions/launch.md", "Something between")
        with Reader(self.root, "person:alice") as c:        # the same words from another client
            ok, body = c.call("read", vault="person/alice", note="decisions/launch.md")
            ok, body = c.call("note_append", vault="person/alice", note="decisions/launch.md",
                              expected_checksum=body["loc"]["checksum"], observations=[{
                                  "category": "decision", "text": FRIDAY, "provenance": "stated", "date": today(), "unsourced": CALL}])
            self.assertTrue(ok, body)
        code, [found], shown = self.recover()
        self.assertEqual((code, found["outcome"]), (3, "ambiguous"), shown)
        self.assertEqual([m["text"] for m in found["matches"]], self.lines())
        self.assertIn("2 new lines read like yours", shown)
        self.assertIn("an author id is not the one you wrote with", shown)

    def test_a_line_that_was_there_before_is_not_offered_as_the_write(self):
        self.written(*capture(self.root, MINE))
        self.cut_off("before-then-kill", self.APPEND)
        self.seed("person:alice", "person/alice", "decisions/launch.md", "Something else")
        code, [found], shown = self.recover()
        self.assertEqual((code, found["outcome"], found["matches"]), (3, "unobserved", []), shown)
        self.assertIn("lines that read the same and were there before the write: 1", shown)
        self.assertIn("No new line like yours is there now", shown)
        # While no line shows a write id, that one cannot be told from a new one.
        code, [found], shown = self.recover(wait="1", binary=FLAKY, env=self.env("unindexed"))
        self.assertEqual((code, found["outcome"], len(found["matches"])), (3, "ambiguous", 1), shown)
        self.assertIn("so which are new is not known", shown)
        self.assertNotIn("one new line", shown)

    def test_a_line_typed_by_hand_is_not_taken_for_the_write(self):
        self.cut_off("after-then-kill")
        [line] = self.lines()
        path = os.path.join(self.root, "vaults/person/alice/decisions/launch.md")
        text = self.file("person/alice", "decisions/launch.md").replace(line, line.replace(today(), "2026-12-01", 1))
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        code, [found], shown = self.recover()
        self.assertEqual((code, found["outcome"], found["matches"][0]["write_id"]), (3, "ambiguous", None), shown)
        self.assertIn("without a write id", shown)

    def test_lost_read_access_is_missing_data_and_shows_nothing_of_the_note(self):
        self.seed("person:bob", "team/juniper", "launch.md", "The launch is on Thursday")
        self.cut_off("after-then-kill", self.SHARED)
        config = os.path.join(self.root, "exograph.toml")
        with open(config, encoding="utf-8") as f:
            text = f.read()
        with open(config, "w", encoding="utf-8") as f:
            f.write(text.replace('[people.alice]\nteams = ["juniper"]', "[people.alice]\nteams = []"))
        code, [found], shown = self.recover()
        self.assertEqual((code, found["outcome"], found["looked"], found["matches"]), (3, "unobserved", False, []), shown)
        self.assertIn("COULD NOT LOOK: person:alice cannot read team/juniper now", shown)
        self.assertIn("This does not say whether the line was written", shown)
        for words in (FRIDAY, "Thursday", "no new line"):
            self.assertNotIn(words, shown)
        self.assertEqual(len(self.pending()), 1)
        with open(config, "w", encoding="utf-8") as f:
            f.write(text)
        self.assertEqual(self.recover()[1][0]["outcome"], "ambiguous")

    def test_a_note_that_cannot_be_served_is_not_a_note_without_the_line(self):
        self.cut_off("before-then-kill")
        code, [found], shown = self.recover(binary=os.path.join(self.tmp, "no such program"))
        self.assertEqual((code, found["outcome"], found["looked"]), (3, "unobserved", False), shown)
        folder = os.path.join(self.root, "vaults/person/alice/decisions")
        os.makedirs(folder)
        with open(os.path.join(folder, "launch.md"), "w") as f:         # there, and over 8 MiB
            f.write("# Large\n" + ("x" * 99 + "\n") * 90000)
        for _ in range(2):          # at once, while the server may still be counting what it skips
            code, [found], shown = self.recover()
            self.assertEqual((code, found["looked"], found["unchanged"]), (3, False, False), shown)
            self.assertIn("larger than 8 MiB", shown)

    @unittest.skipIf(os.geteuid() == 0, "root reads every folder")
    def test_a_folder_the_server_cannot_read_may_hold_the_note(self):
        self.cut_off("before-then-kill")
        folder = os.path.join(self.root, "vaults/person/alice/decisions")
        os.makedirs(folder)
        with open(os.path.join(folder, "launch.md"), "w", encoding="utf-8") as f:
            f.write("# Launch\n\n%s\n" % own_line("0" * 8))
        os.chmod(folder, 0)
        try:        # the answer about the note is the plain one, and only a count says more, late
            for how in ({}, {"binary": FLAKY, "env": self.env("counting")}):
                code, out, shown = Run(self.root, ["--recover"], **how).end()
                [found] = out["writes"]
                self.assertEqual((code, found["looked"], found["unchanged"]), (3, False, False), shown)
                self.assertIn("this may be one", found["reason"])
            # A server that does not get to count it in time: not found, and said to be no proof.
            code, out, shown = Run(self.root, ["--recover"], binary=FLAKY, env=self.env("never-counted")).end()
            [found] = out["writes"]
            self.assertEqual((code, found["outcome"], found["absent"], found["unchanged"]), (3, "unobserved", True, False), shown)
            self.assertIn("A file it cannot read and has not counted yet would look the same", shown)
            self.assertIn("This is no proof that the line is not there", shown)
            self.assertNotIn("No new line like yours is there", shown)
        finally:
            os.chmod(folder, 0o700)

    def test_a_path_that_is_another_notes_title_is_no_note(self):
        self.seed("person:alice", "person/alice", "other.md", "Something else", title="decisions/launch.md")
        self.cut_off("before-then-kill")
        code, [found], shown = self.recover()
        self.assertEqual((code, found["outcome"], found["looked"], found["unchanged"]), (3, "unobserved", True, False), shown)

    def test_a_note_that_is_gone_is_missing_data(self):
        self.cut_off("answered-then-kill")
        os.remove(os.path.join(self.root, "vaults/person/alice/decisions/launch.md"))
        code, [found], shown = self.recover()
        self.assertEqual((code, found["outcome"], found["looked"]), (3, "unobserved", False), shown)
        self.assertIn("is not there to be read, and it was", shown)

    def test_what_is_kept_holds_no_words_and_only_its_owner_reads_it(self):
        words = ["Quince", "Rowan", "Sorrel"]
        self.cut_off("before-then-kill", ["--note", "a.md", "--title", words[0], "--i-decided", words[1], words[2]])
        found, indexed = files_with(self.root, words)
        self.assertEqual(found, [])         # the logs of the vaults and the index included
        self.assertGreater(indexed, 0)
        self.cut_off("after-then-kill", ["--note", "b.md", "--title", words[0], "--i-decided", words[1], words[2]])
        self.assertEqual(files_with(self.state, words)[0], [])
        folder = os.path.join(self.state, "exograph-capture")
        self.assertEqual(os.stat(folder).st_mode & 0o777, 0o700)
        for name, data in self.pending().items():
            self.assertEqual(os.stat(os.path.join(folder, name)).st_mode & 0o777, 0o600)
            self.assertEqual(set(json.loads(data)), {"v", "started", "vault", "note", "before", "author", "same",
                                                     "key", "scope", "line", "words"})
            for secret in (self.root, "person:alice"):
                self.assertNotIn(secret.encode(), data)

    def test_another_person_or_root_is_told_only_that_there_are_more(self):
        ident = self.cut_off("after-then-kill")
        other = os.path.join(self.tmp, "another root")
        shutil.copytree(os.path.join(HERE, "fixture"), other)
        for root, who in ((self.root, "person:bob"), (other, "person:alice")):
            code, out, shown = Run(root, ["--recover"], who=who).end()
            self.assertEqual((code, out["writes"], out["others"]), (0, [], 1), shown)
            for part in (ident, "decisions/launch.md", FRIDAY):
                self.assertNotIn(part, shown + json.dumps(out))
            code, out, shown = Run(root, ["--forget", ident], who=who).end()
            self.assertEqual((code, out["outcome"]), (1, "failed"), shown)
        self.assertEqual(len(self.pending()), 1)

    def test_the_same_command_again_shows_the_line_and_asks_before_it_writes(self):
        self.cut_off("after-then-kill")
        for args in (self.APPEND, self.APPEND[:2] + ["--date", "2026-12-01"] + self.APPEND[2:]):    # as on another day
            run = Run(self.root, args)
            shown = run.until_asked()
            self.assertIn("AMBIGUOUS", shown)
            self.assertIn(self.lines()[0], shown)
            self.assertIn("You tried to save these words before (above). Write this line as well?", shown)
            code, receipt, shown = run.end("no")
            self.assertEqual((code, receipt["outcome"], receipt["earlier"][0]["outcome"], receipt["earlier"][0]["same_words"]),
                             (1, "cancelled", "ambiguous", True), shown)
            self.assertEqual((len(self.lines()), len(self.pending())), (1, 1))
        # A yes to that question writes a second line, and settles the first write with it.
        receipt = self.written(*capture(self.root, self.APPEND))
        self.assertEqual((len(self.lines()), self.lines()[1]), (2, receipt["text"]))

    def test_an_earlier_write_that_is_confirmed_is_settled_whatever_is_answered(self):
        self.cut_off("answered-then-kill")
        run = Run(self.root, self.APPEND)
        shown = run.until_asked()
        self.assertIn("CONFIRMED", shown)
        self.assertIn("Write this line as well?", shown)
        code, receipt, shown = run.end("no")
        self.assertEqual((code, receipt["outcome"], receipt["earlier"][0]["outcome"]), (1, "cancelled", "confirmed"), shown)
        self.assertEqual((len(self.lines()), self.pending()), (1, {}))

    @unittest.skipIf(os.geteuid() == 0, "root removes any file")
    def test_a_record_that_cannot_be_removed_is_named_and_the_outcome_stands(self):
        self.cut_off("answered-then-kill")
        [name] = self.pending()
        folder = os.path.join(self.state, "exograph-capture")
        os.chmod(folder, 0o500)
        try:
            code, [found], shown = self.recover()
            self.assertEqual((code, found["outcome"]), (0, "confirmed"), shown)
            self.assertIn("could not be removed, so it will be looked for again: " + os.path.join(folder, name), shown)
            code, out, shown = Run(self.root, ["--forget", name[:-len(".json")]]).end()
            self.assertEqual((code, out["outcome"]), (1, "failed"), shown)
            self.assertIn("could not be removed", out["reason"])
            self.assertEqual(list(self.pending()), [name])
        finally:
            os.chmod(folder, 0o700)

    def test_a_write_to_another_note_is_not_held_up(self):
        self.cut_off("after-then-kill")
        run = Run(self.root, ["--note", "other.md", "--title", "Other", "--i-decided", CALL, "Something else"])
        self.assertNotIn("Before you decide", run.until_asked())
        code, receipt, shown = run.end("yes")
        self.assertEqual((code, receipt["outcome"], len(self.pending())), (0, "written", 1), shown)
        # Other words for the same note: the earlier write is shown, and stays unsettled.
        run = Run(self.root, self.APPEND[:-1] + ["Something else"])
        shown = run.until_asked()
        self.assertIn("Before you decide", shown)
        self.assertIn("\nWrite this line?", shown)
        code, receipt, shown = run.end("yes")
        self.assertEqual((code, receipt["outcome"], len(self.pending())), (0, "written", 1), shown)

    def test_a_capture_that_still_runs_keeps_its_record(self):
        run = Run(self.root, ["--timeout", str(WAIT)] + MINE, binary=FLAKY, env=self.env("hang"))
        try:
            run.until_asked()
            run.answer("yes")
            deadline = time.monotonic() + WAIT
            path = os.path.join(self.root, "vaults/person/alice/decisions/launch.md")
            while not os.path.exists(path):
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.1)
            code, [found], shown = self.recover()
            self.assertEqual((code, found["running"], found["outcome"]), (3, True, "ambiguous"), shown)
            self.assertIn("Another capture has this write open now", shown)
            code, out, shown = Run(self.root, ["--forget", found["attempt"]]).end()
            self.assertEqual((code, out["outcome"], len(self.pending())), (1, "failed", 1), shown)
        finally:
            run.proc.send_signal(2)         # the client stops its server, and says what it knows
        self.unproven(*run.end())

    def test_forget_drops_the_record_and_touches_no_vault(self):
        ident = self.cut_off("after-then-kill")
        before = record(self.root)
        code, out, shown = Run(self.root, ["--forget", ident]).end()
        self.assertEqual((code, out), (0, {"outcome": "forgotten", "attempt": ident}), shown)
        self.assertEqual((self.pending(), record(self.root)), ({}, before))
        self.assertEqual(Run(self.root, ["--forget", ident]).end()[0], 1)

    def test_nothing_is_sent_when_the_record_cannot_be_kept(self):
        before = record(self.root)
        code, receipt, shown = capture(self.root, ["--state", os.path.join(self.root, "exograph.toml")] + MINE)
        self.assertEqual((code, receipt["outcome"]), (1, "not_written"), shown)
        self.assertIn("--state", shown)
        self.assertEqual(record(self.root), before)

    def test_a_record_that_cannot_be_read_is_named_and_kept(self):
        ident = self.cut_off("after-then-kill")
        path = os.path.join(self.state, "exograph-capture", ident + ".json")
        good = self.pending()[ident + ".json"]
        for bad in (b"", good[:40], good.replace(b'"scope": "', b'"scope": "x'), good.replace(b'"line": "', b'"line": "\xc3\xa9')):
            with open(path, "wb") as f:
                f.write(bad)
            code, out, shown = Run(self.root, ["--recover"]).end()
            self.assertEqual((code, out["writes"], out["others"], out["unreadable"]), (3, [], 0, [path]), shown)
            self.assertIn("This record cannot be read", shown)
            self.assertNotIn("waiting to be settled", shown)
            code, out, shown = Run(self.root, ["--forget", ident]).end()
            self.assertEqual((code, out["outcome"]), (1, "failed"), shown)
            self.assertIn("this record cannot be read", out["reason"])
            self.assertTrue(os.path.exists(path))
        # Nor is it passed over when the line is given again.
        run = Run(self.root, self.APPEND)
        self.assertIn("this record of an earlier write cannot be read, so it may have been this line: " + path, run.until_asked())
        code, out, shown = run.end("no")
        self.assertEqual((code, out), (1, {"outcome": "cancelled", "unreadable": [path]}), shown)

    def test_a_write_elsewhere_settles_nothing_and_its_log_names_no_look(self):
        self.seed("person:alice", "person/alice", "private/worry.md", "Something private", title="Worry")
        ident = self.cut_off("after-then-kill", ["--note", "private/worry.md", "--i-decided", CALL, FRIDAY])
        run = Run(self.root, ["--vault", "team/juniper", "--title", "Juniper launch"] + self.APPEND)
        self.assertIn("You tried to save these words before (above).", run.until_asked())
        code, receipt, shown = run.end("yes")
        self.assertEqual((code, receipt["outcome"], list(self.pending())), (0, "written", [ident + ".json"]), shown)
        logs = [data.decode() for path, data in record(self.root).items()
                if path.startswith("vaults/team/juniper/.exograph/writes/") and path.endswith(".jsonl")]
        [entry] = [json.loads(line) for log in logs for line in log.splitlines()]
        self.assertEqual((entry["served"].get("notes") or [], entry["served"].get("redacted")), ([], None), entry)

    def test_an_earlier_write_that_could_not_be_looked_for_stays(self):
        # The note went away, so the first write cannot be settled by one that makes it again.
        ident = self.cut_off("answered-then-kill")
        os.remove(os.path.join(self.root, "vaults/person/alice/decisions/launch.md"))
        run = Run(self.root, MINE)
        self.assertIn("COULD NOT LOOK", run.until_asked())
        code, receipt, shown = run.end("yes")
        self.assertEqual((code, receipt["outcome"], list(self.pending())), (0, "written", [ident + ".json"]), shown)

    def test_a_line_without_a_write_id_from_before_is_not_called_new(self):
        path = os.path.join(self.root, "vaults/person/alice/decisions/launch.md")
        os.makedirs(os.path.dirname(path))
        with open(path, "w", encoding="utf-8") as f:
            f.write("# Launch\n\n%s\n" % own_line("0" * 8))
        self.cut_off("before-then-kill", ["--wait", "2"] + self.APPEND)
        with open(path, "a", encoding="utf-8") as f:
            f.write("\nMore.\n")
        code, [found], shown = self.recover(wait="2")
        self.assertEqual((code, found["outcome"], len(found["matches"])), (3, "ambiguous", 1), shown)
        self.assertIn("so which are new is not known", shown)
        self.assertNotIn("one new line", shown)

    def test_the_command_it_prints_finds_the_write(self):
        state = os.path.join(self.tmp, "kept here")
        code, receipt, shown = capture(self.root, ["--state", state] + MINE, binary=FLAKY, env=self.env("after"))
        self.assertEqual((code, receipt["outcome"]), (3, "unknown"), shown)
        [line] = [l for l in shown.splitlines() if l.startswith("To look again: ")]
        proc = subprocess.run(shlex.split(line[len("To look again: "):]), capture_output=True, text=True, timeout=WAIT,
                              env=self.env(""))
        self.assertEqual((proc.returncode, proc.stderr), (3, ""), proc.stdout)
        self.assertIn("Write %s, begun " % receipt["recovery"]["attempt"], proc.stdout)

    def test_recover_takes_no_line(self):
        for more in (MINE, ["--note", "a.md"], ["--category", "fact"], [FRIDAY], ["--date", "2026-12-21"]):
            code, out, shown = Run(self.root, ["--recover"] + more).end()
            self.assertEqual((code, out), (2, None), shown)


class Record(unittest.TestCase):
    """The file of one write, where the disk or the lock fails. No server."""

    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="exograph-capture-state-")
        self.addCleanup(shutil.rmtree, self.folder)

    def start(self):
        return pending.start(self.folder, self.folder, "person:alice", "decision", FRIDAY, "- a line",
                             vault="person/alice", note="a.md", before=None, author="0" * 8, same=[])

    def find(self):
        return pending.find(self.folder, self.folder, "person:alice")

    def test_a_disk_that_takes_a_part_at_a_time_keeps_it_whole(self):
        class Parts:
            def __init__(self, handle):
                self.handle, self.fileno = handle, handle.fileno

            def write(self, data):
                return self.handle.write(data[:7])
        path = os.path.join(self.folder, "x")
        with open(path, "wb", buffering=0) as f:
            pending.keep(Parts(f), {"a": "long enough for several"})
        with open(path, "rb") as f:
            self.assertEqual(json.loads(f.read()), {"a": "long enough for several"})

    def test_a_record_that_cannot_be_locked_or_flushed_is_not_started(self):
        for failing in ("fcntl.flock", "os.fsync"):
            with mock.patch("pending." + failing, side_effect=OSError(37, "No locks available")):
                self.assertRaises(OSError, self.start)
            self.assertEqual(os.listdir(self.folder), [])

    def test_two_writes_never_share_a_record(self):
        first = self.start()
        with open(first.path, "rb") as f:
            kept = f.read()
        open(os.path.join(self.folder, "22222222.json.new"), "w").close()       # one that is being made
        with mock.patch("pending.secrets.token_hex", side_effect=["0" * 32, first.id, "22222222", "33333333"]):
            second = self.start()
        with open(first.path, "rb") as f:
            self.assertEqual(f.read(), kept)
        self.assertEqual(sorted(os.listdir(self.folder)), sorted([first.id + ".json", "22222222.json.new", "33333333.json"]))
        first.close()
        second.close()

    def test_a_record_is_removed_once(self):
        # Its name is free after that, and may be another write's.
        attempt = self.start()
        self.assertTrue(attempt.close())
        with open(attempt.path, "w") as f:
            f.write("another's")
        self.assertTrue(attempt.close())
        self.assertTrue(os.path.exists(attempt.path))

    def test_a_system_without_locks_starts_and_drops_nothing(self):
        with mock.patch("pending.fcntl", None):
            self.assertRaisesRegex(OSError, "no file locks", self.start)
        self.assertEqual(os.listdir(self.folder), [])
        attempt = self.start()
        with mock.patch("pending.fcntl", None):
            self.assertEqual(self.find(), ([], 0, [attempt.path]))
        attempt.close()

    def test_a_record_that_cannot_be_removed_is_told(self):
        attempt = self.start()
        with mock.patch("pending.os.remove", side_effect=PermissionError(13, "Permission denied")):
            self.assertFalse(attempt.close())
        self.assertEqual(os.listdir(self.folder), [attempt.id + ".json"])

    def test_a_lock_that_cannot_be_asked_for_is_not_taken_for_a_free_one(self):
        attempt = self.start()
        with mock.patch("pending.fcntl.flock", side_effect=OSError(37, "No locks available")):
            self.assertEqual(self.find(), ([], 0, [attempt.path]))
        [seen], _, _ = self.find()
        self.assertTrue(seen.running)
        seen.close()
        self.assertTrue(os.path.exists(attempt.path))       # it is not the other's to remove
        attempt.close()
        self.assertEqual(os.listdir(self.folder), [])

    def test_a_record_has_its_name_only_once_it_is_whole(self):
        def keep(handle, record):
            self.assertEqual([name[8:] for name in os.listdir(self.folder)], [".json.new"])
            self.assertEqual(self.find(), ([], 0, []))      # nothing was sent for it
            kept(handle, record)
        kept = pending.keep
        with mock.patch("pending.keep", keep):
            attempt = self.start()
        [seen], _, _ = self.find()
        self.assertEqual((seen.id, seen.running), (attempt.id, True))       # locked under its new name as well
        seen.close()
        attempt.close()
        # So a file of that name with nothing in it was damaged.
        path = os.path.join(self.folder, "0123abcd.json")
        open(path, "w").close()
        self.assertEqual(self.find(), ([], 0, [path]))

    def again(self, name):
        """The next write, which gets this name."""
        with mock.patch("pending.secrets.token_hex", side_effect=["0" * 32, name]):
            attempt = self.start()
        self.assertEqual(attempt.id, name)
        return attempt

    def kept(self):
        """Each file of the folder with what it holds."""
        out = {}
        for name in os.listdir(self.folder):
            with open(os.path.join(self.folder, name), "rb") as f:
                out[name] = f.read()
        return out

    def still_running(self, attempt, kept):
        """The record of a write under way is there as it was, and still locked by that write."""
        self.assertEqual(self.kept(), kept)
        [seen], _, _ = self.find()
        self.assertEqual((seen.id, seen.running), (attempt.id, True))
        seen.close()
        self.assertTrue(attempt.close())
        self.assertEqual(os.listdir(self.folder), [])

    def test_a_record_settled_while_it_was_being_opened_does_not_cost_the_next_one_its_name(self):
        # `find` has opened the file and is held up there. Meanwhile the write is settled, and
        # the next one gets its name. What `find` has open is the old file, which is nobody's
        # write now. Whoever closes what `find` lists leaves the new record alone.
        first, later, free = self.start(), [], pending.free

        def held_up(handle):
            if not later:
                later.append(first.close())
                later.append(self.again(first.id))
            return free(handle)
        with mock.patch("pending.free", held_up):
            mine, others, unreadable = self.find()
        settled, second = later
        kept = self.kept()
        self.assertEqual((settled, list(kept), others, unreadable), (True, [first.id + ".json"], 0, []))
        for attempt in mine:
            self.assertTrue(attempt.close())
        self.assertEqual([attempt.id for attempt in mine], [])      # and it is listed as no write that waits
        self.still_running(second, kept)

    def test_a_file_that_has_a_records_name_by_now_is_not_removed_for_the_record(self):
        def another(path):
            with open(path + ".other", "w") as f:
                f.write("another's")
            os.replace(path + ".other", path)
        # The record of a capture that was cut off, in the hands of one that looked for it and
        # settles it. Before that one closes it, its name goes to another file,
        cut_off = self.start()
        cut_off.release()
        [seen], _, _ = self.find()
        another(seen.path)
        self.assertTrue(seen.close())
        self.assertEqual(self.kept(), {seen.id + ".json": b"another's"})
        os.remove(seen.path)
        # or the record is removed and the next write gets its name,
        cut_off = self.start()
        cut_off.release()
        [seen], _, _ = self.find()
        os.remove(seen.path)
        second = self.again(seen.id)
        kept = self.kept()
        self.assertTrue(seen.close())
        self.still_running(second, kept)
        # or the capture that made the record still runs, and closes it itself.
        own = self.start()
        another(own.path)
        self.assertTrue(own.close())
        self.assertEqual(self.kept(), {own.id + ".json": b"another's"})

    def test_a_record_is_removed_from_the_folder_it_was_made_in(self):
        # The folder is moved away, and the next write to a new one at its path gets the same name.
        for found in (False, True):
            first = self.start()
            if found:
                first.release()
                [first], _, _ = self.find()
            away = tempfile.mkdtemp(prefix="exograph-capture-state-")
            self.addCleanup(shutil.rmtree, away)
            os.rename(self.folder, os.path.join(away, "moved"))
            os.mkdir(self.folder)
            second = self.again(first.id)
            self.assertEqual(second.path, first.path)
            kept = self.kept()
            self.assertTrue(first.close())
            self.assertEqual(os.listdir(os.path.join(away, "moved")), [])       # its own, where that is now
            self.still_running(second, kept)


class Receipt(unittest.TestCase):
    """What `receipt` says of a line read back that is not the line shown. No server: the
    line is made up, as a second client that read something else would return it."""

    PLAN = {"vault": "team/juniper", "note": "launch.md", "category": "decision", "text": FRIDAY,
            "evidence": {"source": {"title": "Launch call 2026-12-21", "at": "m2"}},
            "line": "- [decision] %s #stated (by:alice@aaaaaaaa 2026-12-23) src:[[Launch call 2026-12-21]] @m2 (2026-12-23)" % FRIDAY,
            "bare": "- [decision] %s #stated (by:alice) src:[[Launch call 2026-12-21]] @m2 (2026-12-23)" % FRIDAY}
    AUTHOR = {"id": "aaaaaaaa", "chain": ["person:alice"]}

    def differs(self, **changed):
        line = {"loc": {"vault": "team/juniper", "note": "launch.md", "lines": [12, 12], "line_id": "0" * 12},
                "author": dict(self.AUTHOR), "category": "decision", "provenance": "stated", "write_id": "w.1",
                "sources": [{"target": "Launch call 2026-12-21", "at": "m2", "resolved": True}],
                "text": self.PLAN["line"].replace("2026-12-23)", "2026-12-24)", 1)}     # written a day later
        line.update(changed)
        args = type("Args", (), {"who": "person:alice"})
        return client.receipt(args, self.PLAN, self.AUTHOR, line, None)["differs"]

    def test_the_line_shown_differs_in_nothing(self):
        self.assertEqual(self.differs(), [])

    def test_a_title_that_looks_like_a_stamp_is_a_title(self):
        # The server refuses a stamp in the words of a line. The title of a source can hold one.
        line = "- [decision] %s #stated (by:%%s) src:[[Call (by:bob@%%s)]] (2026-12-23)" % FRIDAY
        bare = line % ("alice", "11111111 2026-12-01")
        self.assertEqual(bare, client.unstamped(line % ("alice@aaaaaaaa 2026-12-24", "11111111 2026-12-01")))
        self.assertNotEqual(bare, client.unstamped(line % ("alice@aaaaaaaa 2026-12-24", "22222222 2026-12-02")))
        stamp = "(by:bob@11111111 2026-12-01)"          # and a line full of them, 5 MB, is one step
        self.assertEqual(client.unstamped(stamp * 180000), "(by:bob)" + stamp * 179999)

    def test_each_thing_that_is_not_as_shown_is_named(self):
        for changed, said in (
                ({"loc": {"vault": "org", "note": "launch.md", "lines": [12, 12], "line_id": "0" * 12}}, "not where you were shown"),
                ({"author": {"id": "bbbbbbbb", "chain": ["person:alice"]}}, "its author is person:alice (bbbbbbbb)"),
                ({"author": {"id": "aaaaaaaa", "chain": ["person:alice", "agent:alice-assistant"]}}, "its author is"),
                ({"text": self.PLAN["line"].replace("Friday", "Monday")}, "its text is not the line you were shown"),
                ({"category": "fact"}, "does not read as a stated decision"),
                ({"provenance": "hunch"}, "does not read as a stated decision"),
                ({"unsourced": "standup"}, "does not read as a stated decision"),
                ({"sources": []}, "its sources are not the one you were shown"),
                ({"sources": [{"target": "Launch call 2026-12-21", "resolved": True}]}, "its sources are not"),
                ({"sources": [{"target": "Launch call 2026-12-21", "at": "m2", "resolved": False}]}, "does not resolve")):
            self.assertEqual(len(self.differs(**changed)), 1, changed)
            self.assertIn(said, self.differs(**changed)[0])


STANDIN = r'''#!%s
"""A server that answers `initialize` at once, and any other request once the file .answer is
there beside it. It holds the file .alive locked while it lives, and ends by itself: when its
input closes, once the file .go is there, or after ten minutes. It sends no signal."""
import fcntl, json, os, sys, threading, time
alive = open(sys.argv[0] + ".alive", "w")
fcntl.flock(alive, fcntl.LOCK_EX)
end = time.monotonic() + 600


def answer():
    for line in iter(sys.stdin.readline, ""):
        message = json.loads(line)
        if "id" in message:
            while message.get("method") != "initialize" and not os.path.exists(sys.argv[0] + ".answer"):
                time.sleep(0.01)
            result = {"structuredContent": {}}
            print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
    os._exit(0)


threading.Thread(target=answer, daemon=True).start()
while not os.path.exists(sys.argv[0] + ".go") and time.monotonic() < end:
    time.sleep(0.01)
os._exit(0)         # at once, whatever the other thread is reading
'''


class Watched:
    """The server's process as the client has it. `late` is called where someone has looked
    whether it was reaped."""

    def __init__(self, server, late):
        self.server, self.late = server, late

    def __getattr__(self, name):
        return getattr(self.server, name)

    @property
    def returncode(self):
        code = self.server.returncode
        self.late()
        return code


class Stopping(unittest.TestCase):
    """When the server's group is signalled and when the server is reaped. The server is a
    stand-in that ends by itself, and `os.killpg` is replaced for the whole test: no signal is
    sent here, to this server or to anything else.

    The call that stops a late server runs in a thread of its own. Here it is held up where it
    has looked whether the server was reaped, and again where it signals. Meanwhile the server
    ends by itself, and the caller is free to reap it. Once it is reaped, its process id may be
    another group's: no signal may be sent to that id then."""

    GRACE = 1       # seconds in which a caller that is free to reap a server that has ended does so

    def setUp(self):
        folder = tempfile.mkdtemp(prefix="exograph-capture-")
        self.addCleanup(shutil.rmtree, folder)
        self.binary = os.path.join(folder, "server")
        with open(self.binary, "w") as f:
            f.write(STANDIN % sys.executable)
        os.chmod(self.binary, 0o700)
        # `sent` has, of each signal: (to the server's own group, by the late call, after the server was reaped).
        self.caller, self.server, self.sent, self.held_up = threading.current_thread(), None, [], set()
        replaced = mock.patch("capture.os.killpg", self.killpg)
        replaced.start()
        self.addCleanup(replaced.stop)
        self.addCleanup(self.end)
        self.session = client.Session(self.binary, folder, "person:alice", WAIT)
        self.server = self.session.proc
        self.session.proc, self.session.timeout = Watched(self.server, self.late), 0.2

    def end(self):
        # By itself, and waited for. The session is stopped under the same replacement.
        open(self.binary + ".go", "w").close()
        if self.server:
            self.session.stop()

    def reaped(self):
        return self.server is not None and self.server.returncode is not None

    def late(self):
        """Holds the late call up until the server has ended and the caller has had time to reap it."""
        if threading.current_thread() is self.caller:
            return False
        self.held_up.add(threading.current_thread())
        open(self.binary + self.then, "w").close()
        with open(self.binary + ".alive") as alive:
            fcntl.flock(alive, fcntl.LOCK_EX)       # which it gets once the stand-in has ended
        deadline = time.monotonic() + self.GRACE
        while not self.reaped() and time.monotonic() < deadline:
            time.sleep(0.01)
        return True

    def killpg(self, group, how):
        if self.server is None:         # it did not get as far as its first answer
            open(self.binary + ".go", "w").close()
            return
        before = self.reaped()
        late = self.late()
        self.sent.append((group == self.server.pid, late, before or self.reaped()))

    def no_signal_after_it_was_reaped(self):
        self.assertTrue(self.reaped())
        for thread in self.held_up:         # the late call has done all it does
            thread.join(WAIT)
            self.assertFalse(thread.is_alive())
        self.assertEqual([each for each in self.sent if each[2] or not each[0]], [])
        self.assertIn((True, True, False), self.sent, "the late call sent no signal, so nothing was tried")

    def test_a_late_call_signals_no_server_that_ended_and_was_reaped_meanwhile(self):
        self.then = ".go"           # held up, the late call lets the server end without an answer
        self.assertRaisesRegex(client.NoAnswer, "no answer to tools/call within 0.2 seconds", self.session.call, "status")
        self.no_signal_after_it_was_reaped()

    def test_a_late_call_signals_no_server_that_answered_and_was_closed_meanwhile(self):
        self.then = ".answer"       # held up, the late call lets the answer come after all
        self.assertEqual(self.session.call("status"), (True, {}))
        self.session.close()
        self.no_signal_after_it_was_reaped()


if __name__ == "__main__":
    if "--binary" in sys.argv:
        at = sys.argv.index("--binary")
        BINARY = os.path.abspath(sys.argv[at + 1])
        del sys.argv[at:at + 2]
    if not os.path.exists(BINARY):
        sys.exit("no exograph binary at %s: build one (cargo build --release) or give --binary" % BINARY)
    unittest.main()
