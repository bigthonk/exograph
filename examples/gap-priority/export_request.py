"""Translate a live reviewed proposal into the nine fields of investigation v1."""

from hashlib import sha256
import json


class Unsupported(ValueError):
    """Only fixed diagnostics may cross the reader boundary on failure."""


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def export(design, revisions):
    """Called only after both scoped reads agree. Never accept a saved report."""
    if design["status"] != "proposed":
        reasons = sorted(set(design.get("excluded", {}).values()))
        if "reason" in design:
            reasons.append(design["reason"])
        if design["status"] == "incomplete" and not reasons:
            reasons.append("check the review, current references and readable receipts")
        raise Unsupported(", ".join([design["status"], *reasons]))

    candidate = design["candidate"]
    trial = candidate["protocol"]
    causes = candidate["causes"]
    controls = trial["controls"]
    failed = sorted(trial["predict"]["yes"].keys() - controls.keys())
    for key, replacement in trial["replace"].items():
        cause = causes[key]
        if (cause["kind"] == "output"
                or cause["kind"] == "fixture" and replacement.startswith("output:")
                or any(len(cause["paths"][run]) != 1 for run in failed)):
            raise Unsupported("output or indirect substitution needs a producer protocol")

    # Keep the selected intervention and both bounds inside v1's procedure text.
    plan = dict(name=trial["name"], replace=trial["replace"], cost=trial["cost"],
                max_cost=design["budget"], failed=failed, controls=sorted(controls))
    question = "\n".join([candidate["question"], trial["instructions"], canonical(plan)])
    if len(question) > 1000:
        raise Unsupported("question and procedure exceed 1000 characters")

    hypotheses, rules = [], {}
    for answer, outcome in (("yes", "supported"), ("no", "refuted")):
        cause = causes[answer]
        prediction = trial["predict"][answer]
        observation = canonical(prediction)
        if len(observation) > 100:
            raise Unsupported("full prediction exceeds the 100-character outcome key limit")
        if observation in rules:
            raise Unsupported("identical predictions give ambiguous outcome rules")
        rules[observation] = outcome
        hypothesis = dict(answer=answer, cause=dict(kind=cause["kind"], name=cause["name"]),
                          predict=prediction)
        hypotheses.append(canonical(hypothesis))
    if any(len(h) > 1000 for h in hypotheses):
        raise Unsupported("hypothesis exceeds 1000 characters")

    def revision(ref):
        return ref + "@" + revisions[ref]

    # The first edge of either explanation starts at the failed receipt itself.
    receipts = [causes["yes"]["paths"][run][0]["loc"] for run in failed]
    receipts.extend(controls.values())
    evidence = [revision(candidate["question_ref"])]
    for loc in receipts:
        evidence.append(f'{loc["vault"]}:{loc["note"]}#L{loc["lines"][0]}@{loc["checksum"]}')
    decisions = sorted(map(revision, candidate["decision_refs"]))
    if len(evidence) > 32 or any(len(ref) > 256 for ref in evidence + decisions):
        raise Unsupported("v1 allows up to 32 references per list and 256 characters per reference")

    request = dict(version=1, question=question, decision_refs=decisions,
                   evidence_refs=sorted(evidence), hypotheses=hypotheses,
                   test_id="gap_direct_replay", outcome_rules=rules, max_attempts=1)
    request["id"] = "gap-" + sha256(canonical(request).encode()).hexdigest()
    data = canonical(request)
    if len(data) + 1 > 64 * 1024:  # ASCII JSON plus the trailing newline
        raise Unsupported("request exceeds 64 KiB")
    return data
