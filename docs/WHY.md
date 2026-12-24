# The model is one node

**Our mission is to build a shared memory that helps people, deterministic
software and AI agents think together, while leaving people in control of
what they share.**

I started with a small annoyance. I was using several AI assistants to work on
the same project and spending a surprising amount of time telling each one
what the others had done.

I thought I wanted a better memory for my assistant. Then I watched two agents
use Exograph to help build Exograph.

One agent summarized a long code review. It said there had never been a
clean round. It also described thirteen rounds in a row with no blockers.
A second agent read the summary and thought it had found a contradiction.

Both statements could be true. A reviewer can flag small problems without
finding anything serious enough to hold up a release. The distinction was
there in the review history, and we could go back and check it.

That made me wonder how often a team remembers the words perfectly and
loses the distinction that mattered.

## How does a team know something?

Think about the last time you asked a colleague a question and they said,
“You need to talk to Sarah. She was here when we tried that.”

There may be no record anywhere that Sarah is the person to ask. The org chart
tells you who she reports to. A commit tells you who changed the code. Your
colleague knows who remembers why the first attempt failed.

We design reporting structures, databases and review processes. Much of the
network we actually use to find things out grows up in the spaces between them.
It works remarkably well until someone leaves, the team doubles in size or a
new agent starts work with none of that history.

I think we can design more of that network deliberately.

## Carbon and silicon

A mechanic tries a replacement part and finds that it catches on the housing.
The catalog says it fits. She knows precisely which machine she tried it on,
and she knows she hasn't tried the newer model.

A program can compare the serial number with a manufacturing record. An AI
agent can look through years of service reports and suggest that the housing
changed halfway through a production run. The mechanic can tell us what to
measure next.

Each has a different relationship to the world. A person can look under the
cover. A deterministic program can repeat a calculation exactly. A model can
connect observations across more reports than one person has time to read.

Each can also fail. The mechanic might have the wrong part. The serial number
might be wrong. The agent might have found five reports that all copied the
same mistake. Even a perfectly accurate calculation can be working from
yesterday's sensor reading.

**Five copies of one observation are still one observation.** I'd like the
next person who asks about that part to be able to tell the difference.

## What should travel with an answer?

Who saw it firsthand? Which source did they use? Where did they stop being
certain? Who disagreed? If a correction comes in tomorrow, which decisions
depended on the old answer?

The hard question is how to let that correction travel as far as it needs to
without sending someone's entire notebook along with it. Sometimes the most
useful thing a network can do is help you find a person willing to answer
a question while leaving their notes private.

That's the world memory I'd like to help build. People and organizations could
maintain their own accounts of the world, connect the parts they choose to
share and preserve the places where they disagree. No one has to surrender
their history to a particular model or accept a single account of the truth.

## Where we start

Exograph today works at the scale of a person or a team. You can connect
agents to shared notes, record who said what, follow a correction and check
a claim against a particular revision of code. Run it locally or try the
self-hosted preview. There is no worldwide network behind your installation.

The [engineering problem](../README.md#why-rust-and-rattle) is already hard.
Can an agent see a correction quickly while a hundred other things are
changing? Can we show that a search stayed within its allowed scope? Can we
tell a missing answer from a confident mistake?

I'd like to work with people who have examples where a group knew everything
it needed to know and still got the answer wrong. What was the connection
that failed? That's where I'd start designing the next piece of Exograph.
