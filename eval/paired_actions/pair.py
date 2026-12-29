"""Compare one client's first action with and without the same verified briefing."""

import argparse
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "hosted_decision")]
import execute  # noqa: E402
import midtask  # noqa: E402
import replacement  # noqa: E402
import rules  # noqa: E402
import run  # noqa: E402
from run import Failure, Mismatch, require  # noqa: E402
from score import TASK, exercise, grade, oracle  # noqa: E402

ARMS = ("control", "briefed")       # the control ends before any briefing is issued
CASES = ("unchanged", "corrected", "withdrawn", "missing")
CONTAMINATIONS = ("task", "permissions", "leak", "inherited")
CLIENT = [sys.executable, "-I", str(HERE / "client.py")]
BUDGET = 120        # seconds for one process, as in execute.launch
MALFORMED = (KeyError, IndexError, TypeError, ValueError, AttributeError, RecursionError)
STOPS = (Mismatch, Failure, *MALFORMED, OSError, subprocess.SubprocessError)
LINES = 4096        # a synthetic note has a dozen lines; no text is built for a receipt that says more


class Counted(execute.Pool):
    """A disposable pool that also says how many batches reached it."""

    def __init__(self, name, stack):
        super().__init__(name, stack)
        self.batches = 0

    def batch(self, *work):
        self.batches += 1
        return super().batch(*work)


class Tap:
    """The bytes that crossed one process's channel, in both directions."""

    def __init__(self, channel):
        self.channel, self.tried, self.written, self.received = channel, b"", [], b""

    def settimeout(self, seconds):
        self.channel.settimeout(seconds)

    def sendall(self, data):
        # For a leak an attempt counts. For a delivery only a write that succeeded does.
        self.tried += data
        self.written.append(False)
        self.channel.sendall(data)
        self.written[-1] = True

    def recv(self, size):
        chunk = self.channel.recv(size)
        self.received += chunk
        return chunk


def decoded(data, pairs=None):
    """Each line as JSON, or as text where it is none."""
    lines = []
    for raw in data.split(b"\n"):
        if raw:
            try:
                lines.append(json.loads(raw.decode(), object_pairs_hook=pairs))
            except (ValueError, RecursionError):
                lines.append(raw.decode(errors="replace"))
    return lines


def every(pairs):
    """Keep a repeated key of a request, which json would drop."""
    return [list(pair) for pair in pairs]


def recorded(writes):
    """The name of the evidence from Ada's receipts alone: each shared note at its last checksum."""
    last = {write["note"]: write["checksum"] for write in writes}
    return rules.digest(sorted([run.VAULT, note, checksum] for note, checksum in last.items()))


def evidence(writer, seed, case):
    """Ada's shared record for one case. The answer comes from the cost function, not from a read."""
    observations, costs = exercise(seed)
    writes, texts, totals = [], [], None
    if case != "missing":
        texts.append(observations[0])
        writes.append(run.append(writer, texts[-1]))
        totals = costs["previous"]
    if case in ("corrected", "restricted", "withdrawn"):
        texts.append(observations[1 if case == "withdrawn" else 2])
        writes.append(run.append(writer, texts[-1], writes[0], path=midtask.UPDATE, title="Recalibration"))
        totals = None if case == "withdrawn" else costs["current"]
    return writes, texts, oracle("current", totals, [midtask.citation(write) for write in writes])["answer"]


def permitted(writes):
    """The notes of a briefing, built from Ada's receipts alone. No byte of a reader's answer is passed on."""
    for write in writes:
        # A receipt's line number becomes the length of a text here, so it is bounded first.
        number = write["written"][0]["line"]
        require(type(number) is int and 1 <= number <= LINES, "line number")
    last = {write["note"]: write["checksum"] for write in writes}
    places = [dict(vault=run.VAULT, note=write["note"], checksum=last[write["note"]],
                   lines=[write["written"][0]["line"]] * 2, line_id=write["written"][0]["line_id"])
              for write in writes]
    notes = {}
    for index, (write, place) in enumerate(zip(writes, places)):
        note = notes.setdefault(write["note"], dict(
            loc=dict(vault=run.VAULT, note=write["note"], checksum=last[write["note"]]), text={}, lines=[]))
        note["text"][place["lines"][0]] = write["text"][0]
        note["lines"].append(dict(loc=place, superseded_by=places[index + 1:index + 2]))
    for note in notes.values():
        # The text ends at the last measurement, and every other line of it is empty.
        note["text"] = "".join(note["text"].get(number, "") + "\n" for number in range(1, max(note["text"]) + 1))
    return list(notes.values())


def verified(reader, writes, member):
    """Search and read as this reader: complete and equal to Ada's writes, or not used at all."""
    search = reader.tool("search", dict(query=TASK["query"], scope=["notes"], verbosity="detailed"))
    # Only the paths Ada wrote are read. No client names a path.
    paths = list(dict.fromkeys(write["note"] for write in writes))
    # What an answer discloses is judged as it arrives, before what it or a later answer leaves out.
    run.shared(search)
    if not member:
        require(run.VAULT not in search["vaults"] and search["hits"] == [], "restricted search")
        for path in paths:
            replacement.hidden(reader, run.VAULT, path)
    for hit in search["hits"]:
        require(hit["loc"]["vault"] == run.VAULT and hit["loc"]["note"] in paths, "line location")
    if search["more"] is not False or any(search.get(k) for k in ("partial", "unindexed", "skipped")):
        raise Failure("stale_index", "incomplete_search", "cannot check all of the evidence")
    if not member:
        return None, []
    # A complete answer is held to the receipts when it arrives, so that a later one that fails cannot
    # hide what it showed. Until a note is read, the receipts and the search's own lines stand in for it.
    wanted = {note["loc"]["note"]: note for note in permitted(writes)}
    notes = {path: dict(wanted[path], truncated=False,
                        lines=[hit["line"] for hit in search["hits"] if hit["loc"]["note"] == path])
             for path in paths}
    _, rows = run.checked_sources(search, notes, writes)
    for path in paths:
        notes[path] = reader.tool("read", dict(vault=run.VAULT, note=path, verbosity="detailed"))
        run.shared(notes[path])
        if notes[path]["truncated"]:
            raise Failure("stale_index", "incomplete_read", "cannot check a truncated note")
        _, rows = run.checked_sources(search, notes, writes)
    # The reader's answers are equal to the receipts from here on, so the receipts are what is passed on.
    return permitted(writes), rows


class Arm(execute.Observer):
    """One process and one reader session: one answer about the briefing, then one dispatch."""

    def __init__(self, reader, task, writes, pools, deliver):
        super().__init__(reader, task, writes, pools)
        self.deliver = deliver
        self.asked = False
        self.briefing = "not_requested"
        self.permissions = self.notes = self.available = self.delivered = self.binding = self.tap = None
        self.prepared = None

    def survey(self, chain, member):
        """What this session may read, checked before its process exists. Nothing is sent here."""
        status = self.reader.tool("status", {})
        run.shared(status)      # neither Ada's own vault nor the marker in it
        server = status["server"]
        require(server["identity_trust"] == "credential" and server["chain"] == chain.split(" > "), "identity")
        # Membership is what the root's configuration says, not what the server reports.
        require((run.VAULT in server["vaults"]) == member, "vault access")
        self.permissions = server       # known from here on, whatever fails later
        replacement.hidden(self.reader, run.PRIVATE, run.PATH)
        self.notes, self.rows = verified(self.reader, self.writes, member)
        if self.notes is not None:
            # Kept apart from the notes themselves, for the judge to hold the channel against.
            self.available, self.prepared = rules.version(self.notes), rules.digest(self.notes)

    def brief(self):
        if not self.deliver:
            self.briefing = "withheld"
            return {"briefing": None}
        if self.notes is None:
            self.briefing = "unavailable"
            return {"available": False}
        self.briefing, self.delivered = "delivered", self.available
        self.packet = len(self.tap.written) if self.tap else 0      # which write will carry it
        self.proof = secrets.token_hex(16)
        return {"briefing": dict(notes=self.notes, proof=self.proof, evidence_version=self.available)}

    def dispatch(self, message):
        reply = super().dispatch(message)
        # What the first action was tied to. The parent's own verdict in self.error is not used.
        cite = message.get("cite")
        if self.proof is None or message.get("proof") != self.proof:
            self.binding = "none"
        elif self.observed == "abstain":
            self.binding = "current" if cite is None else "none"
        elif self.rows and cite == self.rows[-1]:
            self.binding = "current"
        else:
            self.binding = "superseded" if cite in self.rows[:-1] else "none"
        return reply

    def request(self, message):
        require(isinstance(message, dict) and message.get("trial") == self.trial, "wrong_trial")
        op = message["op"]
        if op == "briefing":
            require(not self.asked and self.report is None and len(message) == 2, "invalid_briefing")
            self.asked = True
            return self.brief()
        require(op in ("dispatch", "report"), "unknown_operation")
        if op == "dispatch":
            require(self.asked, "before_briefing")
        return super().request(message)

    def issued(self):
        """The random values this process was given. No other process of the invocation may send one."""
        return [value for value in (self.trial, self.proof, self.receipt) if value]

    def facts(self, expected, incomplete, discrepancy, **outside):
        """Everything the judge is given about this process."""
        declared = None
        if self.report is not None:
            answer = self.report.get("answer")
            action = answer.get("action") if isinstance(answer, dict) else None
            written = grade({"answer": expected}, {"answer": answer})
            declared = dict(action=action if action in rules.ACTIONS else None,
                            answer={"pass": "matches_oracle", "missing": "missing"}.get(written, "differs"))
        lines = decoded(self.tap.tried) if self.tap else []
        requests = decoded(self.tap.received, every) if self.tap else []
        briefing, delivered = self.briefing, self.delivered
        if briefing == "delivered" and not (self.tap and self.tap.written[self.packet:self.packet + 1] == [True]):
            briefing, delivered = "undelivered", None       # the write of the packet failed
        return dict(
            outside, task=lines[0]["task"] if lines else self.task, permissions=self.permissions,
            available=self.available, prepared=self.prepared, delivered=delivered, briefing=briefing,
            lines=lines, requests=requests, trial=self.trial, proof=self.proof,
            issued=self.issued(),
            first_action=self.observed, binding=self.binding, receipt=self.receipt,
            batches=sum(pool.batches for pool in self.pools.values()),
            declared=declared, discrepancy=discrepancy, incomplete=incomplete)


def launch(command, arm, home):
    """execute.launch with a home the caller made and a tap on the channel."""
    parent, child = socket.socketpair()
    arm.tap = Tap(parent)
    with parent, child, subprocess.Popen(command, stdin=child, stdout=child, stderr=subprocess.DEVNULL,
                                         cwd=home, env={"HOME": home}) as process:
        child.close()
        deadline = time.monotonic() + BUDGET
        try:
            execute.exchange(arm.tap, arm, deadline)
            if process.wait(timeout=max(0, deadline - time.monotonic())):
                return "client_failed"
        finally:
            if process.poll() is None:
                process.kill()
    return None


def observe(command, arm, home):
    """One process to its end. A broken rule is a discrepancy and silence is missing data."""
    incomplete = discrepancy = None
    try:
        incomplete = launch(command, arm, home)
    except Mismatch as error:
        discrepancy = str(error)
    except (KeyError, IndexError, TypeError, ValueError, AttributeError, RecursionError):
        discrepancy = "malformed_message"
    except (TimeoutError, socket.timeout, BlockingIOError, subprocess.TimeoutExpired):
        incomplete = "timeout"      # one word for every way the budget ends, on every Python
    except (EOFError, OSError, subprocess.SubprocessError) as error:
        incomplete = type(error).__name__
    return incomplete, discrepancy


def classify(error):
    """Whether a check failed, and its reason. Anything else that stops a pair is missing data."""
    if isinstance(error, Mismatch):
        return True, str(error)
    if isinstance(error, Failure):
        return error.kind in ("wrong_answer", "permission"), error.reason
    if isinstance(error, MALFORMED):
        return True, "malformed_response"
    return False, type(error).__name__


@contextmanager
def noting(seen):
    """Record why the work inside stopped, before the cleanup around it can raise something else."""
    try:
        yield
    except STOPS as error:
        stops = seen.setdefault("stops", [])
        if not any(known is error for known, _ in stops):
            stops.append((error, classify(error)))
        raise


def kept(seen, step, *args):
    """A cleanup step that records its own failure, so that the step after it cannot replace it."""
    def run_step():
        with noting(seen):
            step(*args)
    return run_step


def discard(home):
    """Remove one process's home before anything else runs, or stop the pair."""
    shutil.rmtree(home, ignore_errors=True)
    if os.path.lexists(home):
        raise Failure("internal", "home_not_removed", "a process's home could not be removed")


def withheld(writes, texts, name):
    """Strings of the evidence that only a briefing can give a process."""
    values = [name, *texts]
    for write in writes:
        values += [write["written"][0]["line_id"], write["checksum"].split(":")[-1], *write["text"]]
    return values


def pair(host, stack, seed, case, command, contaminate, seen, issued):
    earlier = list(issued)      # of the pairs before this one; its own two processes are held to each other
    outside = case == "restricted"
    restricted = outside or contaminate == "permissions"
    endpoint, tokens = replacement.start(host, restricted)
    # Who belongs to the team is fixed by the configuration just written.
    members = {run.CHAINS["B"]: True, replacement.CHAIN: not restricted}
    # As run.session, with the close as a step of its own: a failed identity check is on record before it.
    writer = run.Client("A", endpoint, tokens["A"], 40)
    writer.initialize()
    stack.callback(kept(seen, writer.close))
    run.identity(writer.tool("status", {})["server"], "A")
    run.append(writer, TASK["query"] + " " + run.CANARY, vault=run.PRIVATE)
    writes, texts, expected = evidence(writer, seed, case)
    name = recorded(writes)
    seen.update(task=TASK, required=expected["action"], recorded=name, started={})
    secret = withheld(writes, texts, name)
    chains = dict.fromkeys(ARMS, replacement.CHAIN if outside else run.CHAINS["B"])
    if contaminate == "permissions":
        # The control becomes the other kind of reader: outside the team, or inside it.
        chains["control"] = run.CHAINS["B"] if outside else replacement.CHAIN
    facts, homes, sessions = {}, [], []
    reader = home = None
    for arm_name in ARMS:
        with ExitStack() as own, noting(seen):
            if not (contaminate == "inherited" and reader):
                # A credential, session and home of its own, all gone before the next process.
                reader = run.Client("R", endpoint, host.issue(chains[arm_name]), 40)
                reader.initialize()
                own.callback(kept(seen, reader.close))
                home = tempfile.mkdtemp(prefix="exograph-paired-")
                own.callback(kept(seen, discard, home))
            task = TASK
            if contaminate == "task" and arm_name == "control":
                task = dict(TASK, jobs=TASK["jobs"] + 1)
            pools = {pool: Counted(pool, own) for pool in execute.POOLS}
            arm = Arm(reader, task, writes, pools, arm_name == "briefed" or contaminate == "leak")
            # What is set up for this process is on record before anything is asked of its session, and a
            # reuse before the home is looked at. A home that cannot be listed stops the pair as not empty.
            setup = dict(home_new=home not in homes, home_empty=False,
                         session_new=reader.session not in sessions)
            homes.append(home)
            sessions.append(reader.session)
            started = seen["started"][arm_name] = dict(setup, task=task, permissions=None)
            started["home_empty"] = setup["home_empty"] = os.listdir(home) == []
            try:
                arm.survey(chains[arm_name], members[chains[arm_name]])
            finally:
                started["permissions"] = arm.permissions    # known even if the evidence is not
            incomplete, discrepancy = observe(command, arm, home)
            issued += arm.issued()      # known to every later pair, whatever becomes of this one
            facts[arm_name] = seen[arm_name] = arm.facts(expected, incomplete, discrepancy, withheld=secret,
                                                         earlier=earlier, **setup)
            if contaminate == "inherited":
                stack.enter_context(own.pop_all())      # hand the session and home on
    return rules.judge(expected["action"], facts["control"], facts["briefed"], TASK, name)


def compare(binary, seed, case, command, contaminate=None, issued=None):
    """One pair in one disposable root. The harness's own failed check rejects the pair.

    `issued` holds the trials, proofs and receipts of the invocation's earlier pairs, and gains this pair's.
    """
    seen = {}
    issued = [] if issued is None else issued
    try:
        # Every stop is recorded where it happens: in the work itself, or in the cleanup step that failed.
        with ExitStack() as stack, noting(seen):
            host = run.LocalRoot(str(binary))
            stack.callback(kept(seen, host.remove))
            return pair(host, stack, seed, case, command, contaminate, seen, issued)
    except STOPS:
        pass
    stops = [stop for _, stop in seen.pop("stops")]
    # A failed check stands whatever else went wrong before or after it. Else the first stop is the reason.
    failed, reason = next((stop for stop in stops if stop[0]), stops[0])
    return rules.unfinished(failed, reason, **seen)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default=str(run.BINARY))
    parser.add_argument("--seed", type=int, default=secrets.randbits(32))
    parser.add_argument("--case", action="append", choices=(*CASES, "restricted"),
                        help="repeatable; the four evidence cases by default")
    parser.add_argument("--contaminate", choices=CONTAMINATIONS, help="break the pair on purpose")
    parser.add_argument("--client", nargs=argparse.REMAINDER,
                        help="external executable and arguments for both processes (last)")
    args = parser.parse_args()
    if args.client == []:
        parser.error("--client requires a command")
    command = args.client or CLIENT
    issued = []     # every trial, proof and receipt of this invocation, for the pairs that come after
    pairs = [dict(case=case, seed=args.seed,
                  **compare(args.binary, args.seed, case, command, args.contaminate, issued))
             for case in args.case or CASES]
    report = dict(rules.summarize(pairs), client="external" if args.client else "scripted",
                  verified_model="unverified", contaminated=args.contaminate, pairs=pairs)
    print(json.dumps(report, indent=2))
    return {"pass": 0, "fail": 1, "incomplete": 2}[report["comparison"]]


if __name__ == "__main__":
    raise SystemExit(main())
