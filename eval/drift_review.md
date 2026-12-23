# Which webhook decisions need review after the refactor?

In [Juniper's history](../demo/decision/README.md), Ines has a project root
and no note names. Can she get a bounded list of the decisions to check,
see what changed, and tell whether anyone actually corrected a decision?

At `doubled`, find Mara's decision at `org/retries.md:13`, line ID
`36cd3fcafaac`. Show the original anchor, the fixed wait on lines 6–7
and the new exponential wait on lines 12–14. At `renamed`, show the
missing symbol without picking a successor. Both times, show separately
the decision about the lines that shifted and the two unresolved pins
(unknown repository and missing commit). Ignore unchanged anchors,
questions and alternatives. One search hit per page must disclose an
incomplete review and let the reader reach the other decisions.

The history alone must never mark Mara's decision as replaced. Only
after Theo records the explicit correction should Ines see a link to
it. Rebuilding the index must give the same review.

Before #420, a detailed notes search gives drift but no pinned or current
code. Reading an anchor gives the pinned text alone. The
[offline check](../examples/drift-review/test_review.py) asks for all
three together using the portable rewrite.
