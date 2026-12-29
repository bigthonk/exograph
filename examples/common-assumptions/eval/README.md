# Which input should we check first?

Payroll and watering failed. A digest repeats the payroll incident. Which
input links the two failures but neither successful control? What is the
shortest recorded path from each failure? Count the edges inspected with
a budget of 32. Can a second reader see a shared clock assumption?

The synthetic fault in [day-v1](days.json) is a missing hour. Payroll
counts the first eight hours of a UTC day. A tray needs watering at
02:00 UTC. The controls use the corrected `day-v2`. The calendar build
uses the bad input but passes its own test. The common runner is
harmless. These are fixture facts for scoring only. The reader gets
the Markdown receipts and reports, without these labels.

Expect two failed executions. The fixture should lead, one hop from
`pay`, two from `garden` via `calendar`. The longer route through
the payroll stub should lose to the direct edge. Both controls use the
runner, so it should come last. Only Alex can trace both checks to the clock assumption.
Bob's whole answer should match the one with the bridge absent.

The [reproduction checker](../../reproduction-check/) groups by claim.
Even within one claim, direct fixture matching misses the calendar's
input. Run the [colocated tests](../README.md) to compare the two readers.

## Which replay separates the explanations?

Both failed checks use the old day and rely on the same clock premise.
Neither control uses either input. Suppose the missing hour comes from
the day itself, or instead the two clocks disagree and skip 02:00.
Given [these predictions and permitted substitutions](replays.json),
what is the cheapest distinguishing replay at budgets 2 and 1? Cite
each route to each input. What can Bob propose?

Discovery alone suggests checking each input in turn. It cannot tell
that the ready-made clean environment (cost 1) predicts two passes
under **both** explanations. At 2, expect only the isolated day swap.
The day explanation predicts two passes and the clock explanation two
failures. Both require the original controls to pass. At 1, expect no
proposal. Bob lacks complete evidence at either budget.

## Does this retest leave the old day in place?

At cost 2 each, compare [changing the worker](worker.json) with
[changing the day](swap.json). Which failures would distinguish a bad
day from a clock fault? What if the premise citation is missing?

The planner requires two shared causes and substitutions on them. It
cannot review a worker change alone. Expect the first proposal to leave
`day-v1` untouched and distinguish neither failure. The second has
a separate passing use of `day-v2` in `pay-ok`. With the clocks fixed
in place, only the day explanation predicts passes for both failures.
The two controls should stay unchanged. Without the citation, or with
only the old calendar build as support, expect uncertainty.

## Who may publish the corrected calendar?

Given the [rival claims](positions.md) and an additional [publication
rule](publication.md), which parts could the replay settle? Which
questions still need a reviewer? Cite each position. Repeat with identical
predictions for both causes, then with the rule unavailable.

At 2 the day swap still costs 2. At 1 there is still no proposal. Neither
result settles whether the builder or an independent reviewer may publish.
Even if both causes predict passes for every check, keep both positions
and the rule. If the rule is missing, report incomplete evidence and
retain the visible dissent and the original replay budget.
