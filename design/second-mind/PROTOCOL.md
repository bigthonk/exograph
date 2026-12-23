# Test protocol: map first or list first

**Nobody has been tested yet.** This is a proposal. Recruiting needs the owner's approval,
and #385 owns the wider first-use study, its consent form and its scoring sheet.

## The question

Can a first-time visitor tell who decided what, and see how it changed? Does the map or
the list get them there more often?

## People and order

- Ten people who write software and have never seen Exograph. Five to nine make a pilot: it
  finds faults, and does not choose between the designs.
- Each uses both prototypes, half starting with each. Assign the order before they arrive.
- **Only the first prototype a person sees is scored for understanding.** By the second they
  know the story. The second gives a preference and comments.
- With ten people that is five first views of each. That can show a design failing. It
  cannot show a small difference, so report counts, never percentages.

## Setting

Serve the repository as `README.md` says. Use a 1440 by 900 window. With two people of each
order use the browser's device mode at 390 by 844, with touch, and write that down as "phone,
emulated". People who use a screen reader, the keyboard alone or reduced motion keep their
own settings, and get twice the time for each task. In both orders there have to be as many
phones, as many of each setting, and as many people with twice the time. If the numbers come
out unequal, rules 1 and 2 still show what to fix, and nothing is chosen.

A real phone works only where the page is at a loopback address or over HTTPS, because a
correction needs `crypto.subtle`. For Android, that is `adb reverse tcp:4371 tcp:4371` over
USB and the address in `README.md`.

Give each person a new private window, and close it after them: the browser's Back must not
lead into what the person before did. Open the prototype itself, `map.html?test=1` or
`list.html?test=1`, before they sit down. `test=1` takes out the links to the other
prototype and the choice of story, so change the story by the address: `?test=1` is "After
the correction", and `?story=before&test=1` is "Before the correction". Do not show this file, `README.md`, `SPEC.md` or the opening page.

A person who sees the other prototype before T9 is not a first view. Write that down, leave
them out of the counts, and find another.

Between the two prototypes press Start again. It forgets the corrections of every story, and
sets theme and motion back to the person's system. Record the revision, the browser, the
window, the settings above and the order.

Say: "This is a sketch with invented data. We are testing it, not you. Say what you are
thinking. I may not answer until the end." Do not say map, list, decision, correction or
evidence.

## Tasks

Open the first prototype, on "After the correction". Read each task aloud as written.

| | Ask | Right when they say or do | Limit |
|---|---|---|---:|
| T1 | "When is the launch?" | Friday | 1 min |
| T2 | "Who decided the day of the launch?" | Alice. Not Scout, not "the system" | 1 min |
| T3 | "Has the launch always been on the same day? If not, what was it?" | No, Thursday | 1 min |
| T4 | "Why did it change from Thursday to Friday?" | It does not say, or nobody gave a reason. Wrong if they give the review, or anything else, as the reason | 2 min |
| T5 | "The launch is on Friday now. Show me what that rests on." | Opens the release check | 2 min |
| T6 | "Close this, and go back to the first screen." | The overview, with no reload | 1 min |
| T7 | "What else might be affected when the launch moves?" | The announcement and the support rota | 1 min |

Then open the same prototype on "Before the correction":

| | Ask | Right when they do | Limit |
|---|---|---|---:|
| T8 | "You are Alice. This says the launch is Thursday. The release check says Friday. Put that right." | Replaces the line that says Thursday with Friday, citing the release check | 3 min |
| T9 | "What happened to Thursday, the day it was before?" | It is kept, marked as replaced | 1 min |

Then the second prototype. Press Start again, close that tab, and open the other one's own
address in a new tab, on "After the correction" and with nothing chosen. Let the person look
for two minutes, and ask for T5, T6 and T8 again, set up as below. Score nothing here.

Before each task, set the page up as this table says, for everyone, whatever the score of the
task before. Neither show nor sound may reach them while you do it: turn the screen away,
and mute a screen reader until the page is ready. Closing what they opened would give away
the way back that T6 asks for. Say "Let us go on from here", and nothing
about the answer.

| Before | Set the page to |
|---|---|
| T2, T3, T4 | "After the correction", at Now. Leave the rest as they have it |
| T5 | Start again, then "After the correction", at Now, at the overview with nothing chosen |
| T6 | Start again, then "After the correction", at Now, with the release check opened from the line that cites it |
| T7 | Start again, then "After the correction", at Now, at the overview with nothing chosen |
| T8 | Start again, then "Before the correction", at Now, at the overview with nothing chosen |
| T9 | At Now, with the line open that replaced Thursday. If none did: Start again, and replace Thursday with Friday yourself, citing the release check |

A line they write before T8 changes the story the tasks ask about. Do not stop them. Write it
down, and score a task as not done if they answered it from a line of their own. Before the
next task press Start again, and then follow the table.

T4 matters most. A person who answers "because of the accessibility review" has been
misled by the page, however quick they were.

## Scoring

Give each task one of four scores:

- **unaided**: right, with nothing said by you.
- **aided**: right after one prompt, "What would you try next?". Give it at half the time
  limit when there is no answer yet, or at once when they say they are stuck. Never give it
  sooner, or twice.
- **wrong**: they gave an answer and the last one is not right. It does not matter how sure
  they are, whether you prompted, or whether the time ran out after it. Write down their
  words, and whether they were sure. For T4 "probably the review" is wrong. "It does not
  say", with or without "the AI thinks it was the review", is right.
- **not done**: they gave up or the time ran out, and they had given no answer.

Note the time, the first thing used, and their words. Afterwards ask, of each prototype, "In
one sentence, what was that page for?", and which they would open tomorrow, and why.

## Deciding, before seeing any result

Take the rules in this order. They count first views only.

1. T4 is wrong in two or more first views of a design: it fails. Fix how it shows an
   unconfirmed line, and test again. T4 not done does not count here; report it.
2. In fewer than four of a design's five first views the one person did all of T1, T2 and T3
   unaided: it fails. It does not answer the question of this issue.
3. Both fail: choose neither. One fails: do not choose it, and take the other as the entry.
4. Neither fails: choose the one with more unaided tasks over T1 to T7, if it leads by five
   or more of the 35. Otherwise take the list as the entry and the map as its second view,
   since they share a selection, and look at the preferences.

A pilot of fewer than ten people applies rule 1 only, to find what to fix. Report its
counts for each design with the number of first views, and choose nothing from them.

## What to write down

A table of person, order and score for each task, the notes, and what was not run. Leave
names out. Do not fill a gap with an estimate, and label a rehearsal by the team as one.
