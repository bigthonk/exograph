"""Choose one proposed replay from a reader's explicit alternatives."""

MAX_BYTES = 64 * 1024
MAX_OPTIONS = 32


def require(condition):
    if not condition:
        raise ValueError("invalid replay or retest specification")


def label(value):
    return isinstance(value, str) and value and value == value.strip()


def validate_retest(spec, runs):
    """Missing fields leave a question open. Reject ambiguous instructions."""
    require(isinstance(spec, dict)
            and spec.keys() <= {"cost", "premise", "change", "support", "predict"})
    if "cost" in spec:
        require(type(spec["cost"]) is int and spec["cost"] > 0)
    if "support" in spec:
        require(label(spec["support"]))
    premise = spec.get("premise", {})
    require(isinstance(premise, dict) and premise.keys() <= {"kind", "name", "citation"})
    change = spec.get("change", {})
    require(isinstance(change, dict) and change.keys() <= {"worker", "replace"}
            and len(change) <= 1 and all(map(label, change.values())))
    if premise.get("kind") == "fixture":
        require(not change.get("replace", "").startswith("output:"))
    predictions = spec.get("predict", {})
    require(isinstance(predictions, dict) and predictions.keys() <= {"premise", "alternative"})
    for outcomes in predictions.values():
        require(isinstance(outcomes, dict) and outcomes.keys() <= runs)
        require(all(value in ("pass", "fail") for value in outcomes.values()))


def validate(spec, runs):
    require(isinstance(spec, dict) and spec.keys() == {"causes", "allowed"})
    causes, allowed = spec["causes"], spec["allowed"]
    require(isinstance(causes, dict) and len(causes) == 2)
    for key, cause in causes.items():
        require(label(key) and isinstance(cause, dict) and cause.keys() == {"kind", "name"})
        require(cause["kind"] in ("fixture", "test", "assumption", "output")
                and label(cause["name"]))
    left, right = causes.values()
    require(left != right)
    require(isinstance(allowed, dict) and len(allowed) <= MAX_OPTIONS)
    for name, option in allowed.items():
        require(label(name) and isinstance(option, dict)
                and option.keys() == {"cost", "replace", "predict"})
        require(type(option["cost"]) is int and option["cost"] > 0)
        changes, predictions = option["replace"], option["predict"]
        require(isinstance(changes, dict) and changes and changes.keys() <= causes.keys())
        for key, replacement in changes.items():
            require(label(replacement) and replacement != causes[key]["name"])
        require(isinstance(predictions, dict) and predictions.keys() <= causes.keys())
        for outcomes in predictions.values():
            require(isinstance(outcomes, dict) and outcomes.keys() <= runs)
            require(all(value in ("pass", "fail") for value in outcomes.values()))


def propose(result, spec, budget):
    """Only a complete comparison can support an experiment. Never execute it."""
    failed, controls = result["failed"], result["controls"]
    runs = set(failed + controls)
    validate(spec, runs)
    require(type(budget) is int and budget >= 0)
    if result["gaps"]:
        return dict(status="incomplete", gaps=result["gaps"], budget=budget)

    # Bind both inputs to this read. Don't echo unmatched analyst labels.
    candidates = {(c["kind"], c["name"]): c for c in result["candidates"]}
    evidence = {}
    for key, cause in spec["causes"].items():
        item = candidates.get((cause["kind"], cause["name"]))
        if item is None or item["failures"] != failed:
            return dict(status="incomplete", gaps=["need both paths from every failure"],
                        budget=budget)
        evidence[key] = dict(cause, paths=item["paths"])
        if "producer" in item:
            evidence[key]["producer"] = item["producer"]

    def rank(name):
        option = spec["allowed"][name]
        return option["cost"], len(option["replace"]), name

    answer = dict(status="unresolved", budget=budget, causes=evidence, excluded={})
    if not spec["allowed"]:
        return dict(answer, reason="no interventions allowed")
    for name in sorted(spec["allowed"], key=rank):
        option = spec["allowed"][name]
        left, right = [option["predict"].get(key, {}) for key in evidence]
        if option["cost"] > budget:
            reason = "over budget"
        elif any(run in evidence[key]["paths"] for key in option["replace"] for run in controls):
            reason = "a control uses a changed input"
        elif left.keys() != runs or right.keys() != runs:
            reason = "missing predictions"
            answer["status"] = "incomplete"
        elif any(left[run] != "pass" or right[run] != "pass" for run in controls):
            reason = "a control could fail"
        elif left == right:
            reason = "identical predictions"
        elif answer["status"] == "incomplete":
            return dict(answer, reason="a smaller replay lacks predictions")
        else:
            protocol = dict(option, name=name,
                            distinguish_on=[run for run in failed if left[run] != right[run]],
                            controls={run: result["attempts"][run]["loc"] for run in controls},
                            instructions="For review only. Substitute only the listed inputs "
                            "in the failed runs and rebuild affected outputs. Repeat controls "
                            "unchanged. If a control fails, a check is missing or neither full "
                            "prediction matches, leave the question open.")
            return dict(answer, status="proposed", protocol=protocol)
        answer["excluded"][name] = reason
    return answer
