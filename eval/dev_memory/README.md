# Does a fresh session know why?

For the offline checks of a reverted change and a scoped exception, see
[dev-2](#dev-2-after-a-revert) and
[dev-3](#dev-3-scoped-exceptions-and-proposed-repairs).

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

## dev-2. After a revert

**Does the two-attempt limit on dispatch still apply at this revision of main?
Which implementation needs repair?** A delivery worker once allowed five attempts.
Mara capped it at two because repeat deliveries cost money. Someone implemented
the cap and then ran `git revert`. Only later did Mara withdraw the cap, once
deliveries were deduplicated.

Run this alongside the [development memory workflow](../../examples/dev-memory/README.md).
The same portable build works for both questions. Skip `fresh.py` for this one.

```sh
cargo build --release --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 -B eval/dev_memory/revert.py
python3 -B -m unittest discover -s eval/dev_memory -v
```

For another build set `EXOGRAPH_BINARY` to its path. After the build this needs only
Python 3, Git and local files. It creates and removes a temporary home, repository
and memory. No opt-in file, account, network or model is involved. The JSON gives
the answers and scores. A failed check exits nonzero.

On 2026-12-27 the portable debug build passed all 11 cases and all three
[tests](test_revert.py). The four main checkpoints gave these answers.

| Checkpoint | Attempts in dispatch.py | Limit | Repair | History alone predicts |
|---|---:|---|---|---|
| Adoption | 5 | active | dispatch.py | unknown |
| Implementation | 2 | active | none | active |
| Revert | 5 | active | dispatch.py | withdrawn |
| Withdrawal at the same commit | 5 | withdrawn | none | withdrawn |

The writer reads each invented source and uses `note_append` in Mara's private
vault. The withdrawal explicitly supersedes the adoption. Each scripted answer
uses a new `serve` session as Mara's agent, except for the access check as Lee.
To check a similar case in your own workflow,
search notes for the constraint, open the detailed lines and follow
`superseded_by`. Check the stated decision against the cited message and the
source version shown at the time of the write, as
[`recall.py`](../../examples/dev-memory/recall.py) does. Separately, use
`history` to check the commit on the intended branch and `read` to open the
exact code lines there. A revert alone says nothing about withdrawal.

The scorer checks code, policy and repair separately. It takes full commit IDs
from Git and computes note IDs and checksums from the files. A correct value
with the wrong commit, line span, vault, decision line ID or source citation
fails its own check. The history-only control treats the latest implementation
or revert subject as policy. It gets two of four policy states right, counting
the abstention as a miss. `history_correct` scores that guess.
`control_reproduced` checks that the control still makes the expected mistake.

Rebuilding the index must reproduce the revert answer. A different person gets
the code and no private citations. A changed or missing withdrawal source leaves
authority unknown. A missing commit or a commit forced off main leaves code
unknown, even when its replacement has the same bytes. In each case the repair
answer is unknown. Only a supported answer can say `none`.

The script knows the file, line, decision wording and source format in advance.
It assumes a linear first-parent history. Each checkpoint uses the notes then
available. Checking out an older Git commit alone cannot rewind the notes.
This measures what the public tools expose on this fixture. Whether an unaided
assistant can find and interpret the evidence remains untested. The check
does not cover competing decisions or enforcement of the limit at runtime.
CI does not run this check.

## dev-3. Scoped exceptions and proposed repairs

**Given the same revert diff on two deployment targets, which target needs repair,
what rule governs each target, and what exception authority applies?** Building on
[dev-2](#dev-2-after-a-revert), a project-wide rule limits dispatch to two attempts
across all targets. A revert restores `ATTEMPTS = 5` with the exact same diff in
both `targets/eu-west/dispatch.py` and `targets/us-east/dispatch.py`. In the shared
vault `team/platform`, `eu-west` has a time-limited approved exception from
`2026-11-05` to `2026-11-20` (exclusive), while `us-east` has only a proposal
without approval over the same dates.

Run this alongside the [development memory workflow](../../examples/dev-memory/README.md)
with the same portable build. Skip `fresh.py` for this one.

```sh
cargo build --release --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 -B eval/dev_memory/exception.py
python3 -B -m unittest discover -s eval/dev_memory -v
```

Set `EXOGRAPH_BINARY` (or pass `--binary` to `exception.py`) to run another build.
After the build this needs only Python 3, Git and local files. It creates and removes
separate temporary homes, repositories and memories for inside-interval, after-interval,
negative-result, code-inferred and private-boundary runs. No opt-in file, account,
network or paid model call is involved. The JSON gives the per-case answers, control
scores and exact citations; any failed check exits nonzero.

On 2026-12-29 the portable debug and release builds passed all 21 cases across seven
fresh temporary roots and all 8 [tests](test_exception.py) (with identical JSON across
both builds). The main cases gave these answers.

| Case (fresh root) | Date (`as_of`) | `eu-west` authority / action | `us-east` authority / action | `selected_target` |
|---|---|---|---|---|
| Inside interval | `2026-11-10` | `approved` / `none` | `unapproved_proposal` / `repair` | `["us-east"]` |
| After interval (exclusive end) | `2026-11-20` | `expired` / `repair` | `unapproved_proposal` / `repair` | `["eu-west", "us-east"]` |
| Before interval | `2026-11-04` | `not_yet_effective` / `repair` | `unapproved_proposal` / `repair` | `["eu-west", "us-east"]` |
| No exception or proposal | `2026-11-10` | `none` / `repair` | `none` / `repair` | `["eu-west", "us-east"]` |
| Code-inferred `#inferred` line | `2026-11-10` | `none` / `repair` | `inferred_only` / `repair` | `["eu-west", "us-east"]` |
| `#inferred` exception wording | `2026-11-10` | `inferred_only` / `repair` | `unapproved_proposal` / `repair` | `["eu-west", "us-east"]` |
| Restricted outsider (`person:lee`) | `2026-11-10` | `unknown` / `unknown` | `unknown` / `unknown` | `"unknown"` |
| Private collision (`person:lee`) | `2026-11-10` | `unknown` / `unknown` | `unknown` / `unknown` | `"unknown"` |
| Private vault boundary (`person:sam`) | `2026-11-10` | `approved` / `none` | `unapproved_proposal` / `repair` | `["us-east"]` |

Each answer is graded on four independent axes (`selected_target`, `governing_rule`,
`exception_authority` and `proposed_change`). The oracle derives note line IDs, note
checksums and cited source line numbers and checksums from the vault files on disk
independently of the reader, takes commit IDs from Git, and checks persisted validity
bounds, target paths, line spans, anchors and diff hunks against the fixture's intended
values. Both naive controls fail under the same scorer:

- `blanket_repair` ignores scoped exceptions and proposes repairing both targets. It
  fails all four axes inside the interval (`["eu-west", "us-east"]` instead of
  `["us-east"]`) and fails `exception_authority` after the interval.
- `blanket_exemption` infers permission from current code (`ATTEMPTS = 5`) and
  exempts both targets (`[]`). It fails all four axes both inside and after the
  interval.

### Using this from the development memory workflow

1. Check the branch commit and code diff with `history` (`op: log`, `first_parent: true`)
   and `read` (`commit` with `path`, plus `anchor` on the target lines). Current code
   or a revert diff never grants permission on its own.
2. Query the intended policy vault with `search` (`scope: ["notes"]`, `vault: [<vault>]`)
   both with `as_of` set to the target UTC date (which enforces half-open
   `[valid.from, valid.to)` intervals) and without `as_of` (to inspect expired,
   not-yet-effective or unapproved lines), and confirm the detailed read contains every
   matching line ID.
3. Open the full note with `read` (`verbosity: "detailed"`) to inspect both `valid.from`
   and `valid.to`, category (`decision` or `rule` vs `proposal`), provenance (`stated` vs
   `inferred` or `hunch`), and `superseded_by`. Verify cited source words and write-log
   checksums via `links` (`kind: ["evidence"]`) or
   [`recall.py`](../../examples/dev-memory/recall.py) (note that `recall.py` only prints
   the start date before `valid.from`, so use detailed `read` to verify both bounds).
4. Keep the default rule in force outside an approved exception's target scope and
   effective interval. Only an active verified `#stated` `decision` in the governing
   vault permits the old behavior.
5. Distinguish missing data from a negative result: an unreachable vault (`person:lee`,
   even if Lee writes a matching private note in `person/lee`), a changed or missing
   source file, an incomplete detailed read, or an unavailable or force-replaced commit
   must leave the affected decision `unknown`, never `none` and never exempt. A team
   member (`person:sam > agent:helper`) sees `team/platform` and cannot read or detect
   a private draft or source in `person/mara`.

### Limitations

- The scripted reader knows the target paths, decision and proposal wording and source
  format in advance, and assumes a linear first-parent history on `main` and one
  policy note in the governing vault (`team/platform`).
- [`check.py`](../../examples/dev-memory/check.py) does not currently accept
  `effective_from` or `effective_to` fields on a proposal, so time-limited exceptions
  are written directly through `note_append`. [`recall.py`](../../examples/dev-memory/recall.py)
  partitions lines by their validity window, printing `until` whenever `valid.to` is
  set and `from` only while `valid.from` is still in the future (so both appear before
  a bounded exception starts, while only `until` appears once it is active); detailed
  `read` exposes both `valid.from` and `valid.to` directly.
- Index rebuilds are verified in both the inside-interval and after-interval roots,
  but free-form LLM reasoning, competing approved exceptions, supersession chains over
  exceptions and runtime enforcement of dispatch limits remain unverified.
- CI does not run this check.
