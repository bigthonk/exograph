"""Replay the review of the print shop: a correction, an unrelated edit, a reworded function.

Prints the queue after each step and what changed. It stops with an error if a step does not
do what it says. `--check` also compares the output with replay.txt.
"""

import argparse
from pathlib import Path
import sys
import tempfile

from memory_review import BINARY, report, where
from sample import HERE, REVISIONS, Shop, isolate_git

ON = "2026-11-10"
HOLD, HOLD_LONGER = "54ccbedd8eb4", "d133246fb4eb"   # the two sides of the dispute, in org/orders.md
REMINDER = "0859313a2915"                            # team/billing/invoices.md
CODE = "code://example.test/copperplate/shop/orders.py#"


def check(what, holds):
    if not holds:
        raise SystemExit("replay: this is not so: " + what)


def queue_of(out):
    """What a step is compared by: each decision with its kinds, in order."""
    return [(where(item["decision"]), item["kinds"]) for item in out["open"]["items"]]


def in_effect(shop, line_id):
    """What the server itself says of a decision on the day, apart from the review."""
    hits = shop.call("noor")("search", query=".", mode="regex", scope=["notes"], as_of=ON,
                             kind=["decision", "contradiction", "supersedes"], limit=200)["hits"]
    return line_id in {hit["loc"]["line_id"] for hit in hits}


def replay(binary, path, say):
    shop = Shop(binary, path)
    seen = []

    def step(title):
        out = report(shop.call("noor"), ON, limit=50)
        check("the scan is complete", out["coverage"]["complete"] and not out["open"]["more"])
        queue, before = queue_of(out), seen[-1] if seen else None
        seen.append(queue)
        say(f"\n{title}")
        if before is None:
            for at, (name, kinds) in enumerate(queue, 1):
                say(f"  {at}. {name}  {', '.join(kinds)}")
        elif queue == before:
            say("  The queue is the same.")
        else:
            for name, kinds in before:
                if (name, kinds) not in queue:
                    say(f"  - {name}  {', '.join(kinds)}")
            for name, kinds in queue:
                if (name, kinds) not in before:
                    say(f"  + {name}  {', '.join(kinds)}")
            say("  The others are the same, in the same order.")
            check("the others kept their order",
                  [row for row in before if row in queue] == [row for row in queue if row in before])
        return out, before, queue

    def about(out, part, line_id):
        return [item for item in out[part]["items"] if any(
            claim["line_id"] == line_id for claim in item["statements"] + item.get("earlier", []))]

    say(f"What Noor has to recheck on {ON}")
    out, _, queue = step("Before")
    disputed, = about(out, "open", HOLD)
    check("the dispute has both sides in effect",
          [claim["line_id"] for claim in disputed["statements"]] == [HOLD, HOLD_LONGER])

    shop.append("noor", "orders.md", category="supersedes", date="2026-11-09",
                text="Hold an unpaid order for 48 hours. This settles "
                     f"[[Orders#^{HOLD}]] and [[Orders#^{HOLD_LONGER}]] {CODE}hold_hours@{REVISIONS['busy']}")
    out, before, queue = step("Noor writes one line that replaces both sides of the dispute over unpaid orders")
    check("only that decision left the queue",
          [row for row in before if row not in queue] == [(where(disputed["decision"]), ["competing"])]
          and len(queue) == len(before) - 1)
    check("both sides are replaced", not in_effect(shop, HOLD) and not in_effect(shop, HOLD_LONGER))

    shop.move_to("unrelated")
    _, before, queue = step("Sam edits greeting() in orders.py, which no decision pins")
    check("an unrelated edit changes nothing", queue == before)
    check("the decision about reminders holds", in_effect(shop, REMINDER))

    shop.move_to("reworded")
    out, before, queue = step("Sam adds a docstring to reminder_days(), which one decision pins")
    added, = [row for row in queue if row not in before]
    item, = about(out, "open", REMINDER)
    claim, = item["statements"]
    check("only that decision was added, with the code as the reason",
          added == (where(item["decision"]), ["code_changed"]) and len(queue) == len(before) + 1)
    check("the edit did not end the decision", claim["state"] == "active" and in_effect(shop, REMINDER)
          and "until" not in claim and "replaced_by" not in claim)
    say("  The decision itself still holds: the edit asks for a look and decides nothing.")
    return shop


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", type=Path, default=BINARY)
    parser.add_argument("--check", action="store_true", help="compare with replay.txt")
    args = parser.parse_args()
    lines = []
    with tempfile.TemporaryDirectory() as work:
        isolate_git(work)
        replay(args.binary.resolve(), Path(work).resolve() / "root", lines.append)
    text = "\n".join(lines) + "\n"
    print(text, end="")
    if args.check and text != (HERE / "replay.txt").read_text(encoding="utf-8"):
        sys.exit("replay: this differs from replay.txt")


if __name__ == "__main__":
    main()
