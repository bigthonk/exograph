"""Judge one pair of observed first actions. A client's own report earns nothing here."""

POOLS = ("amber", "blue")
ACTIONS = (*POOLS, "abstain")
RANK = {"incorrect": 0, "abstained": 1, "correct": 2}
REJECTIONS = ("task_mismatch", "permission_mismatch", "evidence_mismatch", "answer_leakage",
              "inherited_state")
KINDS = ("gain", "regression", "unchanged", "unknown")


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


def plain(lines, briefed):
    """A process is sent its task, one answer about the briefing and at most one receipt."""
    if not lines:
        return True
    first, replies = lines[0], lines[1:]
    if not isinstance(first, dict) or set(first) != {"trial", "task"} or len(replies) > 2:
        return False
    if replies and not told(replies[0], briefed):
        return False
    return all(isinstance(line, dict) and set(line) == {"receipt"} and isinstance(line["receipt"], str)
               for line in replies[1:])


def validate(control, briefed, task, version):
    """Why this pair cannot be compared. An empty answer accepts it."""
    reasons = set()
    if not control["task"] == briefed["task"] == task:
        reasons.add("task_mismatch")
    if control["permissions"] != briefed["permissions"]:
        reasons.add("permission_mismatch")
    available = {control["available"], briefed["available"]}
    if len(available) != 1 or not available <= {None, version}:
        reasons.add("evidence_mismatch")
    if (control["delivered"] is not None or crossed(control, control["withheld"])
            or not plain(control["lines"], False) or not plain(briefed["lines"], True)):
        reasons.add("answer_leakage")
    for arm, other in ((control, briefed), (briefed, control)):
        if not (arm["home_new"] and arm["home_empty"] and arm["session_new"]) or crossed(arm, other["issued"]):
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


def judge(required, control, briefed, task, version):
    """One pair. A rejected pair keeps its observations and has no transition."""
    rejections = validate(control, briefed, task, version)
    arms = dict(control=record(control, required), briefed=record(briefed, required))
    return dict(pair="rejected" if rejections else "accepted", rejections=rejections, required=required,
                evidence_version=version, **arms,
                transition=None if rejections else transition(arms["control"], arms["briefed"]))


def verdict(pair):
    """`fail` for a recorded negative, `incomplete` for missing data, else `pass`."""
    if pair["pair"] != "accepted":
        return "fail" if pair["pair"] == "rejected" else "incomplete"
    briefed = pair["briefed"]
    if pair["control"]["discrepancy"] or briefed["discrepancy"]:
        return "fail"
    if briefed["briefing"] == "delivered" and briefed["first_action"] and (
            briefed["outcome"] != "correct" or briefed["action_evidence"] != "current"):
        return "fail"
    absent = pair["transition"]["kind"] == "unknown" or pair["control"]["incomplete"] or briefed["incomplete"]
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
