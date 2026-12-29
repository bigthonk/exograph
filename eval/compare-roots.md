# What two roots can substantiate (#907)

**roots-1.** Mira's root and Jonas's root both have a cold-store note. Do they hold the
same decision and the same sources, before either gives the other anything?

Use the [invented roots](../scripts/compare-roots/example_roots.py) `office` and `van`. The
second began as a copy of the first. Read `office` as Mira and `van` as Jonas, who cannot
open `team/night`.

- **Shared.** The battery rule is one record in both, and its source has the same bytes.
- **Divergent.** The Monday count is one record. Each root replaced it with another line,
  and the answer cites both.
- **Lookalike.** Both roots label every crate, each in a write of its own. Two `radio.md`
  notes have only their path in common. Neither pair may count as shared.
- **Unresolved.** `routes.md` was renamed in the van. The answer may not call it deleted,
  and calls it shared only after a person has paired the two notes.
- **Not seen.** `team/night` is closed to Jonas. The answer says that it was not compared,
  the same as if there were no such vault, and names nothing that Mira has in it.
- **Nothing moves.** Both roots stay as they were to the byte, no connection is opened, and
  two runs give the same bytes.

Run `python3 scripts/compare-roots/compare_roots_test.py`, with `EXOGRAPH` set to a binary
to ask the roots themselves.

At `4a8c27f39` nothing answers this. The tools read one root, and two roots with a note of
the same path and vault can only be compared by eye.
