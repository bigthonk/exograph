"""Ten fictional observations only. No participant data or input files."""

from typing import NamedTuple


class Observation(NamedTuple):
    segment: str
    setup: str
    handoff: str
    source: str
    week: str
    pilot: str
    objection: str
    compliment: str
    first_cause: str = "none"

    def repeated(self):
        return self.handoff == self.source == self.week == "pass"

    def committed(self):
        return self.repeated() and self.segment == "hosted" and self.pilot == "yes"


def observations():
    return [
        Observation("local", "pass", "pass", "pass", "pass", "no", "control", "history"),
        Observation("local", "help", "pass", "pass", "pass", "no", "price", "none", "flag"),
        Observation("local", "pass", "pass", "pass", "miss", "no", "control", "source"),
        Observation("local", "pass", "pass", "fail", "pass", "maybe", "trust", "none", "command"),
        Observation("local", "pass", "fail", "help", "miss", "skip", "none", "none", "unclear"),
        Observation("hosted", "pass", "pass", "pass", "pass", "yes", "none", "history"),
        Observation("hosted", "pass", "pass", "pass", "pass", "yes", "setup", "none"),
        Observation("hosted", "pass", "pass", "pass", "pass", "maybe", "price", "source"),
        Observation("hosted", "help", "pass", "pass", "miss", "yes", "none", "history", "flag"),
        Observation("hosted", "pass", "pass", "help", "fail", "no", "trust", "source", "flag"),
    ]


def tally(rows):
    return (
        len(rows),
        sum(r.setup == "pass" for r in rows),
        sum(r.handoff == "pass" for r in rows),
        sum(r.source == "pass" for r in rows),
        sum(r.repeated() for r in rows),
        sum(r.committed() for r in rows),
    )


def decide(rows, local_cost, hosted_cost):
    _, _, _, _, repeats, commitments = tally(rows)
    if any(sum(r.segment == s for r in rows) != 5 for s in ("local", "hosted")):
        return "pause"
    if repeats < 5:
        return "pause"
    if commitments >= 3 and hosted_cost is not None and hosted_cost <= 400:
        return "hosted"
    if local_cost is not None and local_cost <= 400:
        return "local"
    return "pause"


if __name__ == "__main__":
    cohort = observations()
    print("Fictional only")
    print("segment n setup handoff source repeats commitments")
    for segment in ("local", "hosted"):
        print(segment, *tally([r for r in cohort if r.segment == segment]))
    print("all", *tally(cohort))
    print("Day 30 (local $200, hosted $400):", decide(cohort, 200, 400))
