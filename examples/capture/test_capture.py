#!/usr/bin/env python3
"""Checks capture.py against a real `exograph serve`.

    python3 examples/capture/test_capture.py [--binary <exograph>] [unittest arguments]

Every test copies fixture/ to a temporary root, runs capture.py as a person would (its
own process, answers typed on standard input), and then looks for itself: at the files,
and through clients of its own, which share no code with capture.py. Python 3.9 or
later and eval/mcp.py of this repository; nothing else, and no network. POSIX only.
"""
import datetime
import json
import os
import pty
import select
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
CAPTURE = os.path.join(HERE, "capture.py")
FLAKY = os.path.join(HERE, "flaky_server.py")
BINARY = os.environ.get("EXOGRAPH_BINARY") or os.path.join(REPO, "target", "release", "exograph")
sys.path[:0] = [os.path.join(REPO, "eval"), HERE]
import capture as client  # noqa: E402  (only for Receipt, which calls one function of it)
import mcp  # noqa: E402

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


def capture(root, args, answers=("yes",), **how):
    return Run(root, args, **how).end(*answers)


class Case(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="exograph-capture-")
        self.root = os.path.join(self.tmp, "a root")       # a space: nothing goes through a shell
        shutil.copytree(os.path.join(HERE, "fixture"), self.root)

    def tearDown(self):
        shutil.rmtree(self.tmp)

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
        return receipt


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
        code, receipt, shown = run.end("yes")
        self.assertEqual((code, receipt["outcome"], receipt["answered"]), (0, "written", False), shown)
        self.assertEqual(self.file("team/juniper", "launch.md"), between + receipt["text"] + "\n")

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
        self.assertEqual((code, receipt["outcome"]), (0, "written"), shown)
        self.assertIn("no answer", shown.lower())
        self.assertFalse(receipt["answered"])
        self.assertEqual(receipt["text"], own_line(receipt["author"]["id"]))
        with Reader(self.root, "person:alice") as c:
            line = c.line("person/alice", "decisions/launch.md", receipt["line"])
        self.assertEqual((line["loc"]["line_id"], line["write_id"]), (receipt["line_id"], receipt["write_id"]))

    def test_not_written_without_an_answer_is_said_to_be_not_written(self):
        before = record(self.root)
        code, receipt, shown = self.flaky("before")
        self.assertEqual((code, receipt["outcome"]), (1, "not_written"), shown)
        self.assertIn("No answer to the write", shown)
        self.assertEqual(record(self.root), before)

    def test_an_earlier_line_with_the_same_words_is_not_taken_for_the_new_one(self):
        self.written(*capture(self.root, MINE))
        before = record(self.root)
        code, receipt, shown = self.flaky("before", MINE[:2] + MINE[4:])
        self.assertEqual((code, receipt["outcome"]), (1, "not_written"), shown)
        self.assertIn("No answer to the write", shown)
        self.assertEqual(record(self.root), before)
        code, receipt, shown = self.flaky("after", MINE[:2] + MINE[4:])
        self.assertEqual((code, receipt["outcome"]), (0, "written"), shown)
        self.assertEqual(receipt["line"], len(self.file("person/alice", "decisions/launch.md").splitlines()))

    def test_a_long_note_is_looked_through_to_its_end(self):
        Written.long_note(self)
        code, receipt, shown = self.flaky("after", ["--note", "log.md", "--i-decided", CALL, FRIDAY])
        self.assertEqual((code, receipt["outcome"], receipt["line"]), (0, "written", 1209), shown)
        self.assertEqual(self.file("person/alice", "log.md").split("\n")[1208], receipt["text"])

    def test_a_server_that_hangs_is_stopped_and_the_note_looked_at(self):
        code, receipt, shown = self.flaky("hang", timeout="3")
        self.assertEqual((code, receipt["outcome"]), (0, "written"), shown)
        self.assertIn("no answer to tools/call within 3 seconds, so the server was stopped", shown)
        self.assertFalse(receipt["answered"])

    def test_a_note_that_is_gone_when_looked_for_leaves_it_unknown(self):
        self.seed("person:alice", "person/alice", "decisions/launch.md", "The launch is on Thursday")
        code, receipt, shown = self.flaky("after-then-gone", MINE[:2] + MINE[4:])
        self.assertEqual((code, receipt["outcome"]), (3, "unknown"), shown)
        self.assertIn("not known whether the line was written", shown)
        self.assertNotIn("Nothing was written", shown)
        logs = [p for p in record(self.root) if "/.exograph/writes/" in p and p.endswith(".jsonl")]
        self.assertEqual(len(logs), 2, logs)        # the write happened: the seed's log and this one's

    def test_a_server_stopped_for_being_late_writes_nothing_afterwards(self):
        before = record(self.root)
        # A process the stand-in started would pass the write on after six seconds. The
        # client stops the stand-in after three, and that process with it. The same when
        # the stand-in itself has ended by then.
        for drop in ("late", "late-and-gone"):
            code, receipt, shown = self.flaky(drop, timeout="3")
            self.assertEqual((code, receipt["outcome"]), (1, "not_written"), shown)
            self.assertIn("No answer to the write", shown)
            self.assertIn("exactly as you were shown it", shown)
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

    def test_an_internal_error_is_settled_by_looking(self):
        before = record(self.root)
        code, receipt, shown = self.flaky("internal-before")
        self.assertEqual((code, receipt["outcome"]), (1, "not_written"), shown)
        self.assertTrue(receipt["reason"].startswith("the server failed during the write"), receipt)
        self.assertIn("The server failed during the write", shown)
        self.assertEqual(record(self.root), before)
        code, receipt, shown = self.flaky("internal-after")
        self.assertEqual((code, receipt["outcome"], receipt["answered"]), (0, "written", False), shown)
        self.assertEqual(self.file("person/alice", "decisions/launch.md").splitlines()[-1], receipt["text"])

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

    def test_a_vault_other_than_the_one_answered(self):
        code, receipt, shown = self.flaky("other-vault")
        self.assertEqual((code, receipt["outcome"]), (3, "written"), shown)
        self.assertEqual(receipt["vault"], "person/alice")      # where the second client read it
        self.assertIn("DIFFERENT", shown)
        self.assertIn("vault", receipt["differs"][0])

    def test_an_author_other_than_the_one_shown(self):
        code, receipt, shown = self.flaky("other-author")
        self.assertEqual((code, receipt["outcome"]), (3, "written"), shown)
        self.assertIn("author id 00000000\n", shown)           # what the person was shown
        self.assertNotEqual(receipt["author"]["id"], "00000000")
        self.assertEqual(receipt["differs"], ["its author is person:alice (%s), not the one you were shown"
                                              % receipt["author"]["id"]])


class Receipt(unittest.TestCase):
    """What `receipt` says of a line read back that is not the line shown. No server: the
    line is made up, as a second client that read something else would return it."""

    PLAN = {"vault": "team/juniper", "note": "launch.md", "category": "decision", "text": FRIDAY,
            "evidence": {"source": {"title": "Launch call 2026-12-21", "at": "m2"}},
            "line": "- [decision] %s #stated (by:alice@aaaaaaaa 2026-12-23) src:[[Launch call 2026-12-21]] @m2 (2026-12-23)" % FRIDAY}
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


if __name__ == "__main__":
    if "--binary" in sys.argv:
        at = sys.argv.index("--binary")
        BINARY = os.path.abspath(sys.argv[at + 1])
        del sys.argv[at:at + 2]
    if not os.path.exists(BINARY):
        sys.exit("no exograph binary at %s: build one (cargo build --release) or give --binary" % BINARY)
    unittest.main()
