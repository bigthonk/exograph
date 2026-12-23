#!/usr/bin/env python3
"""How much context does a new assistant spend to find one decision in a memory handoff?

    python3 eval/context_cost/run.py [--binary target/release/exograph] [--out report.json]
        [--revision <commit the binary was built from>]

Asks a real binary the questions of QUESTIONS over MCP stdio, on a copy of fixture/, once
per strategy of STRATEGIES. Every strategy must give the same answer from the same line of
the same note. Counts requests, and the bytes of three things a client puts in a model's
context: the tool definitions, the arguments of the calls and the answers. No model, no
network, no key. README.md says what is counted and what is not.

Exits 1, and writes no report, when an answer or its source is not the expected one, when
the tool list or an answer is not what the contract says, when a second run on a new root
differs, or when one of two controls (the decision taken out, a missing answer put in)
does not give its own answer. README.md has the whole list. Python standard library only.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import mcp  # noqa: E402

FIXTURE = HERE / "fixture"
# The reader is another person's assistant than the one that wrote the handoff.
READER = ["--as", "agent:relay", "--for", "person:bob"]
HANDOFF = "handoffs/export-service.md"
LIMIT = 5  # hits asked for; a strategy looks at one page and no further

# `answer` finds the answer in the text of a decision line. `expected` is every answer to
# be found, each with its source: the vault, the note and the id of the line. `served` is
# text every strategy must have been given: without it, "no answer" could be an empty search.
QUESTIONS = {
    "decision": {
        "question": "How long are finished exports kept?",
        "query": "finished exports kept",
        "answer": r"Finished exports are kept for (\d+ \w+)",
        "expected": [("14 days", "org/%s#^0abfb358e64a" % HANDOFF)],
        "served": "Finished exports are kept for 14 days",
    },
    "no-answer": {
        "question": "How long is the audit log kept?",
        "query": "audit log kept",
        "answer": r"The audit log is kept for (\d+ \w+)",
        "expected": [],
        "served": "How long to keep the audit log is open",
    },
}

# The lines of the handoff note the controls take out and put in, and the answers that
# every strategy must then give: the superseded decision, and the one put in.
CURRENT = "- [supersedes] Finished exports are kept for 14 days,"
AUDIT = ("- [decision] The audit log is kept for 400 days #stated (by:scout@501c49ae 2026-12-23) "
         "src:[[Export review 2026-12-08]] @m5 (2026-12-08)\n")
WITHOUT_CURRENT = [("30 days", "org/%s#^253b58882c5a" % HANDOFF)]
WITH_AUDIT = [("400 days", "org/%s#^3fcbf1fcf813" % HANDOFF)]

BYTES_PER_TOKEN = 4  # a rule of thumb, used for the estimates and for nothing else


class Failed(Exception):
    pass


def size(value):
    """The UTF-8 bytes of a value as compact JSON."""
    return len(compact(value).encode())


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class Tee:
    """The server's output, keeping the last line as it was sent."""

    def __init__(self, stream):
        self.stream, self.last = stream, b""

    def readline(self):
        self.last = self.stream.readline()
        return self.last


class Session:
    """One assistant's session: the tool definitions once, then the calls it makes. Used
    in a `with`, which stops the server whatever happens."""

    def __init__(self, binary, root):
        self.server = mcp.Server(str(binary), str(root), READER, check_shapes=True)
        self.wire = self.server.proc.stdout = Tee(self.server.proc.stdout)
        self.calls = []

    def __enter__(self):
        try:
            self.server.handshake()
            self.tools_bytes = self.list_tools()
        except BaseException:
            self.server.close()
            raise
        return self

    def __exit__(self, failure, *_):
        code = self.server.close()
        if failure:
            return
        if code != 0:
            raise Failed("the server exited %s" % code)
        if self.server.violations:
            raise Failed("not the contract's response shape: %s" % self.server.violations)

    def list_tools(self):
        """The bytes of the tool definitions."""
        listed = self.server.tools()
        wrong = mcp.tools_problems(listed)
        if len(listed) != len(mcp.TOOLS):
            wrong.append("tools/list has %d tools, not %d" % (len(listed), len(mcp.TOOLS)))
        if wrong:
            raise Failed("\n".join(wrong))
        tools = compact(listed)
        if tools.encode() not in self.wire.last:
            raise Failed("tools/list is not compact JSON on the wire: its bytes cannot be counted")
        return len(tools.encode())

    def ask(self, tool, **args):
        ok, body, _ = self.server.call(tool, args)
        if not ok:
            raise Failed("%s %s: %s" % (tool, compact(args), compact(body)))
        text = json.loads(self.wire.last)["result"]["content"][0]["text"]
        self.calls.append({"tool": tool, "arguments": args, "argument_bytes": size(args),
                           "returned_bytes": len(text.encode())})
        return body


class Reader:
    """What the assistant has been served so far, and the answers in it.

    A line is known by its vault, note, note checksum and number. An answer counts only in
    a decision line that no served line supersedes, and its source is the line id that came
    with a search hit: an answer whose id was never served has no source.
    """

    def __init__(self, pattern):
        self.pattern = re.compile(r"- \[(?:decision|supersedes)\] .*?" + pattern)
        self.text, self.ids, self.superseded = {}, {}, set()

    def key(self, loc, line):
        return loc["vault"], loc["note"], loc["checksum"], line

    def search(self, body, text=False):
        for hit in body["hits"]:
            loc = hit["loc"]
            key = self.key(loc, loc["lines"][0])
            self.ids[key] = loc.get("line_id")
            if "superseded_by" in hit:
                self.superseded.add(key)
            if text:
                self.text[key] = hit["text"][0]

    def read(self, body):
        if body["truncated"] or body.get("cut"):
            raise Failed("read was cut short: %s" % compact(body["loc"]))
        loc = body["loc"]
        first = loc.get("lines", [1])[0]
        for number, line in enumerate(body["text"].removesuffix("\n").split("\n"), first):
            self.text[self.key(loc, number)] = line
        for item in body.get("superseded", []):
            self.superseded.add(self.key(loc, item["line"]))

    def was_served(self, text):
        return any(text in line for line in self.text.values())

    def answers(self):
        out = []
        for key, line in sorted(self.text.items()):
            match = self.pattern.match(line)
            if match and key not in self.superseded:
                out.append((match.group(1), "%s/%s#^%s" % (key[0], key[1], self.ids.get(key))))
        return out


# ---- the strategies: each stops as soon as it has an answer ----

def concise_search_targeted_reads(session, reader, query):
    """Search for places only, then read the one line of each hit, best first. A hit that
    says it is superseded is not read."""
    body = session.ask("search", query=query, scope=["notes"], limit=LIMIT)
    reader.search(body)
    for hit in body["hits"]:
        if reader.answers():
            return
        if "superseded_by" not in hit:
            loc = hit["loc"]
            reader.read(session.ask("read", vault=loc["vault"], note=loc["note"], lines=loc["lines"]))


def detailed_search(session, reader, query):
    """Search with the text and record of every hit, and read nothing."""
    reader.search(session.ask("search", query=query, scope=["notes"], limit=LIMIT,
                              verbosity="detailed"), text=True)


def detailed_search_full_note(session, reader, query):
    """The same search, then the whole of each note it names, best first. The answer is
    taken from the note, not from the hit."""
    body = session.ask("search", query=query, scope=["notes"], limit=LIMIT, verbosity="detailed")
    reader.search(body)
    for vault, note in dict.fromkeys((h["loc"]["vault"], h["loc"]["note"]) for h in body["hits"]):
        if reader.answers():
            return
        reader.read(session.ask("read", vault=vault, note=note))


STRATEGIES = {
    "concise search, targeted reads": concise_search_targeted_reads,
    "detailed search": detailed_search,
    "detailed search, full note": detailed_search_full_note,
}


# ---- the runs ----

def prepare(binary, root, edit=None):
    """A new root from the fixture, its index built from the files. `edit` changes the
    text of the handoff note first."""
    shutil.copytree(FIXTURE, root)
    if edit:
        note = root / "vaults/org" / HANDOFF
        note.write_text(edit(note.read_text(encoding="utf-8")), encoding="utf-8")
    done = subprocess.run([str(binary), "sync", "--root", str(root), "--no-fetch"],
                          capture_output=True, text=True)
    if done.returncode != 0 or not json.loads(done.stdout)["ok"]:
        raise Failed("sync exited %d: %s%s" % (done.returncode, done.stdout, done.stderr))


def measure(binary, root, name, strategy):
    """One question by one strategy, in a session of its own."""
    question = QUESTIONS[name]
    reader = Reader(question["answer"])
    with Session(binary, root) as session:
        STRATEGIES[strategy](session, reader, question["query"])
    return row(name, strategy, reader.answers(), reader.was_served(question["served"]),
               session.tools_bytes, session.calls)


def row(name, strategy, answers, served, tools_bytes, calls):
    sent = sum(c["argument_bytes"] for c in calls)
    returned = sum(c["returned_bytes"] for c in calls)
    return {
        "question": name, "strategy": strategy,
        "answers": [{"answer": a, "source": s} for a, s in answers],
        "served_the_line_that_settles_it": served,
        "requests": {"tools/list": 1, "search": sum(c["tool"] == "search" for c in calls),
                     "read": sum(c["tool"] == "read" for c in calls)},
        "bytes": {"tools/list": tools_bytes, "arguments": sent, "returned": returned,
                  "total": tools_bytes + sent + returned},
        "calls": calls,
    }


def measure_all(binary, root):
    return [measure(binary, root, name, strategy) for name in QUESTIONS for strategy in STRATEGIES]


def problems(rows):
    """What is wrong with the answers of `rows`: empty when every one is the expected one."""
    out = []
    for r in rows:
        want = QUESTIONS[r["question"]]["expected"]
        if found(r) != want:
            out.append("%s, %s: expected %s, got %s" % (r["question"], r["strategy"], want, found(r)))
        if not r["served_the_line_that_settles_it"]:
            out.append("%s, %s: never served %r" % (
                r["question"], r["strategy"], QUESTIONS[r["question"]]["served"]))
    return out


def found(r):
    return [(a["answer"], a["source"]) for a in r["answers"]]


def without_current(text):
    """The control for a decision that disappears: only the superseded one is left."""
    kept = [line for line in text.splitlines(True) if not line.startswith(CURRENT)]
    if len(kept) != len(text.splitlines()) - 1:
        raise Failed("the fixture does not hold the current decision once")
    return "".join(kept)


def with_audit_answer(text):
    """The control for "no answer": the memory holds one after all."""
    head, marker, tail = text.partition("\n## Relations\n")
    if not marker:
        raise Failed("the fixture's handoff note has no relations")
    return head + AUDIT + marker + tail


def control(binary, root, name, edit, want):
    """On the edited root every strategy must give the answers `want`."""
    prepare(binary, root, edit)
    for strategy in STRATEGIES:
        got = found(measure(binary, root, name, strategy))
        if got != want:
            raise Failed("control: %s, %s: expected %s, got %s" % (name, strategy, want, got))


# ---- the report ----

def fixture_sha256():
    digest = hashlib.sha256()
    for path in sorted(p for p in FIXTURE.rglob("*") if p.is_file()):
        data = path.read_bytes()
        digest.update(("%s\0%d\0" % (path.relative_to(FIXTURE).as_posix(), len(data))).encode())
        digest.update(data)
    return digest.hexdigest()


def estimate(count):
    return -(-count // BYTES_PER_TOKEN)


def make_report(binary, revision, rows):
    version = subprocess.run([str(binary), "--version"], capture_output=True, text=True, check=True)
    return {
        "binary": {"version": version.stdout.strip(), "sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
                   "revision_as_given": revision},
        "fixture_sha256": fixture_sha256(),
        "measured": rows,
        "measured_tokens": None,
        "estimated_tokens": {
            "method": "bytes / %d, rounded up; no tokenizer and no model was run" % BYTES_PER_TOKEN,
            "rows": [{"question": r["question"], "strategy": r["strategy"],
                      "tokens": {k: estimate(v) for k, v in r["bytes"].items()}} for r in rows],
        },
    }


def table(report):
    binary = report["binary"]
    lines = ["%s, sha256 %s" % (binary["version"], binary["sha256"]),
             "revision (as given, not checked): %s" % (binary["revision_as_given"] or "not given"),
             "fixture sha256 %s" % report["fixture_sha256"], "",
             "MEASURED: requests and bytes",
             "%-10s %-31s %5s %6s %5s %10s %9s %8s %6s" % (
                 "question", "strategy", "list", "search", "read", "tools/list", "arguments", "returned", "total")]
    for r in report["measured"]:
        q, b = r["requests"], r["bytes"]
        lines.append("%-10s %-31s %5d %6d %5d %10d %9d %8d %6d" % (
            r["question"], r["strategy"], q["tools/list"], q["search"], q["read"],
            b["tools/list"], b["arguments"], b["returned"], b["total"]))
    lines += ["", "ANSWERS"]
    for name, question in QUESTIONS.items():
        answer = ", ".join("%s (%s)" % x for x in question["expected"]) or "none in the memory"
        lines.append("%-10s %s %s; the same from every strategy" % (name, question["question"], answer))
    lines += ["", "MEASURED TOKENS: none, no model was run",
              "ESTIMATED TOKENS: " + report["estimated_tokens"]["method"],
              "%-10s %-31s %10s %9s %8s %6s" % (
                  "question", "strategy", "tools/list", "arguments", "returned", "total")]
    for r in report["estimated_tokens"]["rows"]:
        t = r["tokens"]
        lines.append("%-10s %-31s %10s %9s %8s %6s" % (
            r["question"], r["strategy"], *("~%d" % t[k] for k in ("tools/list", "arguments", "returned", "total"))))
    return "\n".join(lines)


def run(binary, work, revision=None):
    """The report, or Failed."""
    prepare(binary, work / "first")
    rows = measure_all(binary, work / "first")
    wrong = problems(rows)
    if wrong:
        raise Failed("\n".join(wrong))
    prepare(binary, work / "second")
    if measure_all(binary, work / "second") != rows:
        raise Failed("a second run on a new root gave other requests, bytes or answers")
    control(binary, work / "control-decision", "decision", without_current, WITHOUT_CURRENT)
    control(binary, work / "control-no-answer", "no-answer", with_audit_answer, WITH_AUDIT)
    return make_report(binary, revision, rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--binary", type=Path, default=HERE.parents[1] / "target/release/exograph")
    parser.add_argument("--revision", help="the commit the binary was built from, copied into the report")
    parser.add_argument("--out", type=Path, help="write the report here as JSON")
    args = parser.parse_args()
    if args.out:
        args.out.unlink(missing_ok=True)  # a run that fails must not leave an older report
    for name in list(os.environ):
        if name.startswith(("GIT_", "EXOGRAPH_")):
            del os.environ[name]
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(HOME=tmp, XDG_CONFIG_HOME=tmp, GIT_CONFIG_NOSYSTEM="1")
        try:
            report = run(args.binary.resolve(), Path(tmp).resolve(), args.revision)
        except (Failed, OSError, RuntimeError) as e:  # mcp.Server raises the last two
            sys.exit("FAIL\n%s" % e)
    if args.out:
        args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(table(report))
    print("\nPASS  Same answer and source from every strategy; a second run was identical; "
          "both controls changed the answer.")


if __name__ == "__main__":
    main()
