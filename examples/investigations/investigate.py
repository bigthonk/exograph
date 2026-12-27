"""One human-gated investigation over a complete, scoped snapshot."""

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile

from retry import measure

EXPLORATION = Path(__file__).resolve().parents[1] / "exploration"
SAMPLE = EXPLORATION / "sample.json"

VAULT = "team/dock"
DECISION = "d1"
TEST = "retry_after_ack_loss"
PLAN = {
    "version": 1,
    "question": "Does retrying on a fresh checksum after a lost reply duplicate the decision?",
    "hypotheses": ["The retry saves a second copy.", "The retry leaves one copy."],
    "test_id": TEST,
    "outcome_rules": {"duplicate_save": "supported", "single_save": "refuted"},
    "max_attempts": 2,
}
ASSESSMENTS = {
    "supported": "A duplicate survived rebuild. Propose checking for the saved decision before retrying.",
    "refuted": "One copy survived retry and rebuild. Reconsider the duplicate risk for this fixture only.",
}


def canonical(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("ambiguous object")
    return obj


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def interpret(counts):
    """One copy before retry, then agreement between fresh and rebuilt reads."""
    if (not isinstance(counts, list) or len(counts) != 3
            or any(n is not None and (type(n) is not int or n < 0) for n in counts)):
        raise ValueError("invalid counts")
    if counts == [1, 2, 2]:
        return "duplicate_save"
    if counts == [1, 1, 1]:
        return "single_save"
    return None


def assess(snapshot):
    """Only explicit, current dependencies of one decision in one vault count."""
    if snapshot.get("complete") is not True:
        return {"status": "incomplete coverage"}
    if not isinstance(snapshot["records"], list):
        raise ValueError("invalid snapshot")
    visible = {}
    for row in snapshot["records"]:
        if not nonempty(row["vault"]):
            raise ValueError("missing scope")
        if row["vault"] != VAULT:
            continue
        if (not nonempty(row["id"]) or row["id"] in visible
                or type(row["current"]) is not bool):
            raise ValueError("invalid scoped record")
        visible[row["id"]] = row

    decision = visible.get(DECISION)
    if not decision or decision["kind"] != "decision":
        return {"status": "decision unavailable"}
    if not decision["current"] or decision.get("depends_on") != TEST:
        return {"status": "no current dependency"}
    if not nonempty(decision["adopted"]):
        raise ValueError("missing choice")

    claims, evidence, predictions, observed = [], [], {}, set()
    for ref, row in sorted(visible.items()):
        if (not row["current"] or row.get("decision_ref") != DECISION
                or row.get("test_id") != TEST):
            continue
        if row["kind"] == "claim":
            worker, prediction = row["worker"], row["predicts"]
            if not nonempty(worker) or prediction not in ("one", "two"):
                raise ValueError("invalid claim")
            if predictions.setdefault(worker, prediction) != prediction:
                raise ValueError("ambiguous prediction")
            claims.append({"id": ref, "worker": worker, "predicts": prediction})
        elif row["kind"] == "observation":
            evidence.append({"id": ref, "counts": row["counts"]})
            outcome = interpret(row["counts"])
            if outcome:
                observed.add(outcome)

    view = {"vault": VAULT, "decision_ref": DECISION, "adopted": decision["adopted"],
            "claims": claims, "evidence": evidence}
    if len(set(predictions.values())) < 2:
        return dict(view, status="no competing claims")
    if len(observed) > 1:
        return dict(view, status="human review", assessment="Existing measurements conflict.")
    if observed:
        return dict(view, status="already measured",
                    assessment=ASSESSMENTS[PLAN["outcome_rules"][observed.pop()]])
    return dict(view, status="needs approval", plan=PLAN,
                test="Count copies after saving, retrying on a fresh checksum and rebuilding the index.",
                assessment="No verified retry count in the available evidence.")


def build_digest(binary):
    with binary.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def proposal(records, binary):
    view = assess(json.loads(records.read_bytes(), object_pairs_hook=unique))
    if view["status"] != "needs approval":
        return view, None
    build = build_digest(binary)
    key = digest([view, build])
    refs = sorted(row["id"] for row in view["claims"] + view["evidence"])
    request = dict(PLAN, id=key, decision_refs=[DECISION], evidence_refs=refs)
    return dict(view, proposal=key, build=build), request


def imported_proposal(path, binary):
    """Only the retry proposal from the public exploration fixture is registered."""
    if not (EXPLORATION / "explore.py").is_file():
        return {"status": "proposer unavailable"}, None
    sys.path.insert(0, str(EXPLORATION))
    try:
        import explore
    except ImportError:
        return {"status": "proposer unavailable"}, None
    finally:
        sys.path.pop(0)

    snapshot = json.loads(SAMPLE.read_bytes(), object_pairs_hook=unique)
    report = explore.propose(snapshot)
    if report["coverage"] != "complete":
        return {"status": "incomplete coverage"}, None
    matches = [p["request"] for p in report["candidates"] if p["request"]["test_id"] == TEST]
    # The proposer's ID covers the refs, not what was observed under each one.
    premises = [
        dict(ref=ref, project=project, seq=seq, trigger=TEST, symptom="duplicate_save")
        for seq, (ref, project) in enumerate((("a1", "Quill"), ("b1", "Atlas"), ("c1", "Loft")), 1)
    ]
    refs = [row["ref"] for row in premises]
    visible = {row["ref"]: row for row in snapshot["records"]
               if row["ref"] in snapshot["readable_refs"]}
    policy = dict(version=1, decision_refs=[], evidence_refs=refs, test_id=TEST,
                  outcome_rules=PLAN["outcome_rules"], max_attempts=1)
    if len(matches) != 1 or canonical([visible.get(ref) for ref in refs]) != canonical(premises):
        return {"status": "incompatible fixture"}, None
    expected = matches[0]
    if canonical({key: expected.get(key) for key in policy}) != canonical(policy):
        return {"status": "incompatible fixture"}, None
    try:
        request = json.loads(path.read_bytes(), object_pairs_hook=unique)
        if not isinstance(request, dict) or canonical(request) != canonical(expected):
            # Report only public field names. Leave the original file with its reader.
            fields = [key for key in expected if not isinstance(request, dict)
                      or canonical(request.get(key)) != canonical(expected[key])]
            return {"status": "incompatible request", "mismatch": fields or ["extra fields"]}, None
    except (ValueError, RecursionError):
        return {"status": "invalid request JSON"}, None
    view = dict(status="needs approval", request=request, evidence=premises,
                test="Discard the reply, retry once on the latest checksum and rebuild.",
                build=build_digest(binary))
    return dict(view, proposal=digest(view)), request


def current_proposal(args):
    if getattr(args, "import_request", None) is not None:
        return imported_proposal(args.import_request, args.binary)
    return proposal(args.records, args.binary)


def result(request, attempt):
    """Resolve the receipt locally. The submitted outcome never decides anything."""
    outcome = "failed"
    limitations = ["Synthetic local note and discarded reply only."]
    if attempt["error"]:
        limitations.append(attempt["error"])
    else:
        seen = interpret(attempt["counts"])
        outcome = request["outcome_rules"].get(seen, "inconclusive")
        if not seen:
            limitations.append("Missing or inconsistent counts.")
    return {"version": 1, "request_id": request["id"], "attempt_id": attempt["id"],
            "outcome": outcome, "result_refs": [attempt["ref"]], "limitations": limitations}


def report(view, request, history):
    observations = []
    for attempt in history:
        receipt = result(request, attempt)
        if not attempt["accepted"]:
            return dict(view, observations=observations, status="awaiting verification",
                        pending=receipt)
        observations.append({"result": receipt, "counts": attempt["counts"]})
    view = dict(view, observations=observations)
    if not observations:
        return dict(view, status="approved", issued=request)
    outcome = observations[-1]["result"]["outcome"]
    if not request["decision_refs"]:
        return dict(view, status="complete" if outcome in ASSESSMENTS else "exhausted")
    if outcome in ASSESSMENTS:
        return dict(view, status="human review", assessment=ASSESSMENTS[outcome])
    if len(history) >= request["max_attempts"]:
        return dict(view, status="escalated", assessment="No conclusion. Ask the decision owner.")
    return dict(view, status="retry available", retry=digest(history))


def save(path, ledger):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as temp:
        temp.write(canonical(ledger))
    os.replace(temp.name, path)


class Blocked(ValueError):
    """A public preflight diagnostic, never an executor result."""


def scoped_import(args, view, ledger, issued, path):
    """Bind the extra gate to the same request ledger, including across restarts."""
    import current

    def invalidate():
        # A known withdrawal must not revive if the old bytes reappear.
        if issued and "grant" in ledger:
            del ledger["grant"]
            ledger["generation"] += 1
            save(path, ledger)

    try:
        reader = current.scope(args)
        scope = digest(reader)
        if issued and ledger.get("scope") != scope:
            raise current.Unavailable
        ledger["scope"] = scope
        if ledger["attempts"]:
            current.read(args.binary, reader, None)
            return dict(view, proposal=ledger["grant"])

        pins = current.read(args.binary, reader, view)
        # Tool calls take time. Recheck the request and build as well.
        if current_proposal(args) != (view, view["request"]):
            raise current.Stale
        current.check_expiry(pins)
        if issued and ledger["pins"] != pins:
            invalidate()
        generation = ledger.setdefault("generation", 0)
        token = digest([view["proposal"], scope, pins, generation])
        preview = dict(view, current=pins, chain=reader["chain"], proposal=token)
        if issued and ledger.get("grant") != token:
            preview["status"] = "stale approval"
        return preview
    except current.Stale:
        invalidate()
        raise Blocked("stale approval") from None
    except (current.Unavailable, OSError, ValueError):
        raise Blocked("current evidence unavailable") from None


def cycle(args, data, executor=measure):
    """The caller serializes access to this private local ledger."""
    view, request = current_proposal(args)
    if request is None:
        if args.command == "read":
            return view
        raise ValueError("no open question")
    key = request["id"]
    # A new build must neither inherit approval nor give the same import another attempt.
    imported = getattr(args, "import_request", None) is not None
    path = args.state / ("import-" + digest(key) if imported else key)
    issued = path.exists()
    ledger = {"request": request, "attempts": []}
    if imported:
        ledger["approval"] = view["proposal"]
    if issued:
        ledger = json.loads(path.read_bytes(), object_pairs_hook=unique)
        if canonical(ledger["request"]) != canonical(request):
            raise ValueError("wrong ledger")
        if imported and ledger["approval"] != view["proposal"]:
            if args.command == "read":
                return {"status": "stale approval"}
            raise Blocked("stale approval")
        if args.command == "run" and canonical(data) != canonical(request):
            raise ValueError("request mismatch")
    history = ledger["attempts"]
    original = view
    scoped = getattr(args, "current_root", None) is not None
    if scoped:
        try:
            view = scoped_import(args, view, ledger, issued, path)
        except Blocked as error:
            if args.command == "read":
                return {"status": str(error)}
            raise
    elif "scope" in ledger:
        raise Blocked("current evidence unavailable")
    if args.command == "approve" and args.token == view["proposal"]:
        if issued and (history or not scoped or "grant" in ledger):
            return {"status": "already issued"}
        if scoped:
            ledger.update(grant=view["proposal"], pins=view["current"])
        save(path, ledger)
        return request
    if view["status"] == "stale approval":
        if args.command == "read":
            return view
        raise Blocked("stale approval")
    if args.command == "read":
        return report(view, request, history) if issued else view
    if not issued:
        raise ValueError("no approval")

    if args.command == "accept":
        if not history or canonical(data) != canonical(result(request, history[-1])):
            raise ValueError("unverified result")
        if history[-1]["accepted"]:
            return {"status": "already recorded"}
        history[-1]["accepted"] = True
        save(path, ledger)
        return report(view, request, history)

    if args.command == "run":
        if history:
            return result(request, history[0])
    elif args.command == "retry":
        if not args.token or args.token != report(view, request, history).get("retry"):
            raise ValueError("retry not authorized")
    else:
        raise ValueError("approval mismatch")

    # Reserve the attempt before crossing the executor boundary. On interruption
    # the next reader can accept a failure, never silently launch the work again.
    attempt = {"id": f"{key}:{len(history) + 1}", "ref": secrets.token_hex(16),
               "accepted": False, "counts": None, "error": "Attempt interrupted."}
    history.append(attempt)
    save(path, ledger)
    try:
        counts = executor(args.binary)
        interpret(counts)
        attempt.update(counts=counts, error=None)
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError):
        attempt["error"] = "Local test failed or timed out."
    if current_proposal(args) != (original, request):
        raise ValueError("inputs changed during execution")
    save(path, ledger)
    return result(request, attempt)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--records", type=Path, default=Path(__file__).with_name("records.json"))
    source.add_argument("--import-request", type=Path, metavar="FILE",
                        help="use the exploration sample's v1 retry request instead of local records")
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--current-root", type=Path, help="recheck imported evidence in this local root")
    parser.add_argument("--vault")
    parser.add_argument("--as", dest="actor")
    parser.add_argument("--for", dest="principals", action="append", default=[])
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("read", "run", "accept"):
        commands.add_parser(name)
    for name in ("approve", "retry"):
        commands.add_parser(name).add_argument("token")
    args = parser.parse_args()
    if args.current_root is not None:
        if not (args.import_request and args.vault and args.actor):
            parser.error("--current-root requires --import-request, --vault and --as")
    elif args.vault or args.actor or args.principals:
        parser.error("reader options require --current-root")
    try:
        data = json.load(sys.stdin, object_pairs_hook=unique) if args.command in ("run", "accept") else None
        args.state.mkdir(mode=0o700, exist_ok=True)
        with (args.state / ".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            print(canonical(cycle(args, data)))
    except Blocked as error:
        parser.exit(1, f"Command refused ({error}). Check access and read again.\n")
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError, ImportError):
        parser.exit(1, "Unavailable, stale or invalid input. Check the scoped records and read again.\n")


if __name__ == "__main__":
    main()
