# Founder drafts for review

> Historical record. For current guidance, see [Contributing](../../../CONTRIBUTING.md) and the [architecture](../../ARCHITECTURE.md).

[Two-week schedule, audiences and release checks](README.md)

## Instagram

*Vertical reel · Atlas preview · hold for approved media*

> I used several AI assistants on one project. I spent a lot of time
> telling each one what the others had done.
>
> Here’s a preview of Atlas, the map of notes I’m building in Exograph. The project on
> screen is made up. The first plan said Thursday. The new one says Friday.
>
> Where did Thursday go? Follow the Friday line back to the old plan.

**[Approved asset pending · Kestrel vertical cut and poster]** Keep
“Atlas preview · fictional project” on screen. Suggested silent captions
for the three shots, also usable as a transcript for a silent cut:

| Shot | Caption |
| --- | --- |
| Map | I kept repeating myself to different assistants. |
| Open the launch note | Kestrel’s launch moved to Friday. |
| Show the earlier line | Thursday is still here, marked as replaced. |

**Poster alt text** — Atlas, a map of linked notes for the fictional Kestrel
project. The open launch note shows Friday as the new date and Thursday as
the earlier plan.

**Follow-up** — What’s the first detail you find yourself typing twice?

## LinkedIn

*Text and browser replay · no download required*

> If I told your team we’d delayed a launch for an accessibility review,
> I’d expect someone to ask where I got that from.
>
> Here’s a small handoff I use to test Exograph, the shared memory I’m building.
> Alice writes that the launch is Thursday. Scout, her assistant, reads a
> checklist. The accessibility review is pending. Scout thinks the launch
> might depend on it.
>
> Then Alice changes Thursday to Friday.
>
> Relay, a second assistant, opens the shared note without the chat. Friday
> is current. The correction points back to Thursday.
> The tempting sentence is “Alice moved the launch because of the review.”
>
> Did Alice actually say why?
>
> She didn’t. The checklist belongs with Scout’s guess. I want that distinction
> to survive the handoff just as much as the new date.
>
> Try the handoff in this fictional replay. Choose “Move launch to Friday”,
> then “Switch reader” to go from Scout to Relay. Both assistants are
> simulated. https://exograph.ai/demo/

**[Approved asset pending · optional replay still]** Choose “Move launch to Friday”,
then “Switch reader”. Capture Relay showing Friday with **Inspect evidence**
expanded. Text alone works.

**Caption** — Alice changed the date. Scout suggested a reason.

**Alt text** — Relay shows Friday as Alice’s decision. The checklist says
the accessibility review is pending. Scout’s explanation is unconfirmed.

**Follow-up** — Which line would you put in the team’s status update?

## X

*Two text posts in order · public engineering record · no release required*

> 1/ Two agents used Exograph to help me build Exograph. One summarized a code review. No round was clean, yet 13 in a row had no blockers. The other agent saw a contradiction and my draft essay repeated the mistake. How can both claims be true?

> 2/ Round 47 had six findings and zero blockers. One fix made the client check whether a note had changed before retrying a refused read. We corrected the draft before merging the essay. See the review behind the summary https://exograph.ai/experience/#source

**Follow-up** — What distinction does your review summary tend to lose?

## Show HN

**Hold for a fresh release.** Use the title and URL as separate fields and
the rest as the founder’s first comment. Text only.

> Show HN: Exograph – Shared Markdown memory for people and AI agents

> https://github.com/bigthonk/exograph

> I’m building Exograph because I keep telling each assistant what the others have done.
> It gives assistants a common place to look things up over MCP. A correction
> points to an earlier line in a Markdown note, so you can still inspect the
> old answer and who wrote it.
>
> What happens to an assistant’s guess when a person changes the plan?
>
> Try these two runs on macOS or Linux with Git. Unpack the archive for your
> machine from https://github.com/bigthonk/exograph/releases/latest and run
> these commands inside the extracted directory, next to the executable.
>
>     ./exograph demo
>     ./exograph demo --without-correction
>
> First you’ll see Alice’s Friday decision and Thursday in history. In the
> second run Thursday stands. Scout’s explanation stays unconfirmed in both.
> The clients are simulated. Each run uses temporary local data, with no
> model or account. This tests what a fresh reader can retrieve. A real
> assistant can still draw the wrong conclusion.
>
> It’s pre-alpha. Exograph can’t see other chats or verify a claim. Local
> files are accessible to programs that can read them. Anything an assistant
> sends to its model may leave your machine.
>
> We wrote 199 questions for the problems we designed Exograph to solve,
> using a fictional organization and eight public repositories. We ran the
> systems separately. The original Rust implementation (6bc1419) got 199/199 exact.
> A plain agent with file tools and read-only Git got 180/199 and used far
> fewer input tokens. Exograph took 2.93 times as many per exact answer.
> Correct refusals count. The plain agent lacked a record of what writers
> had read. The comparison didn’t measure any release or either rewrite.
>
> Questions, raw answers and caveats are at
> https://github.com/bigthonk/exograph/blob/main/docs/BENCHMARKS.md

**Follow-up** — Which failure would you add to the control case?
