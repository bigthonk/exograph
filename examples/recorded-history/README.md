# Which refund limit did the record support on 20 February?

Harbor wrote down a change on 10 March that applied from 16 February.
Compare **today's evidence** for 20 February with **the lines stamped through
20 February** for that same day. The first gives €80 and the second €50.

## Try it offline

Use Python 3.11+ on a POSIX system and the portable Rust rewrite. Run from the
repository root. The [time axes evaluation](../../eval/time_axes/README.md)
creates a corrected copy of its invented vault in a new directory.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
export EXOGRAPH=rattle/rust/target/debug/exograph
python3 eval/time_axes/run.py --binary "$EXOGRAPH" --keep target/harbor
python3 examples/recorded-history/history.py --binary "$EXOGRAPH" \
  --root target/harbor/root --as person:alice --vault team/harbor \
  --note decisions/harbor-refunds.md --effective 2026-02-20 \
  --recorded-through 2026-02-20 "refund limit"
python3 examples/recorded-history/test_history.py -v
```

Repeat the question with a different cutoff. Both dates are required, in
`YYYY-MM-DD`. The write cutoff includes the entire local day on the stamp.

| Effective day | Recorded through | `current_evidence` | `recorded` |
| --- | --- | --- | --- |
| Feb 20 | Feb 20 | €80 | €50, line `0ca6a6b41913` |
| Feb 20 | Mar 9 | €80 | €50, still open |
| Feb 20 | Mar 10 | €80 | €80, line `c850201323f6` |
| Feb 15 | Mar 10 | €50 | €50, ends Feb 16 |

## Read the answer

Each side has its own `state`. In a `current` answer, read the quote and line ID
in `current[0]`. Check `written` beside `from` and the exclusive `to`. A
`disputed` answer keeps the alternatives. `previous` gives only history.
For `unknown`, read `reason` and withhold judgment even if lines are listed.
The program prints JSON including uncertainty on success. Invalid arguments
exit with status 2.

Give words from an observation in one exact derived note path. Use words from
the earlier line. Searching for “80 euros” alone gives no February match,
since only the March correction uses those words. The
[current-answer resolver](../current-answer/README.md) follows replacements,
objections and endorsements within the vault, even across notes and changes
of wording. Its matching rules, provenance checks and limits apply. A source
reference cites what the observation says. The command does not verify the
passage, interpret withdrawals in prose or check code drift.
`leads_only` means there were partial matches. The command omits these leads.
Try words from a single observation.

**What this can establish** is which surviving observations carry qualifying
write days and which of them support a decision. It assumes the stamps are
accurate, including the hand-written ones in Harbor. It cannot prove the
contents of an earlier vault, when a line first arrived, what anyone saw or
what they knew. It does not implement the [proposal for verified UTC
instants](../../docs/decisions/2026-12-23-knowledge-at-time.md).

- `missing_write_day` means a match, a review of relevant evidence or its
  target lacks a full write day. No observation, source or file date fills it in.
- `same_day_order_unknown` flags multiple related observations stamped on
  the same day. There is no within-day cutoff or last-writer tie break.
- `missing_or_edited_target` flags a review whose target cannot be resolved
  in today's evidence.
- `missing_or_edited_history` withholds the historical result if a review
  lacks its target or logged text has disappeared. Either can signal an edit.
  This check is conservative across the selected vault. An unrelated broken
  review or an abandoned write can also block an answer. Unlogged edits,
  moves and deletions can go undetected. No deleted text is recovered.
- `incomplete_evidence` warns about missing provenance, an unresolved
  source or a line with neither source nor code anchor.
- `code_not_checked` means the command found a code anchor. Both views
  preserve the citation and omit `drift` and `has_source` because the
  offline copies contain no repositories.
- An inaccessible or absent note gives `not_found`. Incomplete reads,
  damaged files or failed checks give `unknown`. None establishes absence
  of a decision. For `server_unavailable`, check the binary, configuration
  and caller chain. The server can refuse to start for an unknown identity.

## What runs

Use a trusted local launcher and binary, as for `exograph serve`. Repeat
`--for` for earlier identities in chain order. The command first checks
`status` for the chain under today's configuration in a private temporary
root. It reads only the selected permitted vault. If repositories are configured,
it uses `repo remove` on a scratch config and checks that only the repository
list changed, so the servers have nothing to fetch. Use `[[repo]]` tables.
The portable CLI refuses to edit nonempty inline repository arrays. Each
repository command and server session has a two-minute time limit.

The command stages Markdown and author records, with no source indexes,
credentials or Git directories. It checks write logs for missing rows locally.
The first server copy supplies today's answer and the parsed observation
locations and stamps. In a separate copy, excluded rows become blank lines.
A fresh index recomputes every link and validity range before the same
resolver answers again. Historical citations retain physical line numbers
in the surviving files and omit synthetic checksums. Titles, author records,
permissions and source availability reflect the present.

Use small, quiescent roots. The command checks inputs again before returning,
without locking writers. Concurrent changes that revert between reads can
escape detection. It refuses a symbolic link as the root or during the vault
walk, invalid UTF-8, files over 8 MiB, more than 64 subdirectories in a path,
and snapshots over 1,000 files or 32 MiB. Each derived note must fit in 20 reads of up to 400 lines
each, even when unrelated to the question. A resolution can read at most
200 observations. Private scratch directories under `/tmp` are removed on
normal exit. The tests compare source bytes, entries and change times around
each invocation, even with the temporary directory environment set to the
source root.
