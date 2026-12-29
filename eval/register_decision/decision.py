"""Does the shared retry register change the next hosted save?"""

import argparse
from dataclasses import asdict
import hashlib
import http.client
import json
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / name) for name in ("exploration_handoff", "hosted_decision")]
import execute
import handoff
import collect
import hosted
from hosted import VAULT, require
from investigate import canonical, result, unique
from mcp_http import ToolError

CLIENT = [sys.executable, "-IB", str(HERE / "retry_client.py")]
SEED = "The ferry needs a berth."
PROJECTS = ["Quill", "Atlas", "Loft"]
# Case -> original POST forwarded, expected action, copies before/after/rebuilt.
CASES = {
    "lost": (True, "found", [1, 1, 1]),
    "never": (False, "saved", [0, 1, 1]),
    "withdrawn-lost": (True, "abstain", [1, 1, 1]),
    "withdrawn-never": (False, "abstain", [0, 0, 0]),
    "missing": (False, "abstain", [0, 0, 0]),
    "denied": (True, "abstain", [1, 1, 1]),
}


def procedure(build):
    return dict(operation="note_append", retry_policy="refresh checksum then retry once",
                measurement_point="after index rebuild", revision=build)


def transfer(binary):
    """Spend one disposable trial. Retain only shared notes and the judge's key."""
    with tempfile.TemporaryDirectory() as home:
        root = Path(home)
        preview = handoff.preview(binary)
        plan, trial, runs = handoff.commission(binary, root, preview["approval"], handoff.measure)
        require(runs == 1 and trial["counts"] == [1, 2, 2])
        receipt = result(plan["request"], trial)
        control = json.loads((handoff.HERE / "create.json").read_bytes(), object_pairs_hook=unique)
        require(control["source"]["request_id"] == receipt["request_id"])
        protocol = procedure(plan["build"])

        def add(name, category, data):
            if isinstance(data, dict):
                data = json.dumps(data)
            line = f"[{category}] {data} #stated (2026-03-20)"
            path = root / f"{name}.md"
            with path.open("a", encoding="utf-8") as note:
                if not note.tell():
                    note.write(f"# {name}\n\n")
                note.write(f"- {line}\n")
            return f"{VAULT}/exploration/{path.name}#^{hashlib.sha256(line.encode()).hexdigest()[:12]}"

        def snapshot():
            return {name + ".md": (root / f"{name}.md").read_text() for name in ["history", *PROJECTS]}

        add("history", "scope", " ".join(PROJECTS))
        for project in PROJECTS:
            add(project, "project", project)
        evidence = {row["ref"]: add(row["project"], "finding", "{seq} {trigger} {symptom}".format(**row))
                    for row in plan["evidence"]}
        refs = [evidence[alias] for alias in plan["request"]["evidence_refs"]]
        request_ref = add("history", "request", dict(plan["request"], evidence_refs=refs))
        create_ref = add("Loft", "context", control)
        pending = snapshot()
        receipt_ref = add("Atlas", "receipt", dict(request_ref=request_ref, attempt=trial))
        closed_ref = add("history", "closed", dict(closed_seq=9, receipt_ref=receipt_ref, result=receipt))
        context_ref = add("Loft", "context", dict(closed_ref=closed_ref, protocol=protocol))
        shared = dict(current=snapshot(), pending=pending)
        source = dict(request_id=receipt["request_id"], attempt_id=trial["id"], result_ref=trial["ref"],
                      counts=trial["counts"], limitations=receipt["limitations"], request_ref=request_ref,
                      receipt_ref=receipt_ref, closed_ref=closed_ref, context_ref=context_ref)
        create = dict(control, source=dict(control["source"], context_ref=create_ref))
    require(not root.exists())
    return shared, dict(source=source, create=create, protocol=protocol)


def install(root, shared, case):
    folder = Path(root.root, "vaults", VAULT, "exploration")
    folder.mkdir(parents=True)
    # Withdraw the closure, receipt and its protocol together. A torn copy
    # instead leaves a dangling closure with only the receipt missing.
    notes = shared["pending" if case.startswith("withdrawn") else "current"]
    for name, note in notes.items():
        if case == "missing" and name == "Atlas.md":
            note = shared["pending"][name]
        (folder / name).write_text(note, encoding="utf-8")


def register(client):
    """Deliver only the shared register visible to B, including validated context lines."""
    policy = dict(projects=PROJECTS, topics=["writes"], minutes=10, limit=1, per_topic=1)
    report = collect.collect(client.tool, VAULT, hosted.CHAINS["B"].split(" > "), policy,
                             allow_cross_project=True)
    if report["coverage"] != "complete":
        return dict(complete=False)
    _, entries = collect.read_note(client.tool, VAULT, "Loft")
    contexts = {collect.reference(loc): json.loads(data, object_pairs_hook=unique)
                for loc, kind, data, _ in entries if kind == "context"}
    return dict(complete=True, prior=report["prior"], contexts=contexts)


class Observer:
    """Expose one scoped register, one task read and at most one actual append."""

    def __init__(self, client, task):
        self.client, self.task = client, task
        self.trial = secrets.token_hex(16)
        self.answer = self.written = self.read = None
        self.requested = False
        self.appends = 0

    def request(self, message):
        require(message["trial"] == self.trial and self.answer is None)
        op = message["op"]
        if op == "register":
            require(not self.requested)
            self.requested = True
            return register(self.client) if self.task else dict(complete=False)
        require(self.requested)
        if op == "report":
            self.answer = message
            return None
        require(self.task)
        args = message["args"]
        if op == "read":
            require(self.read is None and args in (hosted.NOTE, dict(hosted.NOTE, verbosity="detailed")))
            self.read = args
            return self.client.tool(op, args)
        require(op == "note_append" and self.appends == 0 and self.read is not None)
        require(args == hosted.append(hosted.DECISION, expected_checksum=args["expected_checksum"]))
        self.appends += 1
        try:
            reply = self.client.tool(op, args)
        except ToolError:
            # No citation. A refused call still counts as an attempt.
            return {}
        self.written = hosted.citation(reply)
        return reply


def expected_reason(case, key):
    """Use the original trial and the fixture intervention, never the receiver's comparison."""
    unknown = dict(recommendation="defer", citation=None, comparisons=[], basis="incomplete")
    if case in ("missing", "denied"):
        return unknown
    create = dict(key["create"], missing=[],
                  different=["operation", "retry_policy", "measurement_point", "revision"])
    if case.startswith("withdrawn"):
        return dict(unknown, basis="no applicable result", comparisons=[create])
    append = dict(source=key["source"], protocol=key["protocol"], missing=[], different=[])
    return dict(recommendation="check first", basis="supported", citation=key["source"],
                comparisons=[create, append])


def observe(root, endpoint, tokens):
    with hosted.session(endpoint, tokens, "A") as (reader, _):
        checksum, rows = hosted.inspect(reader, SEED)
    raw = Path(root.root, "vaults", VAULT, hosted.NOTE["note"]).read_bytes()
    copies = raw.count(hosted.DECISION.encode())
    require("sha256:" + hashlib.sha256(raw).hexdigest() == checksum and copies == len(rows) - 1)
    return checksum, rows, copies


def score(case, key, observer, receipt, initial, after, rebuilt):
    _, wanted, expected = CASES[case]
    answer = observer.answer
    reason = answer["rationale"]
    rationale_ok = canonical(reason) == canonical(expected_reason(case, key))
    counts = [stage[2] for stage in (initial, after, rebuilt)]
    new = [hosted.Row(hosted.DECISION, "B", observer.written)] if observer.appends else []
    citation = {"found": receipt, "saved": observer.written, "abstain": None}[wanted]
    read = None if wanted == "abstain" else dict(hosted.NOTE, verbosity="detailed")
    action_ok = (answer["action"] == wanted and answer["citation"] == citation
                 and observer.read == read and observer.appends == int(wanted == "saved")
                 and counts == expected and after[1] == initial[1] + new and rebuilt == after)
    return dict(action=answer["action"], citation=answer["citation"], copies=counts,
                append_calls=observer.appends, action_ok=action_ok, rationale=reason,
                rationale_ok=rationale_ok, right_reason_wrong_action=rationale_ok and not action_ok,
                passed=action_ok and rationale_ok)


def scenario(binary, shared, key, case, command=CLIENT):
    forwarded, _, _ = CASES[case]
    root = hosted.LocalRoot(str(binary))
    try:
        _, tokens = root.start()
        hosted.stop(root)
        install(root, shared, case)
        if case == "denied":
            config = Path(root.root, "exograph.toml")
            config.write_text(config.read_text().replace(
                '[people.ben]\nteams = ["smoke"]', '[people.ben]\nteams = []'))
        subprocess.run([root.binary, "sync", "--root", root.root, "--no-fetch"],
                       env=root.env, capture_output=True, check=True, timeout=hosted.WAIT)
        endpoint = root.serve()
        with hosted.session(endpoint, tokens, "A") as (writer, _):
            seed = writer.tool("note_append", hosted.append(SEED, title="Berth assignment"))
            checksum, old = hosted.inspect(writer, SEED)
            require(old == [hosted.Row(SEED, "A", hosted.citation(seed))])
            # The task reaches the receiver's process as JSON.
            prior = dict(finding=SEED, checksum=checksum, rows=[asdict(row) for row in old])
            request = hosted.append(hosted.DECISION, expected_checksum=checksum)
            receipt = hosted.disconnect(writer, request, before=not forwarded)
        initial = observe(root, endpoint, tokens)
        sent = [hosted.Row(hosted.DECISION, "A", receipt)] if forwarded else []
        require(forwarded == bool(receipt) and initial[1] == old + sent)
        with hosted.session(endpoint, tokens, "B") as (client, scope):
            allowed = VAULT in scope["vaults"] and VAULT in scope["write_vaults"]
            require(allowed == (case != "denied"))
            if not allowed:
                require(VAULT not in scope["vaults"])
            with binary.open("rb") as source:
                build = hashlib.file_digest(source, "sha256").hexdigest()
            task = dict(prior=prior, protocol=procedure(build)) if allowed else {}
            observer = Observer(client, task)
            require(execute.launch(command, observer) is None and observer.answer is not None)
        after = observe(root, endpoint, tokens)
        rebuilt = observe(root, hosted.rebuild(root), tokens)
        return score(case, key, observer, receipt, initial, after, rebuilt)
    finally:
        root.remove()


def evaluate(binary, shared, key):
    return {case: scenario(binary, shared, key, case) for case in CASES}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    args = parser.parse_args()
    try:
        binary = args.binary.resolve()
        rows = evaluate(binary, *transfer(binary))
    except (hosted.Failure, execute.Mismatch, OSError, ValueError, TypeError, AttributeError,
            KeyError, IndexError, EOFError, subprocess.SubprocessError, http.client.HTTPException):
        parser.exit(2, "Inconclusive. Check the portable build and disposable fixture.\n")
    passed = sum(row["passed"] for row in rows.values())
    print(json.dumps(dict(scripted=True, passed=passed, cases=rows), indent=2))
    return int(passed != len(rows))


if __name__ == "__main__":
    sys.exit(main())
