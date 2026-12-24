# Landscape: what the other tools do, and what we do about it

A recurring review of the other open-source offerings. The first review is
`reviews/2026-12.md`; `matrix.md` is the comparison it led to. The stop test and the
cadence below were accepted on 2026-12-03.

## How these pages were made, and how to check them

- **Probes.** On 2026-12-03 nine tools were installed and tried by AI agents working to
  one written brief. Before this revision three probe reports (codebase-memory-mcp, Cognee,
  mcp-memory-service) had some findings checked against their saved output; the pages
  record no other check by hand. The probes' transcripts and notes are
  not published.
- **Scores.** Between 2026-12-04 and 2026-12-06 the tools were scored on the same
  questions as Exograph through the adapters in `eval/compare/`. Every score on these
  pages can be recomputed from the result files in `eval/compare/results/`, with no
  model and no network; each folder's README gives the commands.
- **Statements about the other tools.** On 2026-12-11 an AI agent checked each
  statement about a named project against that project's own public material at the
  version or commit named. What that material supports is given as documented
  behaviour with a link. What only an unpublished probe supported was removed, or
  reduced to the scores. Where a page still reports something seen only in a probe, it
  says so.
- **Dates.** Every page describes a tool at a named version on a named date. The tools
  move quickly, and a page is not a description of a later release.
- **Corrections.** Corrections from the projects' maintainers are welcome through this
  repository's issue tracker and will be made with the date.

## The questions each review answers

1. **What should we borrow?** Ideas, conventions and measurements from other tools.
2. **Where do we stay different?** What Exograph does that the others do not, judged
   against `docs/VISION.md`: shared memory for many people and agents, with code and
   knowledge together.
3. **Should we continue?** Continue, narrow or stop, decided by the test below.

## The stop test

Written before the research so that a review cannot argue its way to "continue".
Continue only if both hold:

- No maintained, permissively licensed project already provides shared memory across
  many authors, human and agent, over code and knowledge together.
- On at least one class of evaluation question, Exograph beats both a plain agent with
  grep and file reads and the best other tool, on the same corpus.

If the first fails, the default is to contribute to that project instead. If only the
second fails, the default is to narrow to the classes where the gap is smallest.

## Where things live

| Path | Holds |
|---|---|
| `watchlist.md` | One row per tool: what it is, licence, last release, whether it is maintained, why it is tracked |
| `tools/<name>.md` | One page per tool: what its own material documents, with links and the date read, and its scores |
| `matrix.md` | Every tool side by side: versions, how each was run, and the scores |
| `eligibility.md` | The candidates for the next comparison: who can be run, at what version and cost, and who cannot and why. Written from `eval/compare/candidates.json` |
| `hands-on.md` | How each tool is driven, the test plan, and the first scored run |
| `reviews/YYYY-MM.md` | The dated review: what changed, what to borrow, where we stay different, and the recommendation |
| `eval/compare/` (repository root) | The adapters, seeders and result files of the other tools on the same corpus and questions as ours |
| `docs/decisions/` | Anything the owner decides as a result |

## How a review is run

1. **Watchlist.** Start from the last watchlist, search for new entrants, and include
   what the coding assistants ship themselves. Trim the list to six to eight tools for
   hands-on testing.
2. **Desk research.** Features, licence, activity and direction for each tool. A claim
   without a source is labelled unverified.
3. **Hands-on.** Install each tool that can be installed and run the evaluation questions
   through it on the public corpus, beside the baseline agent. Record accuracy, tokens,
   tool calls and latency, and commit the result files.
4. **Review.** Write `reviews/YYYY-MM.md` with the three answers and one recommendation.
5. **Follow-through.** Anything borrowed becomes a failing evaluation question first.

## Rules

- A tool gets on the watchlist if it claims shared or team memory for agents, code
  understanding for agents, or both. It comes off after two reviews with no release.
- Licences bind here as everywhere: an AGPL or source-available tool may be run and
  described, and none of its code is copied.
- Public repositories and synthetic fixtures only.
- Numbers are reported as measured. Vendor-reported numbers are labelled as such.
- A statement about a named project is either that project's own documented behaviour,
  with a link and a date, or a score that the committed result files reproduce. A
  finding that rests only on an unpublished run is not published.

## Cadence

A full review every quarter. A monthly check for new releases and new entrants that
updates `watchlist.md` only.
