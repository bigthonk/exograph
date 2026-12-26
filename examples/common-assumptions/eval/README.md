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
