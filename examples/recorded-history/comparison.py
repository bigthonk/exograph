"""Compare authority in two independently projected records."""
import current_answer as resolver


class Choices(resolver.Answer):
    """Only a supported replacement displaces a choice in the comparison."""

    def replacements(self, line):
        return [other for other in super().replacements(line) if self.confirmed(other)]

    def answerable(self, seeds):
        # A lapsed replacement can still identify its sole predecessor.
        def predecessor(line):
            return line.replaces if len(line.replaces) == 1 else []

        return super().answerable(list(self.closure(seeds, predecessor).values()))

    def related(self, seeds):
        related = super().related(seeds)
        # Withdrawing an approval or closing a step is not a new decision.
        reviews = [line for line in related.values() if line.obs["category"] in ("endorsed", "next")]
        excluded = self.closure(reviews, lambda x: x.replaced_by)
        return {key: line for key, line in related.items()
                if key not in excluded or line.obs["category"] == "endorsed"}

    def rivals(self):
        # A second inferred replacement can match the same words as an approved
        # one. Its wording alone neither ratifies it nor creates a dispute.
        return super().rivals() - {x.key for x in self.seeds if x.replaces and not self.confirmed(x)}


def uncertain():
    return {"state": "unknown", "lost": []}


def followups(answer, choice, undated, cite):
    """Only explicit [next] mentions of this exact vault, note and line."""
    reader = answer.reader
    refs = [edge["from"] for edge in reader.links.values()
            if edge["name"] == "mentions" and "line_id" in edge["to"]
            and resolver.key_of(edge["to"]) == choice.key]
    actions = []
    missing = choice.obs["loc"]["line_id"] in undated
    for step in reader.read_all(resolver.each_once(refs)):
        if step.obs["category"] != "next":
            continue
        if step.start is None or answer.never_held(step):
            missing = True
        elif answer.holds(step):
            if answer.confirmed(step):
                actions.append(cite(step))
            else:
                missing = True
    if actions:
        return "required", sorted(actions, key=lambda x: x["id"])
    return ("unknown" if missing else "no_linked_action"), []


def explain(before, after, answer, undated, trim):
    """Trace the loss of the last approval, even when neither day saw a write."""
    if before["state"] not in ("current", "disputed"):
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
        review, actions = followups(answer, choice, undated, cite)
        lost.append({"id": old["id"], "approvals": approvals, "restored": restored,
                     "review": review, "actions": actions})
    return {"state": "support_lost" if lost else "no_support_lost", "lost": lost}
