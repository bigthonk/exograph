"""Compare declared question overlap across proposal exports. Read-only."""

import argparse
import hashlib
from itertools import combinations
import json
from pathlib import Path
import re
import sys

MAX_BYTES = 256 * 1024
MAX_EXPORTS = 16
MAX_QUESTIONS = 32
MAX_CONDITION_FIELDS = 16

CONDITIONS = (
    "intervention",
    "population",
    "observable_outcome",
    "decision_threshold",
)
MEASUREMENT_CONDITIONS = (
    "intervention",
    "population",
    "observable_outcome",
)
OWNERSHIP_FIELDS = ("project", "project_decision", "budget_owner")
ALLOWED_DECLARATION_KEYS = frozenset((*OWNERSHIP_FIELDS, *CONDITIONS, "stage"))
STAGES = frozenset(("novel", "planned"))
EXPLORE_ID_RE = re.compile(r"^explore-[0-9a-f]{64}$")

EXPORT_KEYS = frozenset(("coverage", "candidates", "prior"))
REQUEST_CANDIDATE_KEYS = frozenset(
    ("request", "novelty_reason", "estimated_resources", "stop_condition")
)
REVIEW_CANDIDATE_KEYS = frozenset(
    ("review", "novelty_reason", "estimated_resources", "stop_condition")
)
REQUEST_KEYS = frozenset((
    "version",
    "id",
    "question",
    "decision_refs",
    "evidence_refs",
    "hypotheses",
    "test_id",
    "outcome_rules",
    "max_attempts",
))
REVIEW_KEYS = frozenset(("test_id", "request_id", "closed_ref", "evidence_refs"))
OUTCOME_VALUES = frozenset(("supported", "refuted", "inconclusive"))

INTERPRETATION = (
    "Read-only overlap review only. No questions were merged, no hidden "
    "projects were consulted, and no reuse permission is granted. Missing "
    "data yields insufficient_information, never a negative result."
)


def require(condition):
    if not condition:
        raise ValueError("invalid overlap input")


def count(value):
    require(type(value) is int and value >= 0)
    return value


def unique_object(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def label(value, *, max_len=256):
    require(
        isinstance(value, str)
        and 0 < len(value) <= max_len
        and value.isprintable()
        and value.strip() == value
    )
    value.encode("utf-8")
    return value


def text(value, *, max_len=None):
    require(isinstance(value, str) and bool(value.strip()))
    if max_len is not None:
        require(len(value) <= max_len)
    value.encode("utf-8")
    return value


def explore_ref(value):
    """Match explore.py / portfolio.py evidence_ref acceptance."""
    require(isinstance(value, str) and 0 < len(value) <= 256 and bool(value.strip()))
    value.encode("utf-8")
    return value


def _reject_constant(_value):
    raise ValueError("invalid JSON constant")


def values_equal(left, right):
    """Compare primitive values without conflating bool and int."""
    return type(left) is type(right) and left == right


def validate_condition(value):
    if value is None:
        return None
    require(isinstance(value, dict) and 1 <= len(value) <= MAX_CONDITION_FIELDS)
    normalized = {}
    for key, item in sorted(value.items()):
        field = label(key)
        if type(item) is int or type(item) is bool:
            normalized[field] = item
        elif isinstance(item, str):
            normalized[field] = label(item)
        else:
            raise ValueError("invalid condition value")
    return normalized


def validate_declaration(entry):
    require(isinstance(entry, dict))
    require(set(entry) <= ALLOWED_DECLARATION_KEYS)
    require(all(field in entry for field in OWNERSHIP_FIELDS))
    parsed = {
        "project": label(entry["project"]),
        "project_decision": label(entry["project_decision"]),
        "budget_owner": label(entry["budget_owner"]),
        "stage": None,
        "conditions": {},
    }
    if "stage" in entry and entry["stage"] is not None:
        stage = label(entry["stage"])
        require(stage in STAGES)
        parsed["stage"] = stage
    for name in CONDITIONS:
        parsed["conditions"][name] = validate_condition(entry.get(name))
    return parsed


def validate_request(request):
    require(isinstance(request, dict) and set(request) == REQUEST_KEYS)
    require(count(request["version"]) == 1)
    request_id = label(request["id"])
    test_id = label(request["test_id"])
    question = text(request["question"], max_len=1024)
    require(count(request["max_attempts"]) >= 1)

    decision_refs = request["decision_refs"]
    require(isinstance(decision_refs, list) and len(decision_refs) <= 32)
    decision_refs = [explore_ref(ref) for ref in decision_refs]
    require(len(set(decision_refs)) == len(decision_refs))

    evidence_refs = request["evidence_refs"]
    require(isinstance(evidence_refs, list) and 1 <= len(evidence_refs) <= 32)
    evidence_refs = [explore_ref(ref) for ref in evidence_refs]
    require(len(set(evidence_refs)) == len(evidence_refs))

    if request_id.startswith("explore-"):
        require(EXPLORE_ID_RE.fullmatch(request_id) is not None)
        require(evidence_refs == sorted(evidence_refs))
        digest = hashlib.sha256(
            json.dumps([test_id, evidence_refs]).encode("utf-8")
        ).hexdigest()
        require(request_id == "explore-" + digest)

    hypotheses = request["hypotheses"]
    require(isinstance(hypotheses, list) and len(hypotheses) == 2)
    hypotheses = [text(h, max_len=1024) for h in hypotheses]
    require(hypotheses[0] != hypotheses[1])

    rules = request["outcome_rules"]
    require(isinstance(rules, dict) and 1 <= len(rules) <= 16)
    for outcome, verdict in rules.items():
        label(outcome)
        require(isinstance(verdict, str) and verdict in OUTCOME_VALUES)

    return {
        "request_id": request_id,
        "test_id": test_id,
        "question": question,
        "evidence_refs": sorted(evidence_refs),
        "request_decision_refs": sorted(set(decision_refs)),
    }


def validate_review_candidate(review):
    require(isinstance(review, dict) and set(review) == REVIEW_KEYS)
    refs = review["evidence_refs"]
    require(isinstance(refs, list) and 1 <= len(refs) <= 32)
    for ref in refs:
        explore_ref(ref)
    return {
        "request_id": label(review["request_id"]),
        "test_id": label(review["test_id"]),
        "closed_ref": explore_ref(review["closed_ref"]),
        "reason": "premise review without executable request",
    }


def parse_export(export):
    """Validate one proposal export in the #958 format."""
    require(isinstance(export, dict) and set(export) == EXPORT_KEYS)
    coverage = export["coverage"]
    require(coverage in ("complete", "incomplete"))
    candidates = export["candidates"]
    prior = export["prior"]
    require(isinstance(candidates, list) and isinstance(prior, list))
    require(all(isinstance(item, dict) for item in prior))
    if coverage == "incomplete":
        return False, [], []

    questions = []
    skipped_reviews = []
    for candidate in candidates:
        require(isinstance(candidate, dict))
        keys = set(candidate)
        if keys == REQUEST_CANDIDATE_KEYS:
            text(candidate["novelty_reason"])
            require(isinstance(candidate["estimated_resources"], dict))
            text(candidate["stop_condition"])
            questions.append(validate_request(candidate["request"]))
        elif keys == REVIEW_CANDIDATE_KEYS:
            text(candidate["novelty_reason"])
            require(isinstance(candidate["estimated_resources"], dict))
            text(candidate["stop_condition"])
            skipped_reviews.append(validate_review_candidate(candidate["review"]))
        else:
            raise ValueError("invalid candidate shape")
    return True, questions, skipped_reviews


def compare_condition(left_id, left_cond, right_id, right_cond):
    if left_cond is None or right_cond is None:
        missing_in = []
        if left_cond is None:
            missing_in.append(left_id)
        if right_cond is None:
            missing_in.append(right_id)
        return {
            "status": "missing",
            "missing_in": missing_in,
            "values": {left_id: left_cond, right_id: right_cond},
        }

    all_keys = sorted(set(left_cond) | set(right_cond))
    matched_fields = []
    differences = []
    for field in all_keys:
        in_left = field in left_cond
        in_right = field in right_cond
        if in_left and in_right and values_equal(left_cond[field], right_cond[field]):
            matched_fields.append(field)
        else:
            differences.append({
                "field": field,
                "present_in": [
                    qid
                    for qid, present in ((left_id, in_left), (right_id, in_right))
                    if present
                ],
                "values": {
                    left_id: left_cond[field] if in_left else None,
                    right_id: right_cond[field] if in_right else None,
                },
            })
    if not differences:
        return {
            "status": "match",
            "matched_fields": matched_fields,
            "values": {left_id: left_cond, right_id: right_cond},
        }
    return {
        "status": "mismatch",
        "matched_fields": matched_fields,
        "differences": differences,
        "values": {left_id: left_cond, right_id: right_cond},
    }


def summarize_pair(classification, wording_relation, dimensions, mismatched, missing):
    if classification == "equivalent":
        if wording_relation == "different":
            return (
                "Equivalent declared test under different wording: intervention, "
                "population, observable_outcome, and decision_threshold all match. "
                "Both project decisions and budget owners are retained; no merge "
                "or reuse permission is granted."
            )
        return (
            "Equivalent declared test: intervention, population, "
            "observable_outcome, and decision_threshold all match (wording alone "
            "is not decisive). Both project decisions and budget owners are "
            "retained; no merge or reuse permission is granted."
        )

    if classification == "shared_measurement_only":
        diff_fields = ", ".join(
            diff["field"] for diff in dimensions["decision_threshold"]["differences"]
        )
        return (
            "Can share only a measurement: intervention, population, and "
            "observable_outcome match, while decision_threshold differs "
            f"({diff_fields}). Both project decisions and budget owners are "
            "retained; separate procedure approval and reuse grants are still "
            "required."
        )

    if classification == "distinct":
        dim_list = ", ".join(mismatched)
        prefix = (
            "Distinct despite identical wording"
            if wording_relation == "identical"
            else "Distinct"
        )
        return (
            f"{prefix}: differs on {dim_list}. Do not merge on wording alone; "
            "both project decisions and budget owners are retained."
        )

    missing_list = ", ".join(missing)
    if mismatched:
        mismatched_list = ", ".join(mismatched)
        return (
            "Insufficient information (not a negative result): missing "
            f"{missing_list}; declared mismatches were also observed on "
            f"{mismatched_list}. Supply the missing declared conditions before "
            "classifying overlap."
        )
    return (
        "Insufficient information (not a negative result): missing "
        f"{missing_list}. Wording alone cannot establish overlap; supply the "
        "missing declared conditions before classifying."
    )


def ownership_entry(question):
    return {
        "request_id": question["request_id"],
        "test_id": question["test_id"],
        "project": question["project"],
        "stage": question["stage"],
        "project_decision": question["project_decision"],
        "request_decision_refs": list(question["request_decision_refs"]),
        "budget_owner": question["budget_owner"],
    }


def classify_pair(left, right):
    left_id = left["request_id"]
    right_id = right["request_id"]
    dimensions = {
        name: compare_condition(
            left_id,
            left["conditions"][name],
            right_id,
            right["conditions"][name],
        )
        for name in CONDITIONS
    }
    matched = [name for name in CONDITIONS if dimensions[name]["status"] == "match"]
    mismatched = [name for name in CONDITIONS if dimensions[name]["status"] == "mismatch"]
    missing = [name for name in CONDITIONS if dimensions[name]["status"] == "missing"]

    if missing:
        classification = "insufficient_information"
    elif all(dimensions[name]["status"] == "match" for name in CONDITIONS):
        classification = "equivalent"
    elif all(dimensions[name]["status"] == "match" for name in MEASUREMENT_CONDITIONS):
        classification = "shared_measurement_only"
    else:
        classification = "distinct"

    wording_relation = (
        "identical" if left["question"] == right["question"] else "different"
    )
    if left["project"] is None or right["project"] is None:
        same_project = None
    else:
        same_project = left["project"] == right["project"]

    return {
        "pair": [left_id, right_id],
        "classification": classification,
        "same_project": same_project,
        "wording_relation": wording_relation,
        "summary": summarize_pair(
            classification, wording_relation, dimensions, mismatched, missing
        ),
        "dimensions": dimensions,
        "citations": {
            "matched_dimensions": matched,
            "mismatched_dimensions": mismatched,
            "missing_dimensions": missing,
            "evidence_refs": {
                left_id: list(left["evidence_refs"]),
                right_id: list(right["evidence_refs"]),
            },
        },
        "retained_ownership": [ownership_entry(left), ownership_entry(right)],
        "boundaries": {
            "merged": False,
            "wording_decisive": False,
            "reuse_permission_granted": False,
            "read_only": True,
        },
    }


def compare(exports, declarations):
    """Compare all visible question pairs across one or more proposal exports."""
    require(isinstance(exports, list) and 1 <= len(exports) <= MAX_EXPORTS)
    require(isinstance(declarations, dict))

    any_incomplete_export = False
    collected = {}
    skipped_reviews = []
    for export in exports:
        complete, questions, reviews = parse_export(export)
        if not complete:
            any_incomplete_export = True
            continue
        for item in questions:
            request_id = item["request_id"]
            require(request_id not in collected)
            collected[request_id] = item
        skipped_reviews.extend(reviews)

    require(len(collected) <= MAX_QUESTIONS)
    require(len(skipped_reviews) <= MAX_QUESTIONS)

    if any_incomplete_export:
        return {
            "status": "incomplete",
            "reason": "incomplete proposal coverage",
            "read_only": True,
            "reuse_permission_granted": False,
            "interpretation": INTERPRETATION,
        }

    # Resolve declarations strictly for visible requests; ignore any other keys
    # so hidden projects cannot influence or leak into output.
    resolved = []
    any_missing_data = False
    for request_id in sorted(collected):
        item = collected[request_id]
        if request_id not in declarations:
            any_missing_data = True
            resolved.append({
                **item,
                "declaration_status": "missing",
                "missing_conditions": list(CONDITIONS),
                "project": None,
                "stage": None,
                "project_decision": None,
                "budget_owner": None,
                "conditions": {name: None for name in CONDITIONS},
            })
            continue
        decl = validate_declaration(declarations[request_id])
        missing_conditions = [
            name for name in CONDITIONS if decl["conditions"][name] is None
        ]
        if missing_conditions:
            any_missing_data = True
        resolved.append({
            **item,
            "declaration_status": "incomplete" if missing_conditions else "complete",
            "missing_conditions": missing_conditions,
            "project": decl["project"],
            "stage": decl["stage"],
            "project_decision": decl["project_decision"],
            "budget_owner": decl["budget_owner"],
            "conditions": decl["conditions"],
        })

    pairs = [classify_pair(left, right) for left, right in combinations(resolved, 2)]
    counts = {
        "questions": len(resolved),
        "pairs": len(pairs),
        "equivalent": sum(1 for p in pairs if p["classification"] == "equivalent"),
        "shared_measurement_only": sum(
            1 for p in pairs if p["classification"] == "shared_measurement_only"
        ),
        "distinct": sum(1 for p in pairs if p["classification"] == "distinct"),
        "insufficient_information": sum(
            1 for p in pairs if p["classification"] == "insufficient_information"
        ),
    }
    question_summaries = [
        {
            "request_id": q["request_id"],
            "test_id": q["test_id"],
            "question": q["question"],
            "evidence_refs": list(q["evidence_refs"]),
            "request_decision_refs": list(q["request_decision_refs"]),
            "declaration_status": q["declaration_status"],
            "missing_conditions": list(q["missing_conditions"]),
            "project": q["project"],
            "stage": q["stage"],
            "project_decision": q["project_decision"],
            "budget_owner": q["budget_owner"],
        }
        for q in resolved
    ]
    skipped_reviews.sort(
        key=lambda item: (item["request_id"], item["test_id"], item["closed_ref"])
    )
    return {
        "status": "incomplete" if any_missing_data else "complete",
        "read_only": True,
        "reuse_permission_granted": False,
        "interpretation": INTERPRETATION,
        "counts": counts,
        "questions": question_summaries,
        "skipped_reviews": skipped_reviews,
        "pairs": pairs,
    }


def read(stream):
    data = stream.read(MAX_BYTES + 1)
    require(len(data) <= MAX_BYTES)
    return json.loads(
        data.decode("utf-8"),
        object_pairs_hook=unique_object,
        parse_constant=_reject_constant,
    )


def load(path):
    with path.open("rb") as stream:
        return read(stream)


class _SafeParser(argparse.ArgumentParser):
    """Avoid echoing raw CLI arguments or paths in stderr diagnostics."""

    def error(self, message):
        sys.stderr.write("overlap.py: invalid arguments, proposals, or declarations\n")
        self.exit(2)


def main():
    parser = _SafeParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "--declarations",
        required=True,
        type=Path,
        help="local declarations keyed by visible request ID",
    )
    parser.add_argument(
        "exports",
        nargs="*",
        help="proposal export JSON files ('-' reads stdin; default is stdin)",
    )
    args = parser.parse_args()
    sources = args.exports or ["-"]
    try:
        require(1 <= len(sources) <= MAX_EXPORTS)
        require(sources.count("-") <= 1)
        exports = [
            read(sys.stdin.buffer) if src == "-" else load(Path(src))
            for src in sources
        ]
        declarations = load(args.declarations)
        answer = compare(exports, declarations)
    except (OSError, IndexError, KeyError, TypeError, ValueError, RecursionError):
        parser.error("invalid or unavailable proposals or declarations")
    print(json.dumps(answer, indent=2, sort_keys=True))
    return int(answer["status"] == "incomplete")


if __name__ == "__main__":
    sys.exit(main())
