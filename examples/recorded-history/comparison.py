"""Compare authority in two independently projected records."""
from dataclasses import dataclass, field

import current_answer as resolver


def dependencies(related, roots, *, steps=False):
    """Classify a review as ancillary only when all its targets are known."""
    found = set(roots)
    while True:
        previous = len(found)
        for key, line in related.items():
            links = line.replaces
            if steps:
                links = links + line.endorses + line.contradicts
            if (links and all(p["resolved"] for p in line.obs["pointers"])
                    and all(resolver.key_of(loc) in found for loc in links)):
                found.add(key)
        if len(found) == previous:
            return found


class Choices(resolver.Answer):
    """Only a supported replacement displaces a choice in the comparison."""

    def __init__(self, *args, step_keys=()):
        # Keep only the classification when blanking an unstamped step would
        # otherwise turn its completion into a possible decision.
        self.step_keys = set(step_keys)
        super().__init__(*args)

    def replacements(self, line):
        return [other for other in super().replacements(line) if self.confirmed(other)]

    def answerable(self, seeds):
        # A lapsed replacement can still identify its sole predecessor.
        def predecessor(line):
            return line.replaces if len(line.replaces) == 1 else []

        return super().answerable(list(self.closure(seeds, predecessor).values()))

    def related(self, seeds):
        related = super().related(seeds)
        # Even a step matching the search belongs to the action check alone.
        steps = {key for key, line in related.items() if line.obs["category"] == "next"}
        self.step_keys = dependencies(related, self.step_keys | steps, steps=True)
        # Validate withdrawal dates before filtering pure withdrawals out
        # of the choices. Objections and mixed replacements stay visible.
        approvals = {key for key, line in related.items() if line.obs["category"] == "endorsed"}
        roots = self.step_keys | approvals
        withdrawals = dependencies(related, roots) - roots
        if any(self.never_held(related[key]) for key in withdrawals):
            self.reader.full = True
        return {key: line for key, line in related.items()
                if key not in self.step_keys and key not in withdrawals}

    def rivals(self):
        # A second inferred replacement can match the same words as an approved
        # one. Its wording alone neither ratifies it nor creates a dispute.
        explicit = {resolver.key_of(loc) for x in self.history.values() for loc in x.contradicts}
        return super().rivals() - {x.key for x in self.seeds if x.replaces
                                   and x.key not in self.history and x.key not in explicit
                                   and not self.confirmed(x)}


def uncertain():
    return {"state": "unknown", "lost": []}


@dataclass
class Steps:
    linked: set = field(default_factory=set)
    unstamped: set = field(default_factory=set)
    missing_reviews: set = field(default_factory=set)


def followups(answer, choice, steps, cite):
    """Only explicit [next] mentions of this exact vault, note and line."""
    reader = answer.reader
    refs = [edge["from"] for edge in reader.links.values()
            if edge["name"] == "mentions" and resolver.key_of(edge["from"]) in steps.linked
            and "line_id" in edge["to"]
            and resolver.key_of(edge["to"]) == choice.key]
    actions = []
    missing = choice.obs["loc"]["line_id"] in steps.unstamped
    for step in reader.read_all(resolver.each_once(refs)):
        evidence = answer.closure([step], lambda x: x.replaced_by + x.endorsed_by)
        if reader.full or step.start is None or any(
                answer.never_held(x) or x.obs["loc"]["line_id"] in steps.missing_reviews
                for x in evidence.values()):
            missing = True
        elif answer.holds(step):
            if answer.confirmed(step):
                actions.append(cite(step))
            else:
                missing = True
    if reader.full:
        return {"review": "unknown", "actions": [], "actions_complete": False}
    review = "required" if actions else "unknown" if missing else "no_linked_action"
    return {"review": review, "actions": sorted(actions, key=lambda x: x["id"]),
            "actions_complete": not missing}


def explain(before, after, answer, steps, trim):
    """Trace the loss of the last approval, even when neither day saw a write."""
    if before["state"] not in ("current", "disputed"):
        return uncertain()
    # The record may establish exactly when support ended even if nothing
    # gives a direct answer afterwards. Never do this for a gap in history.
    if after["state"] == "unknown" and after["reason"] not in ("unconfirmed", "indirect", "not_yet"):
        return uncertain()

    def cite(line):
        return trim(answer.receipt(line))

    lost = []
    for old in before["current"]:
        if old["provenance"] == "stated" or not old["endorsed_by"]:
            continue
        choice = answer.reader.lines.get(old["id"])
        if not choice:
            return uncertain()
        if answer.confirmed(choice):
            continue
        approvals = []
        for ref in old["endorsed_by"]:
            approval = answer.reader.lines.get(ref["id"])
            if not approval or not (answer.ended(approval) or answer.replaced(approval)):
                return uncertain()
            end = answer.how_ended(approval)
            withdrawals = [cite(line) for line in answer.replacements(approval)
                           if line.start == end["on"]]
            approvals.append({**cite(approval), "ended": end, "withdrawals": withdrawals})
        restored = None
        if after["state"] == "current":
            now = after["current"][0]["id"]
            if now in old["replaces"] and any(x["id"] == now and x["ended"]["how"] == "replaced"
                                               for x in before["previous"]):
                restored = now
        lost.append({"id": old["id"], "approvals": approvals, "restored": restored,
                     **followups(answer, choice, steps, cite)})
    if not lost and after["state"] == "unknown":
        return uncertain()
    return {"state": "support_lost" if lost else "no_support_lost", "lost": lost}
