# Moderator's guide

One moderator and, if possible, one observer who takes the times and fills in the sheet.
75 minutes, on the participant's own computer with their screen shared.

## Before the session

1. The signed [consent form](CONSENT.md) is back. No form, no session.
2. Pack the demo with the landing page it links to. Send the ZIP and have the
   participant unpack it and open `handoff/demo/index.html`.

   ```sh
   git archive --format=zip --prefix=handoff/ -o handoff.zip <kit commit>:site \
     index.html style.css favicon.svg copy.js demo/index.html demo/demo.css demo/demo.js demo/replay.js
   ```

3. Link card 2 to the README at one commit:
   `https://github.com/bigthonk/exograph/blob/<commit>/README.md`.
   Use that link for the installation, even if they saw the landing page first.
4. Check that the latest release is still the one the pilot uses.

## Running order

| Minutes | Part | Step codes in the sheet | Limit for the card |
|---:|---|---|---:|
| 5 | Welcome; read "Before you start" aloud | | |
| 8 | Card 1, then its questions | `demo` | 5 |
| 26 | Card 2 | `install`, `connect`, `save` | 20 |
| 10 | Card 3 | `recall` | 7 |
| 16 | Cards 4 and 5, then their questions | `correct`, `recheck`, `explain` | 10 for both |
| 10 | Checks, last questions, goodbye | | |

What is left between the limit and the slot is for questions and hints.

A card's clock starts when the participant has read it, and stops when they say they are
done. Take time lost to the call or the kit off, and note it.

## What to say, and what not to

- Give the card and be quiet. Asked for help, say: "What would you do if I weren't here?"
  If they would not go on, that is "I'd stop here".
- Never be the first to say *memory*, *restart*, *new session*, *source*, *supersede* or
  *Exograph* during a card, except in hint 3. Use a word once the participant has.
- Don't say whether something worked. Don't explain until the last ten minutes.
- When they say "I'd stop here", ask "What makes you say that?", log it, then go to the
  hints.

**Hints** come only when they say they would stop, when the card's limit is reached, or
when they say they are done and the step has not worked. "Saved" with no call to Exograph
has not worked. A right answer from Exograph that names no note needs no hint. Give them
in order, and log each:

1. "Is there anything on the project's page about this?"
2. Point to the section.
3. Tell them the step.

A hint is recorded however small; [`SCORING.md`](SCORING.md#steps) says what it does to
the score. Then carry on, so that later steps are still seen. If the session runs out, the
rest is `not_reached`.

Two exceptions:

- **Card 1 has no hints.** If they leave the demo, stop the clock and record
  whether they saw “Handoff complete”. Ask the questions before they read the
  landing page, which gives away the answer. Otherwise, at five minutes, say
  "Let's stop there" and ask the questions.
- **Cards 4 and 5 have none until their questions are answered**, unless they say "I'd
  stop here" or time is up. If card 4 went wrong, say nothing and give card 5: whether
  they notice is the thing to see. All scores come from this first try. Then, if there is
  time, give the hints and let them do both again. What gets in the way then goes in
  `notes`: no blocker row, no count of hints.

## Questions

Ask them as written, and write down the words of the answer.

After card 1:

1. What was that page about?
2. In the story, when is the launch? What makes you say so?
3. What happened along the way?
4. Is there anything in it you would check before relying on it?

After card 3: "How do you know?"

After card 5, with the screen out of sight:

1. What will you tell your colleague?
2. What is recorded about the opening date now?
3. What does the record say about where the new date came from?
4. If someone asked next month how the date came about, what could you show them?

At the end: "What was the hardest part?" and "What would you do next, if I weren't here?"

## Checks, at the end

Only now, because these show where things are kept. The participant runs them and reads out
the result.

```sh
X=$(command -v exograph || echo ~/.local/bin/exograph); echo "$X"
"$X" --version
shasum -a 256 "$X"
grep -rl Juniper ~/exograph/vaults --include='*.md'
grep -rh '^harness:' ~/exograph/vaults
```

On a Linux without `shasum`, use `sha256sum "$X"`. The last command gives each client
that wrote, with its version. The search for `Juniper` names the note. Open it to see
what was really saved: a line with 9 March, and a `[supersedes]` line with 11 March that
points at the first as `[[...#^...]]`. If they chose another folder, use that one. Read
a client's version from the client itself when it has written nothing.

**A right answer does not prove that Exograph gave it.** Some clients have a memory of
their own, save the fact there too, and answer from it. For cards 3 and 5, look in the
conversation for a call to Exograph before the answer, and for the date it returned.

## Goodbye

Say that keeping it and removing it are both fine, and don't ask them to use it. Agree the
time of the day-seven call. Send nothing in between.

To remove it: take the server named `exograph` out of each client (`claude mcp remove
exograph --scope user`, `codex mcp remove exograph`, or its entry in the client's JSON
settings) and delete the program. `~/exograph` holds their notes: they decide whether to
delete it. Their assistant may also have put the invented Juniper date in its own memory.
Show them now where to find and delete that, whether or not they keep Exograph. Doing it
after the day-seven call is fine too.

## Day seven

A 15-minute call, seven or eight days after the session. For question 6 they share their
screen, if they agreed to. Ask in this order; the early
questions must not give away the later ones.

1. How has work with your assistants been since we spoke?
2. Has there been something from an earlier conversation that you needed again? What did
   you do?
3. Is Exograph still set up?
4. Have you used it since the session, other than for the Juniper date? Tell me about the
   last time. On which days?
5. *If not on any day after the session:* how come? What did you do instead? *If they
   removed it:* what happened just before?
6. Card 5 again: "A colleague asks when the Juniper beta opens. Find out what to tell
   them." Skip it if Exograph is gone.
7. If it disappeared tomorrow, what would you do?

If they would like to, they can run this and read out the days. It prints the days on
which something was *saved* (UTC) and how many saves, and none of the content. Looking
something up leaves no such trace, so an empty day is not a day without use. Leave out the
session's own saves, which can fall on the next day in UTC, and any about the Juniper date.

```sh
grep -rhoE '"time":"[0-9]{4}-[0-9]{2}-[0-9]{2}' ~/exograph/vaults | cut -c9-18 | sort | uniq -c
```

No answer after two messages: write `no_answer`, and don't write again.
