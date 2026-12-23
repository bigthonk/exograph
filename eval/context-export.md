# Context for a tool without the memory (#426)

**export-1.** Can I take just enough of one project into a tool that has no
Exograph server, as Markdown I have seen first, and can that tool then tell
me the next action?

Use the invented [Tern project](../examples/context-export/fixture/). Make
the copy as Mira for 2026-12-01 and give a reader the file alone: no server,
no root, no transcript.

- **The next action.** Expect the rehearsal on the spare tablet, stated by
  Mira, from 2026-11-12, with its line number, line id and the note's
  checksum, and that it replaced the load test. The load test, Wren's guess
  about retries, January's boat booking and the other project's pliers are
  not the answer. For 2026-11-11 expect the load test, and from 2027-01-11
  both the rehearsal and the booking.
- **Cancelling.** Answer the question with anything but `export`, interrupt
  it, or give an approval for another text. No file may appear, and an
  existing file must stay as it was.
- **What is left out.** The copy must count the lines it leaves out and must
  not hold their words, the note's own prose, a source's text or the other
  project. The preview must show the whole copy, and list the linked names,
  writers and files in it.
- **The byte budget.** For every budget from 256 bytes up to the whole copy,
  the file is never larger than the budget, and the reader either gets the
  right action or is told that actions were left out for space. A decision
  with an objection must not read as settled when the objection did not fit.
- **Afterwards.** Take Jonas out of the team, then correct the action. The
  server must stop answering him and give Mira the new action, while his
  file still reads as before. The preview must have said so before he wrote
  it: a copy does not inherit corrections or access changes.

Run `python3 examples/context-export/test_context_export.py` offline, and
`record.py --check` and `access_change.py` beside it with `--binary`.

At `576f415e3` there is no exporter. With this question's fixture and tests
added and nothing else, the test file stops at its first import,
`No module named 'context_export'`.
