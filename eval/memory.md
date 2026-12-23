# Offline launch handoff

**Question** — With only an installed binary and Git, can a fresh session tell
which launch date is current, who decided it and why?

Use the synthetic [v1 replay](../demo/memory/replay-v1.json). The two clients
are simulated agents acting for Alice. Each event represents one observation
in her private launch note, in append order. Alice writes as herself. Scout
reads the plan and infers a possible reason. Alice changes the day without
confirming the reason. Relay opens a fresh session with no transcript. For a
single client, open a fresh Scout session instead.

For a tool replay, give both agents the fixture's `owner` and use that
identity as `--for` on their calls. Write as Alice without `--for`. Use
`note_append` with the given vault and note, supplying the title on creation
and the latest checksum on subsequent writes. After Alice's first write
creates her vault, copy `source.text` to `source.note` under that vault.
Have Scout read both the plan and the checklist. The checklist says the
review is pending, leaving its effect on the launch unknown.

Send each event's category, text, provenance and either `unsourced` or
`sources` as one observation. For the correction, append a space and
`[[Launch#^<line id>]]` to its text, using the line ID returned for the
event named by `supersedes`. Check that each event's sentence is present
in its own returned line, which also includes the server's stamp and tags.
For a replay using one-shot calls, run `exograph sync --root <demo-root> --no-fetch`
after writing. In a new session search notes for `launch`, then use `read`
with `verbosity: detailed` for the matching note. Follow the citation to
check exactly what the checklist says.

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
Run `cargo test --locked --test demo` to compare the built command's live
results to the fixture, including the control and the same-client route.
