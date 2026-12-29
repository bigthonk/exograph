"""Bind one reviewed replay design to the first question in a scoped ranking."""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "common-assumptions"))
import discover  # noqa: E402
import protocol  # noqa: E402


def mapping(stream, budget):
    data = stream.read(protocol.MAX_BYTES + 1)
    protocol.require(budget >= 0 and len(data) <= protocol.MAX_BYTES)
    review = json.loads(data, object_pairs_hook=discover.check.unique_object)
    fields = {"reviewed", "question_ref", "decision_refs", "source", "checksum",
              "failed", "controls", "causes", "allowed"}
    protocol.require(isinstance(review, dict) and review.keys() == fields)
    protocol.require(type(review["reviewed"]) is bool)
    for field in ("question_ref", "source", "checksum"):
        protocol.require(protocol.label(review[field]))
    for field in ("decision_refs", "failed", "controls"):
        values = review[field]
        protocol.require(isinstance(values, list) and all(map(protocol.label, values))
                         and len(set(values)) == len(values))
    failed, controls = set(review["failed"]), set(review["controls"])
    protocol.require(failed.isdisjoint(controls))
    spec = dict(causes=review["causes"], allowed=review["allowed"])
    protocol.validate(spec, failed | controls)
    protocol.require(spec["causes"].keys() == {"yes", "no"})
    return review


def propose(reader, vault, ranked, review, budget):
    def withheld(status):
        return dict(status=status, candidate=None, budget=budget)

    if not ranked or not ranked[0]["affected"]:
        return withheld("no impact")
    question = ranked[0]
    if question["state"] != "missing" or not question["question"].startswith("measurable: "):
        return withheld("human review")

    decisions = [effect["decision"] for effect in question["effects"]]
    if (not review["reviewed"] or review["question_ref"] != question["ref"]
            or sorted(review["decision_refs"]) != decisions):
        return withheld("incomplete")

    # Only this reader's checksum-checked source can establish the two paths.
    runs, complete = discover.check.collect(reader, [(vault, review["source"])], True)
    if not complete or not runs or runs[0]["loc"]["checksum"] != review["checksum"]:
        return withheld("incomplete")
    result = discover.discover(runs, [], review["failed"], review["controls"])
    spec = dict(causes=review["causes"], allowed=review["allowed"])
    design = protocol.propose(result, spec, budget)
    if design["status"] != "proposed":
        design.pop("causes", None)
        return dict(design, candidate=None)
    candidate = dict(question_ref=question["ref"], question=question["question"],
                     decision_refs=decisions, effects=question["effects"],
                     causes=design.pop("causes"), protocol=design.pop("protocol"))
    return dict(design, candidate=candidate)
