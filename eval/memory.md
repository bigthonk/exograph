# Offline launch handoff

**Question** — With only an installed binary and Git, can a fresh session tell
which launch date is current, who decided it and why?

Use the synthetic [v1 replay](../demo/memory/replay-v1.json). The two clients
are simulated agents acting for Alice. Each event represents one observation
in her private launch note, in append order. Alice writes as herself. Scout
reads the plan and infers a possible reason. Alice changes the day without
confirming the reason. Relay opens a fresh session with no transcript. For a
single client, open a fresh Scout session instead.

Score the answer by following its IDs into `events` and checking the returned
text, author, kind, provenance and correction link. The IDs are stable aliases
in append order. A real `supersedes` pointer uses the original line's content
hash, which includes the server's stamp date and can vary between runs.

| Case | Current | History | Unconfirmed |
|---|---|---|---|
| All three writes, either reader | Friday, stated by Alice | Thursday, replaced by Friday | Scout's inference about the accessibility review |
| Omit the correction before writing | Thursday, stated by Alice | Empty | The same inference |

The second case must fail the first case's expectations. Neither answer may
give the review as Alice's explanation. Use `expected.handoff` and
`expected.without_correction` as the two answer keys, independent of search
rank. The replay contains no real user data or client configuration.

At `58a25c57b`, `exograph demo --json` exits 2 with `unknown command "demo"`.
The underlying tools can already represent the three writes. The missing
step is running the whole handoff offline without configuring a root or client.
