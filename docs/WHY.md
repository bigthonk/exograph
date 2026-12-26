# The model is one node

*Dan Carroll*

I started building Exograph because I was tired of explaining to one AI assistant what
another had just done. I wanted to be able to switch tools and get back to work.

Here’s a question from Exograph’s own history. Was the release ready?

## Which build passed?

On December 25, 2026, the [release review](https://github.com/bigthonk/exograph/pull/852)
recorded a pass on all nine checks for each of four platforms. By then the code on
the main branch had already changed. Someone asking about the latest code could get
a perfectly accurate account of those 36 checks and still draw the wrong conclusion.

The tests had answered a precise question about four archives built from
[`d9de4a653755`](https://github.com/bigthonk/exograph/commit/d9de4a6537552decf4756c25b22989a421283b82).
The answer stayed true. What changed was the software I was asking about.

That's an easy mistake to make even when you have the whole history in front of you.
It's easier still when one assistant summarizes the results, a second writes release
notes from the summary, and a third picks up the work tomorrow. By then I might have
three accounts that agree and no idea that they all came from the same test run.

## What I think we're missing

I think we can make a group better at reasoning by improving the connections
between its members, even if every person, program and model in it stays exactly
as capable as they are today.

Take that release. A test runner can tell me exactly which bytes it checked.
An agent can compare the intervening changes and suggest which tests to rerun.
I can decide what risk I'm willing to take. Each of us needs something different
from the others. A shared transcript leaves the next reader to reconstruct all
those relationships from scratch.

## How far should a correction travel?

I want an answer to carry enough of its history that the next person can challenge
it. If I follow two apparently independent reports back to the same observation, I should
count it once. If I change my mind, someone looking up the old decision should
find the correction. And if I share a decision with a collaborator, I should get
to keep my private deliberations to myself.

## From one graph to many

I’m starting with one person or team. Eventually I want independently run Exograph nodes to connect. A lab could share a finding, an engineer could trace a design choice back to it, and the lab could publish a correction. Could that correction reach the engineer without either side sharing its private notes?

That’s what I mean by a distributed knowledge graph of the world. Each participant keeps its own account, including places where people disagree. The network I’m describing is a goal. Today you can try the idea on a single installation.

## Where I'm starting

I'm building [Exograph](https://exograph.ai/) in the middle of that work. I use it
to look through the project's history. People and agents can write down decisions,
mark inferences, link evidence to a revision of code and record what a correction
replaces. The notes are Markdown files that I can read long after I've switched tools.

The hard part is finding out when those connections actually help. Give two groups
the same models, the same budget and a project that changes underneath them.
Give one group a searchable history and the other that same history with the
relationships intact. Replace the agents halfway through. Which group catches a
stale assumption first? How often does each repeat a mistake? How much time does
a person spend putting the story back together?

Those are the [experiments I want to run](https://exograph.ai/research/).
I'd count it as progress if the next assistant that reads a passing test report
knows to ask me which build I mean.
