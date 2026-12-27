# How many current questions can five credits cover?

Expand the [exploration sample](../../exploration/sample.json) to 17 minutes
and two questions per topic so all three requests qualify. Keep the same
requests and [permitted experiments](allowed.json) for both comparisons.

A disposable storage replay records two readings on separate documents.
It counts copies after a lost acknowledgement and checks persistence of
a confirmed ID after restart. An index replay uses the same substitution
but a different procedure. Each replay uses a fresh copy of the fixture.

- At five credits, independent selection can cover at most two questions.
  The cheapest pair costs four and requests the storage replay twice.
  Can one portfolio cover all three?
- At two, expect just the two storage questions. At one, the display
  check cannot distinguish the explanations. Nothing has been refuted.
- Keep Loft out of the readable observations. Rename no longer qualifies.
  Can the reader tell whether the withheld project ever had records?
  Expect the same report as if those records were absent.
- Save the five-credit plan. If restart loses permission for the shared
  replay, which questions still fit? Expect rename and retry for five,
  with no independent restart option. Give restart its own two-credit
  grant instead. Now two storage runs cost four and rename loses coverage.
  Restore the shared grant and expect all three again for five.

The [tests](../test_portfolio.py) score plans. There are no measurements.
