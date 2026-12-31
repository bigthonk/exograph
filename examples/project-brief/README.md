# What changed while you were away

You come back to a project after a week, or an assistant starts on it with no history. This
prints one short page: the change that bears on the next step, what held before it, the source
that says so and what is still open. It is a separate command and an optional MCP tool. It only
reads, through `search`, `read`, `links`, `history` and `status`. Exograph's eight tools stay
as they are, and nothing here is installed or switched on by default.

It takes up the first question of [eval/continuity](../../eval/continuity/README.md), "What has
changed? The most important first", which no tool answers in one call today, and the first
three questions of the [daily briefing](../../eval/briefing/README.md), whose answers so far
only a person at the web UI can see.

## Try it

Use Python 3.9 or later, Git and the portable Rust rewrite, from the repository root. The
sample is an invented museum with 300 routine commits. The second command makes the folder
`target/lantern` and stops if it is there already.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 examples/project-brief/sample.py target/lantern --binary rattle/rust/target/debug/exograph
python3 examples/project-brief/brief.py --binary rattle/rust/target/debug/exograph \
  --root target/lantern --as agent:relay --for person:omar \
  --vault team/guide --repo example.test/lantern/guide --since 2026-03-09 --on 2026-03-16
```

The page leads with "The guide leads along tours without stairs", quotes the message in which
Ines decided it, shows the shortest tour as what held before, and warns that the next step
still rests on that. Add `--json` for the same page as data.

| Option | Meaning |
| --- | --- |
| `--vault`, `--folder` | The project: one vault, or one folder of it |
| `--repo` | Count this repository's commits. Repeat it for more. Commits are never ranked |
| `--as`, `--for` | The caller, as for `exograph serve`. The server decides what it may read |
| `--since` | The first day of the period. The day you were last there is a good choice |
| `--on` | The evidence cutoff, that day included. Default: today. Lines written later are left out |
| `--expand ID` | One item in full: the line as written, its checksum, sources, objections and what replaced it |

## For a fresh assistant

Add this to the client's MCP configuration to opt in. Make the paths absolute if the client
starts elsewhere.

```json
{
  "mcpServers": {
    "project-brief": {
      "command": "python3",
      "args": ["examples/project-brief/server.py",
               "--binary", "rattle/rust/target/debug/exograph", "--root", "target/lantern",
               "--as", "agent:relay", "--for", "person:omar",
               "--vault", "team/guide", "--repo", "example.test/lantern/guide"]
    }
  }
}
```

It offers one read-only tool, `project_brief`, with `since` and, if wanted, `vault`, `folder`,
`on` and `expand`. The caller and the repositories are fixed at launch. Each question starts a
new `exograph serve` and ends it, so a new session gets the same page from the same record, and
lost access counts at the next question. Questions are answered one at a time and a running one
cannot be cancelled. A server still running after 60 seconds is stopped, and a question it has not
answered by then fails. When the server fails, the answer says so without its diagnostics, which
can hold paths.

## What comes first

No model and no score. Only a line that counts as a person's decision can lead. Among those,
in this order:

1. **The next step.** Next steps are the open `[next]`, `[todo]`, `[task]` and `[action]` lines that
   count as a person's word. First comes a change that such a line links to by its line id, or that
   replaced what such a line links to, however far back. The server resolves the links, and one to
   a line that was edited or moved counts for nothing. A decision that holds again counts the same
   way for a step that links to what stood in its place when the period began. A plan that was
   called off before its first day replaced nothing: the line that calls it off takes over the plan
   alone, not the steps of what the plan was to replace. Then a change whose note holds a next step
   or is linked from one. Then the rest.
2. **What it is about.** A `[goal]`, `[mission]`, `[rule]` or `[policy]`, or a replacement of one.
   Then a `[decision]`, a question or an objection. Then a replacement of anything else.
3. **Its shape.** A replacement, then something that ended with nothing in its place, then
   something new or in force again.
4. **Its day**, newest first and one without a day in the period last. Then its note and line number.

`why_here` says which of these applied. Commits, checks, inferences and other vaults never enter
into the order, nor does what a line only claims to replace. A person's line that replaces nothing
but a next step is progress, counted under `steps`. Somebody's guess that a step is done is
`unconfirmed`, and the step stays open.

## The words on the page

| `basis` | A line gets it when |
| --- | --- |
| `review` | The expanded `[endorsed]` line begins with Dismissed or its words cannot be verified. It confirms nothing |
| `human` | It is `#stated` and written by a person, or by an agent that cites a source under `sources/` or marks it unsourced (the owner said so). Or a person endorsed an inference |
| `inference` | It is `#inferred`, `#hunch` or has no tag |
| `check` | Its category is `check`, `test`, `ci`, `build` or `benchmark`, or an agent wrote it and every source it cites was written by a machine |
| `unverified` | An agent says `#stated`, but no source could be opened, the message it cites is not there or was not read to its end, the source is longer than the 2,000 lines read and no message is cited by number, or it is not clear who wrote the source |

A machine wrote a source when its frontmatter has `origin:` or `type:` with one of the words
`automation`, `automated`, `ci`, `check`, `build`, `bench`, `benchmark` or `bot`, or when the cited
message begins with one of them and a colon (`ci: ...`) or with `commit <id>`. Messages are found by their number at the start of a line, `m3 Ines: ...`. Without a number cited,
a source counts as a machine's if every line of it begins that way.

It is not clear who wrote a source, and it then supports nobody's word, when

- its `origin` or `type` is not a single word, such as `GitHub Actions` or a list. A value that
  goes on in an indented line below is not one either,
- its `origin` is a word other than those above and `person`, `people`, `human`, `call`, `meeting`,
  `chat`, `conversation`, `thread`, `email`, `mail`, `letter`, `interview`, `note` or `document`,
- only some of its lines begin as a machine's do, and no message is cited by number.

**A passing check is no approval.** A check replaces nothing but another check. An inference does
not replace what a person decided. Only a `human` line that points at a `[question]` or a next step
closes it: a person who corrects a check has not answered what the check claimed to answer. Such
claims are listed under `unconfirmed` with what still stands, and under the question as
`not_an_answer`.

| `state` | Meaning |
| --- | --- |
| `changed` | There is a lead |
| `waiting` | No decision changed, but something is unconfirmed, starts later or was newly asked |
| `quiet` | None of that. The page holds counts and the newest check and step, whatever the number of commits and passing checks |
| `incomplete` | Nothing was found, and something that could hold a decision was not read |

Times follow the [briefing in the UI](../../ui/src/briefing/README.md). `late` was written down in
the period and applied before it. `effective` was written down earlier and applies since the period.
What starts after the cutoff is only under `not_yet_in_effect`, with what holds until then.

A line whose own dates are old is news too if it stands differently at the cutoff than on the day
before the period. `confirmed` was an inference until, in the period, the word of a person came to
stand behind it. `lapsed` lost that word, for example because it was given until a day. It is
listed under `unconfirmed` also when an inference has replaced it since, with `replaced_by`, and a
plan that lost it under `not_yet_in_effect`. `restored` is in force or open again, because what had
replaced it no longer counts.

`previous` is what held on the day before the period, by the lines written up to that day, with the
`basis` it had then, and `lapsed` if a person stood behind it then and no longer does. For a line
that holds again it is what stood in its place. `also_replaced` gives the ids of what else a line replaced: lines that came
later, plans that never took effect, and claims that had not displaced what they say they replace.
`still_stands` gives what a line, or a line it corrects, only claims to replace. `disputed` means
that a `human` objection is open, or that two decisions that hold go back to the same line and
neither replaces the other. The page then picks no winner. What replaced a line is no rival of it.
A line named under an objection or a question has a `status` if it does not hold on the day of the
cutoff, and `starts` with its first day if it holds only later.

`coverage` gives the lines read, the categories that were not read with their counts, every gap,
and what was written after the cutoff. A list keeps three entries, or 50 in an expanded item,
and says how many it left out. An expanded item gives the same scope and cutoff, and under `gaps`
what was not read on the way to it, with the notes that the server could not read.

## Measured

`python3 examples/project-brief/compare.py --binary rattle/rust/target/debug/exograph` makes the
sample in a temporary folder, asks the real server and prints this table (26 December 2026,
debug build, Linux). The eight facts are ours, and the notes were written to hold them.

| First page | Calls by the assistant | Calls to Exograph | Bytes | Facts of 8 | Bytes until all |
| --- | --- | --- | --- | --- | --- |
| This brief | 1 | 15 | 3,853 | 8 | 3,853 |
| Commits and lines, newest first, cut at as many bytes | 5 | 5 | 3,853 | 0 | 28,141 |
| One `search` for decisions, questions and steps since the day | 1 | 1 | 7,519 | 6 | never |

The feed is one that no tool gives: we merged it. The number of commits decides its size. The
single search is the fairer rival. It misses what held before and the step that rests on it,
because both were written down before the day. It shows the other lines without saying which
starts later, is late or is only a check, and that is not counted against it. This measures what a page
holds, not whether an assistant acts better on it. No model was run.

## Where it fails

`test_limits` holds the first three of these in place.

- A change that is only in a call or a chat, with no line about it, is not noticed.
- Two decisions that contradict each other without a `[contradiction]` or `[supersedes]` line
  both stand. So does a question answered by a line that does not point at it, or that points only
  at somebody's guess about the answer.
- An agent that writes `#stated` and cites a person's message counts as recording a decision,
  even if the message says something else. The page quotes the message so that you can tell.
- A machine's report that says nowhere that it is one counts as a person's source.
- If no next step links to anything, the rule falls back to goals before decisions. The lead may
  then have little to do with your task. `why_here` says so.
- With `--folder`, replacements of its lines and objections to them count from the whole vault, but
  next steps and questions of other folders do not.
- One vault at a time. Decisions about the project in `org` or in a personal vault are not looked for.
- `--on` in the past is today's record without the lines written later. Edits and removals since
  then do not show. A line without a day of writing is counted, not placed.
- The first 3,000 lines of the read categories, 40 sources and 60 pages of links are read. Past that
  the page says what is missing, and the lead may be wrong. Of a source the first 2,000 lines are
  read. A longer one supports a person's word only through a message cited by number.
- The people behind lines are as the notes state them. Local stdio proves no identity.

## Test it

The tests use temporary roots, a local Git repository and no network. CI does not run them.

```sh
cd examples/project-brief && EXOGRAPH=../../rattle/rust/target/debug/exograph python3 -m unittest -v test_brief
```
