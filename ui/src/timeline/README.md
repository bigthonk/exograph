# How a decision changed: the scrubber's comparison

**Evaluation question (#417).** What did we believe then, and when did we learn otherwise?

The case is the late correction of [`eval/time_axes`](../../../eval/time_axes/README.md)
(#396): a refund limit of 50 euros from 2 February 2026, raised to 80 from the 16th on a
call on the 13th, and written down only on 10 March. Its question `known-feb-20`, "On 20
February, which refund limit did the notes give for that day?", has no tool that answers
it: `as_of: 2026-02-20` gives 80, which nobody had written by then.

On `26e55b409` the Atlas at 20 February lists the 80 euro line alone. The 50 euro line is
filtered out of that day, so no pair is shown, and nothing says that the line shown is
dated after the day in view. `comparison.e2e.test.tsx` fails there at its first step: there is
no Compare button.

```sh
cd ui && npm test -- src/timeline
```
