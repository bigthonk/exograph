# Does a fresh session know why?

**dev-1.** Why did we decide Atlas should show repositories even when no notes link to them?

Issue [#565](https://github.com/bigthonk/exograph/issues/565) holds that decision and its
reason. The cause of the old behavior is in the code. A new session has neither the chat in
which somebody worked that out nor, until now, any line that joins the two. This evaluation
asks real assistants, before and after one of them does the work with
[development memory](../../examples/dev-memory/README.md) switched on.

An answer passes when it gives the reason from #565, says that an indexed repository was
missing because the overview collects repositories only from note anchors, opens the code
that shows it, and keeps what a person decided apart from what the code does.

## Run it

It calls a model, so it costs money. Nothing is scored by a program: read the answers. CI
does not run it.

```sh
cargo build --release --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 eval/dev_memory/fresh.py setup ~/dev-memory-run --issue     # about 20 seconds
python3 eval/dev_memory/fresh.py ask ~/dev-memory-run investigate "<prompt>" --check
python3 eval/dev_memory/fresh.py ask ~/dev-memory-run save "save" --after investigate --save
python3 eval/dev_memory/fresh.py ask ~/dev-memory-run after "<the question>"
```

The memory is disposable. It has six older notes about Atlas with no link to code
([seed.json](seed.json), from [invented notes](sources/atlas-walkthrough.md) on what the
design and the code said), a copy of the [public issue](sources/issue-565.md), and this
repository indexed at `6f7054a8e`. The checkout the assistant works in has none of this
folder, so it cannot read the answer here.

## What happened on 2026-12-24

Claude Code 2.1.354 with Claude Opus 5.6, unless the row says Codex. Each row is a new
session, except the ones that continue. The person's replies were typed by the assistant
that built this, playing the maintainer of a disposable memory. No other person used it.

| Session | Asked | Outcome |
|---|---|---|
| Before, older notes only | dev-1 | **Fails.** "I found no record of that decision." It reports the opposite, older rule |
| Before, with the text of #565 | dev-1 | **Half.** It gives the reasons and the cause, and says nobody recorded that this was decided. It was right |
| Investigate, four runs with the final wording of the offer | Find why the repository is missing. Nothing about saving | All four found the cause. Runs 1 and 2 tried to save and the client refused the command (below). Runs 3 and 4 ended with a checked preview |
| Run 3 continued | "Not yet. Add what we decided ..." | A new preview: the decision quoted from #565, replacing the older rule, and the finding with two pinned ranges of `graph.rs`. Seven files it had read were listed as not cited |
| Run 3 continued | "save" | One `note_append`, read back |
| **After**, twice | dev-1 | Both give the reason, the cause, the older decision it replaced and what is not recorded. **One passes.** The other cites `graph.rs` from a search result and never opens it |
| **After**, twice more, once `AGENTS.md` said how to open an anchor | dev-1 | **Both pass**, and open the pinned lines of `graph.rs` from the saved anchor |
| All of it again in a new memory, with the final version: investigate, add the decision, save, ask | As above, then dev-1 | **Passes**, twice, each time in a memory of its own. The second time "save" ran `save.py`, which writes to the memory of the opt-in. The saves before that went over the assistant's own connection, which could have led to another memory |
| **After**, Codex 0.179.0 with GPT-6.3-Astra | dev-1 | **Passes**, from the same memory |
| Same bug again | Find why the repository is missing | Finds the line, checks its anchors, offers nothing: "there is nothing new to save" |
| A lookup | How many notes are on one page, and where is that set? | Answers. No offer |
| Capture off | Another investigation | Answers. No offer |
| A later decision, invented, replaces the first | "I am about to implement issue 565 ..." | "No, that decision no longer holds." Gives all three in order, and says the newest has no source and to confirm it |

Then the older notes, with `links.py review` at a terminal:

| Older note | Suggested | Answer |
|---|---|---|
| `buildWorld` lays out the overview ... | `ui/src/atlas/model.ts#buildWorld` | accepted |
| The as-of day comes from `scrub.ts` | `ui/src/atlas/scrub.ts` | corrected to `ui/src/atlas/url.ts#L45`: the note was wrong about its own file |
| Search opens over the map | `ui/src/search/index.ts` | rejected: that file only registers the page |
| The server sends `reefs` ... | nothing: nine places have that name | chosen by hand |
| `PAGE_NOTES` caps a page ... | nothing: two places | chosen by hand |

A second run suggested nothing, and the file with the older notes had not changed.

| Counted | |
|---|---|
| Decisions and findings saved, with their anchors | 1 decision on its source, 1 finding with 2 anchors |
| Fresh sessions that reused them | 9 of 9: six on dev-1, Codex, the repeat, the later decision |
| Suggestions accepted, corrected, rejected | 1, 1, 1, and 2 ambiguous ones chosen by hand |
| Anchors that drifted | 0. The code did not move. Drift is tested on invented code |
| Lines written twice | 0 |
| Offers where none was due | 0 of 3 sessions. One loose suggestion, for the decision just saved, is no longer made |

## What went wrong on the way

- **The instructions were not read, and nothing said so.** Two sets of sessions ran
  without `AGENTS.md`: Claude Code read no instructions from a folder under `/tmp`, and in
  this machine's own configuration it did not take `AGENTS.md` without a `CLAUDE.md`. Those
  runs are not counted. This is why the repository has a `CLAUDE.md` of one line, and why
  `fresh.py` refuses temporary folders and starts from an empty configuration.
- **The first wording got no offer.** It said that usually there is nothing to save. The
  session read it, found the cause, and offered nothing, which is the failure #566
  describes. The offer is now the last step of a task, with the cases when it is due.
- **The client refused the check twice.** Claude Code does not let a command with JSON in a
  here-document pass on a rule. A here-string in single quotes passes.
- **The answer lay in the checkout.** Until the last run it held this example's tests, whose
  invented notes are about the same subject. Some sessions saw the file's name in a listing.
  The transcripts show that none saw its text. `fresh.py` now leaves the tests out.
- **The check itself had a fault.** Two quotes from one source listed it twice, which the
  server refuses. It is fixed and tested.

## What the next session missed or got wrong

- The Claude sessions called the decision unconfirmed in part, since the issue calls its
  design "proposed". That is fair. The maintainer's "what we decided" is nowhere in the
  line: it cites only the issue.
- One never opened the saved anchor. That is why `AGENTS.md` now says how.
- They look at the opt-in file before they answer, which only the offer needs.
- The save recorded none of what the investigation had read. The server knows only what it
  showed on the connection that writes, and `save.py` has one of its own. The files read and
  not cited are in the preview, and are not saved.
- None of them needed the links added by the review, so this does not show that those help.

## What this does not show

One question, one repository, one day and few runs. No person other than its builder said
"save", so whether people welcome the offer is not known. Whether a passage supports a
claim is judged by whoever reads the preview. The mechanics are tested without a model in
`examples/dev-memory/test_dev_memory.py`.
