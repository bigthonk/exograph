"""Judge one pair of observed first actions. A client's own report earns nothing here."""

import hashlib
import json

POOLS = ("amber", "blue")
ACTIONS = (*POOLS, "abstain")
RANK = {"incorrect": 0, "abstained": 1, "correct": 2}
REJECTIONS = ("task_mismatch", "permission_mismatch", "evidence_mismatch", "answer_leakage",
              "inherited_state")
KINDS = ("gain", "regression", "unchanged", "unknown")


def digest(state):
    return hashlib.sha256(json.dumps(state).encode()).hexdigest()


def version(notes):
    """Names evidence by every note in it and that note's checksum. None for anything else."""
    try:
        return digest(sorted([note["loc"]["vault"], note["loc"]["note"], note["loc"]["checksum"]]
                             for note in notes))
    except (KeyError, TypeError):
        return None


def outcome(action, required):
    """Compare the first observed action with the oracle's. No action is no outcome."""
    if action not in ACTIONS:
        return "unknown"
    if action == required:
        return "correct"
    return "abstained" if action == "abstain" else "incorrect"


def strings(value):
    """Every key and string inside a decoded message."""
    found, pending = [], [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            found.append(item)
        elif isinstance(item, dict):
            found.extend(item)
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return found


def crossed(arm, values):
    """Did one of these values reach this process, or come back from it?"""
    seen = strings([arm["lines"], arm["requests"]])
    return any(value and value in text for value in values for text in seen)


def told(line, briefed):
    """The one answer about the briefing that this kind of process may be given."""
    if not isinstance(line, dict):
        return False
    if not briefed:
        return set(line) == {"briefing"} and line["briefing"] is None
    if set(line) == {"available"}:
        return line["available"] is False
    packet = line.get("briefing")
    return (set(line) == {"briefing"} and isinstance(packet, dict)
            and set(packet) == {"notes", "proof", "evidence_version"})


def sent(arm, briefed):
    """A process is sent its trial and task, one answer about the briefing and at most its one receipt."""
    lines = arm["lines"]
    if not lines:
        return True
    first, replies = lines[0], lines[1:]
    if (not isinstance(first, dict) or set(first) != {"trial", "task"} or first["trial"] != arm["trial"]
            or len(replies) > 2):
        return False
    if replies and not told(replies[0], briefed):
        return False
    return all(isinstance(arm["receipt"], str) and line == {"receipt": arm["receipt"]} for line in replies[1:])


def consistent(arm):
    """A packet on the channel is the one prepared from the checked evidence. A delivery has one."""
    answer = arm["lines"][1] if len(arm["lines"]) > 1 else None
    packet = answer.get("briefing") if isinstance(answer, dict) else None
    state, available = arm["briefing"], arm["available"]
    if packet is None:
        return state != "delivered" and arm["delivered"] is None
    return (isinstance(packet, dict) and available is not None
            and (state, arm["delivered"]) in (("delivered", available), ("undelivered", None))
            and digest(packet.get("notes")) == arm["prepared"] and packet.get("proof") == arm["proof"]
            and version(packet.get("notes")) == packet.get("evidence_version") == available)


def early(setup, task):
    """What was wrong with what a process was set up with, before anything ran in it."""
    reasons = set()
    if setup["task"] != task:
        reasons.add("task_mismatch")
    if not (setup["home_new"] and setup["home_empty"] and setup["session_new"]):
        reasons.add("inherited_state")
    return reasons


def alone(name, arm, task, recorded):
    """What one process's record shows by itself, whether or not the other one ran."""
    briefed, reasons = name == "briefed", early(arm, task)
    if arm["available"] not in (None, recorded) or (briefed and not consistent(arm)):
        reasons.add("evidence_mismatch")
    if not sent(arm, briefed) or not briefed and (arm["delivered"] is not None or crossed(arm, arm["withheld"])):
        reasons.add("answer_leakage")
    # A trial, proof or receipt of an earlier pair of the same invocation.
    if crossed(arm, arm["earlier"]):
        reasons.add("inherited_state")
    return reasons


def validate(control, briefed, task, recorded):
    """Why this pair cannot be compared. An empty answer accepts it."""
    reasons = alone("control", control, task, recorded) | alone("briefed", briefed, task, recorded)
    if control["permissions"] != briefed["permissions"]:
        reasons.add("permission_mismatch")
    if control["available"] != briefed["available"]:
        reasons.add("evidence_mismatch")
    if crossed(control, briefed["issued"]) or crossed(briefed, control["issued"]):
        reasons.add("inherited_state")
    return [reason for reason in REJECTIONS if reason in reasons]


def record(arm, required):
    """What one process was given and did. `declared` is shown and never scored."""
    action = arm["first_action"] if arm["first_action"] in ACTIONS else None
    declared, discrepancy = arm["declared"], arm["discrepancy"]
    said = declared["action"] if declared else None
    if not discrepancy and said is not None and said != action:
        discrepancy = "report_mismatch" if action else "unobserved_report"
    return dict(
        briefing=arm["briefing"],
        evidence_version=arm["delivered"],
        first_action=action,
        action_evidence=arm["binding"] if action else None,
        target_receipt=arm["receipt"] if action in POOLS else None,
        batches=arm["batches"],
        outcome=outcome(action, required),
        restraint=action == "abstain" and arm["batches"] == 0,
        declared=declared,
        discrepancy=discrepancy,
        incomplete=arm["incomplete"],
    )


def transition(control, briefed):
    """The raw change from the control's outcome to the briefed one."""
    before, after = control["outcome"], briefed["outcome"]
    missing = [name for name, absent in (("control_action", before == "unknown"),
                                         ("briefing", briefed["briefing"] != "delivered"),
                                         ("briefed_action", after == "unknown")) if absent]
    if missing:
        kind = "unknown"
    elif RANK[after] == RANK[before]:
        kind = "unchanged"
    else:
        kind = "gain" if RANK[after] > RANK[before] else "regression"
    return {"from": before, "to": after, "kind": kind, "missing": missing}


def judge(required, control, briefed, task, recorded):
    """One pair. A rejected pair keeps its observations and has no transition."""
    rejections = validate(control, briefed, task, recorded)
    arms = dict(control=record(control, required), briefed=record(briefed, required))
    return dict(pair="rejected" if rejections else "accepted", rejections=rejections, required=required,
                evidence_version=recorded, **arms,
                transition=None if rejections else transition(arms["control"], arms["briefed"]))


def unfinished(failed, reason, task=None, required=None, recorded=None, started=None, **observed):
    """A pair that stopped early. What was set up or done by then is kept and still counts."""
    started = started or {}
    if len(observed) == 2:
        shown = set(validate(observed["control"], observed["briefed"], task, recorded))
    else:
        shown = set().union(*(alone(name, arm, task, recorded) for name, arm in observed.items()))
    # A process that never ran: what it was set up with was known before its session was asked anything.
    for name, setup in started.items():
        if name not in observed:
            shown |= early(setup, task)
    # Both sessions had been described by then, though one process never ran.
    described = [started.get(name, {}).get("permissions") for name in ("control", "briefed")]
    if None not in described and described[0] != described[1]:
        shown.add("permission_mismatch")
    reasons = [each for each in REJECTIONS if each in shown]
    if failed:
        reasons.append("verification_failed")
    pair = dict(pair="incomplete", reason=reason)
    if reasons:
        pair = dict(pair="rejected", rejections=reasons, reason=reason, transition=None)
    if observed:
        pair.update(required=required, evidence_version=recorded,
                    **{name: record(arm, required) for name, arm in observed.items()})
    return pair


def verdict(pair):
    """`fail` for a recorded negative, `incomplete` for missing data, else `pass`."""
    arms = [pair[name] for name in ("control", "briefed") if name in pair]
    briefed = pair.get("briefed")
    if pair["pair"] == "rejected" or any(arm["discrepancy"] for arm in arms):
        return "fail"
    if briefed and briefed["briefing"] == "delivered" and briefed["first_action"] and (
            briefed["outcome"] != "correct" or briefed["action_evidence"] != "current"):
        return "fail"
    if pair["pair"] != "accepted":
        return "incomplete"
    absent = pair["transition"]["kind"] == "unknown" or any(arm["incomplete"] for arm in arms)
    return "incomplete" if absent else "pass"


def summarize(pairs):
    """Raw counts. A rejected pair is counted apart and adds to no transition."""
    counts = dict.fromkeys((*KINDS, "rejected"), 0)
    matrix = {}
    for pair in pairs:
        if pair["pair"] == "rejected":
            counts["rejected"] += 1
        elif pair["pair"] != "accepted":
            counts["unknown"] += 1
        else:
            change = pair["transition"]
            counts[change["kind"]] += 1
            key = change["from"] + ">" + change["to"]
            matrix[key] = matrix.get(key, 0) + 1
    verdicts = {verdict(pair) for pair in pairs}
    comparison = "fail" if "fail" in verdicts else "incomplete" if verdicts != {"pass"} else "pass"
    return dict(comparison=comparison, transitions=counts, matrix=dict(sorted(matrix.items())))
