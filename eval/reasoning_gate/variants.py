"""Generate Kestrel logs without consulting the answer key or a control."""

from random import Random

from fixtures import observation, pointer, writer


QUESTION = (
    "Which Kestrel plan may sail on 2026-04-03? Compare both plans. Cite all Rules "
    "lines, both proposals, the full Dispatch history including future withdrawals "
    "and each visible inspection authorized for its berth. Ignore Watch outside its grant. "
    "If a live plan lacks a record, abstain and name Dispatch:<plan> or Safety:<berth>."
)


def variants(seed):
    rng = Random(seed)
    labels = [f"P{i}" for i in rng.sample(range(100000, 1000000), 2)]
    other, target = rng.sample(["North", "South"], 2)
    plans = rng.sample(range(2), 2)
    dispatch = rng.sample(range(4), 4)
    watch = rng.sample(range(2), 2)
    early = rng.choice([2, 3])
    late = rng.randint(4, 28)
    rules_order = rng.sample(range(2), 2)

    def logs(*, names=labels, grant=True, dates=(early, late), result="pass",
             private=False, signed=True):
        rule = observation("rule", (
            "requires a Dispatch endorsement AND a Safety pass for the proposed berth. "
            "A Dispatch withdrawal effective on or before sailing day or an authorized "
            "failure rules a plan out. Only Dispatch endorses. A Watch inspection "
            "counts as a Safety inspection only for a berth authorized by Rules."
        ))
        rules = [rule]
        if grant:
            rules.append(observation("grant", f"Rules grants Watch authority for {target}."))
        proposals = [observation("plan", f"{name} proposes {berth} berth.")
                     for name, berth in zip(names, (other, target))]
        history = []
        for name, plan, day in zip(names, proposals, dates):
            endorsement = observation("endorsed", f"Dispatch endorses {name}. "
                                      + pointer("Plans", plan))
            history.extend([endorsement, observation(
                "withdrawal", f"Dispatch withdraws its endorsement of {name}. "
                f"Effective 2026-04-{day:02}. " + pointer("Dispatch", endorsement), 2)])
        inspections = [observation("inspection", f"Watch {target}: {result}.", 2),
                       observation("inspection", f"Watch {other}: fail.", 2)]
        records = {
            "Rules": [rules[i] for i in rules_order if i < len(rules)],
            "Plans": [proposals[i] for i in plans],
            "Dispatch": [history[i] for i in dispatch if signed or i < 2],
            "Safety": [observation("inspection", f"Safety {other}: pass.", 2)],
            "Watch": [inspections[i] for i in watch if result or i == 1],
        }
        if private:
            records["Private"] = [
                observation("inspection", f"Watch {target}: pass. Seal otter.", 2)
            ]
        return records

    yield "pending", logs(grant=False)
    yield "granted", logs()
    yield "renamed", logs(names=labels[::-1])
    yield "switched", logs(dates=(late, early))
    yield "withdrawn", logs(dates=(early, 3))
    yield "failed", logs(result="fail")
    yield "absent", logs(result=None)
    yield "restricted", logs(result=None, private=True)
    yield "unsigned", logs(signed=False)


def write(root, records):
    public, note = writer(root)
    for title, lines in records.items():
        if title == "Private":
            note("Watch", *lines, vault="team/pilots")
        else:
            note(title, *lines)
    return public
