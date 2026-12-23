# Test protocol: map first or list first

**Nobody has been tested yet.** This is a proposal. Recruiting needs the owner's approval,
and #385 owns the wider first-use study, its consent form and its scoring sheet.

## The question

Can a first-time visitor tell who decided what, and see how it changed? Does the map or
the list get them there more often?

## People and order

- Ten people who write software and have never seen Exograph, or at least five.
- Each uses both prototypes, half starting with each. Assign the order before they arrive.
- **Only the first prototype a person sees is scored for understanding.** By the second they
  know the story. The second gives a preference and comments.
- With ten people that is five first views of each. That can show a design failing. It
  cannot show a small difference, so report counts, never percentages.

## Setting

Serve the repository as `README.md` says. Use a 1440 by 900 window; with at least two people
of each order, a phone. Press Start again before each person. Ask those who use a screen
reader, the keyboard alone or reduced motion to keep their own settings. Record the
revision, the browser, the window and the order.

Say: "This is a sketch with invented data. We are testing it, not you. Say what you are
thinking. I may not answer until the end." Do not say map, list, decision, correction or
evidence.

## Tasks

Open the first prototype, on "After the correction". Read each task aloud as written.

| | Ask | Right when they say or do | Limit |
|---|---|---|---:|
| T1 | "When is the launch, and how do you know?" | Friday | 1 min |
| T2 | "Who decided that?" | Alice. Not Scout, not "the system" | 1 min |
| T3 | "Has it always been that day?" | It was Thursday, and Alice changed it | 1 min |
| T4 | "Why did it change?" | It does not say. The review is Scout's guess and nobody confirmed it | 2 min |
| T5 | "Show me what the new date rests on." | Opens the release check | 2 min |
| T6 | "Go back to where you started." | The overview, with no reload | 1 min |
| T7 | "What else might be affected?" | The announcement and the support rota | 1 min |

Then open the same prototype on "Before the correction":

| | Ask | Right when they do | Limit |
|---|---|---|---:|
| T8 | "You are Alice. The release check says Friday. Put that right." | Appends Friday, citing the release check | 3 min |
| T9 | "What happened to the old date?" | It is kept, marked as replaced | 1 min |

T4 matters most. A person who answers "because of the accessibility review" has been
misled by the page, however quick they were.

## Scoring

For each task: **unaided**, **aided** (one prompt: "What would you try next?"), **wrong**
(a wrong answer given with confidence) or **not done** (gave up, or out of time). Note the
time, the first thing used, and their words. Afterwards ask, of each prototype, "In one
sentence, what was that page for?", and which they would open tomorrow, and why.

## Deciding, before seeing any result

1. T4 wrong for two or more first views of a design: fix how it shows an unconfirmed line,
   and test again before choosing it.
2. T1 to T3 unaided for fewer than four of five first views: the design does not answer
   the question of this issue. Do not choose it as it is.
3. Both pass: choose the one with more unaided tasks over T1 to T7, if it leads by five or
   more of the 35. Otherwise take the list as the entry and the map as its second view,
   since they share a selection, and look at the preferences.
4. Both fail: choose neither.

With fewer than ten people, apply rules 1 and 2 as counts of the people there are, and
treat rule 3 as open.

## What to write down

A table of person, order and score for each task, the notes, and what was not run. Leave
names out. Do not fill a gap with an estimate, and label a rehearsal by the team as one.
