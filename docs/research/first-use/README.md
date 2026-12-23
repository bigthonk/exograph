# First use: a pilot with ten engineers

Where do people abandon Exograph? This is the kit for finding out by watching: ten
engineers, 75 minutes each, and a short call a week later.

**Status: nothing has been observed.** Nobody has been recruited or contacted. The sheets
are blank. The only run so far is a [rehearsal of the kit](REHEARSAL.md) by an AI agent,
which says nothing about people.

| File | For |
|---|---|
| [`TASKS.md`](TASKS.md) | The participant: the cards, one at a time |
| [`MODERATOR.md`](MODERATOR.md) | The moderator: script, hints, checks, and the day-seven call |
| [`SCORING.md`](SCORING.md) | The scorer: what counts as a pass, and how the top blockers are chosen |
| [`sessions.csv`](sessions.csv), [`blockers.csv`](blockers.csv) | The blank scoring sheet: a row per person, and a row per problem |
| [`CONSENT.md`](CONSENT.md) | The consent template |

## The owner decides first

No one is contacted until the owner has approved each of these:

- [ ] Recruiting: who is asked, by whom, with what words
- [ ] Payment, or none
- [ ] The consent form, with its blanks filled in, and whether sessions are recorded
- [ ] Where filled sheets and recordings are kept, who can open them, and when they are deleted
- [ ] The Exograph release the pilot uses
- [ ] What may be published afterwards

The pilot adds no tracking or telemetry to Exograph. What is known comes from watching,
asking, and what participants choose to show.

## Who takes part

| Arm | Five people who | Card 3 asks them to go on in |
|---|---|---|
| `switch` | used two or more of the supported clients in the last 7 days, and took work from one to another in the last 28 | their other client |
| `single` | used exactly one of them in the last 28 days | a new conversation in the same client |

The supported clients are those `exograph init` connects: Claude Code, Claude Desktop,
Cursor and Codex. Everyone uses their own computer (macOS or Linux), and has `git` and
`curl`. In each arm, at most three people start with the same client.

Leave out anyone who has used or worked on Exograph, or who works for its owner. Ask which
assistants they used and when, before saying which answer you are looking for.

## The other study

[`design/second-mind/PROTOCOL.md`](../../../design/second-mind/PROTOCOL.md) proposes
testing two page designs for showing a changed decision. It is a study of its own, with its
own tasks, scores and rules, and its results are not added to these.

Nobody takes part in both. Its page and card 1 here tell the same story, and it needs people
who have never seen Exograph. The consent form can be the start of one for it, but describes
this study: what people do, and for how long, has to be rewritten.

## Versions

A result belongs to one Exograph build and to one version of each client. Both go in the
sheet, in columns of their own, and are never merged into one "version".

- **Exograph.** A build is a published release, or one commit built from source. Everyone
  is meant to use the same release. `exograph --version` cannot tell them apart, because
  builds from source also say `0.1.0`, so record the binary's SHA-256 as proof. A release
  has a binary, and so a hash, for each of four platforms: they are one build. Before the
  first session, note the four hashes from the release's archives. `cargo install` gives a
  hash of its own; it counts as the release it was built from. The README's install line
  fetches the *latest* release, so a release during the pilot changes the build.
- **Clients.** Record name, version and model for the first and the second client. People
  keep the version they have.
- **What they read.** Record the commit of the kit, which fixes the demo page, and of the
  README. Card 2 links to the README at one commit.

If the build has to change, start a new set of sessions. Counts from two builds are never
added together.

## What ten people can and cannot show

A problem that stops 30% of people has a 97% chance of turning up at least once among ten,
and 83% among five. One that stops 10% has a 65% chance among ten. So the pilot is good at
finding common problems. It is not good at measuring them: 3 of 10 fits a true rate
anywhere from 7% to 65% (95% interval). Report counts, never percentages of users, and do
not call one arm better than the other.

Other limits: people try harder when watched; the demo comes first and teaches the idea of
a correction before anyone meets it in their own memory; "How do you know?" after card 3
teaches people to ask for a source on card 5; and knowing about the day-seven
call is itself a reminder.
