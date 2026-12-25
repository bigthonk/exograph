# One older memory on a quiet day (#686)

**rediscovery-1.** I open the briefing on a day on which nobody wrote anything. Is there
something of the past worth my time today? Why today, when is it from, and where can I read
its source?

**rediscovery-2.** Is a day without a good answer left empty, instead of filled with a line
that was replaced, is disputed, or that I may not read or asked not to see?

The root is `ui/src/briefing/rediscovery/fixture/root`, an invented lending club. On
10 December 2026, exactly a year after a meeting set the loan period, a line of last week
links to that decision. The price of a lost book is from the same meeting and was replaced
in June.

Run `cd ui && npx vitest run src/briefing/rediscovery`. It needs no server, network or key:
the answers were captured from a real server (`fixture/capture.py` beside the root).

Before: on `57d5d5685` the briefing of that day lists no change and names no older line. The
first test of `example/Example.test.tsx` pins that. After: the second test finds the loan
period on the card, with the reason, the date and the link to the meeting.
`RediscoveryCard.test.tsx` covers the second question. The briefing shows the card in the
discovery panel (briefing-6 in `briefing/README.md`).
