# Moderator's guide

One moderator and, if possible, one observer who takes the times and fills in the sheet.
Sixty minutes, on the participant's own computer with their screen shared.

## Before the session

1. The signed [consent form](CONSENT.md) is back. No form, no session.
2. Pack the demo page. It is not published anywhere yet, so send the file and have the
   participant open `index.html`:

   ```sh
   git archive --format=zip --prefix=handoff/ -o handoff.zip <kit commit>:site/demo \
     index.html demo.css demo.js replay.js
   ```

3. Link card 2 to the README at one commit:
   `https://github.com/bigthonk/exograph/blob/<commit>/README.md`.
4. Check that the latest release is still the one the pilot uses.

## Running order

| Minutes | Part | Step codes in the sheet | Limit |
|---:|---|---|---:|
| 5 | Welcome; read "Before you start" aloud | | |
| 5 | Card 1, then the demo questions | `demo` | 5 |
| 20 | Card 2 | `install`, `connect`, `save` | 20 |
| 8 | Card 3 | `recall` | 8 |
| 12 | Cards 4 and 5, then the correction questions | `correct`, `explain` | 12 |
| 10 | Checks, last questions, goodbye | | |

A card's clock starts when the participant has read it, and stops when they say they are
done. Take time lost to the call or the kit off, and note it.

## What to say, and what not to

- Give the card and be quiet. Asked for help, say: "What would you do if I weren't here?"
- Never be the first to say *memory*, *restart*, *new session*, *source*, *supersede* or
  *Exograph* during a card. Use a word once the participant has.
- Don't say whether something worked. Don't explain until the last ten minutes.
- When they say "I'd stop here", ask "What makes you say that?", log it, then go to the
  hints.

**Hints** come only when they say they would stop, when the card's limit is reached, or
when they say they are done and the step has not worked. "Saved" with no call to Exograph has
not worked. Give them in order, and log each:

1. "Is there anything on the project's page about this?"
2. Point to the section.
3. Tell them the step.

A hint is recorded however small; [`SCORING.md`](SCORING.md#steps) says what it does to
the score. Then carry on, so that later steps are still seen. If the hour runs out, the
rest is `not_reached`.

**Card 4 is the exception.** If they say they are done and nothing was saved in Exograph,
say nothing and give card 5. Whether they notice that the answer is the old date is the
thing to see. Then give the hints, let them do cards 4 and 5 again, and ask the questions
after that. The scores are those of the first try.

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
2. What happened to the date you gave first?
3. If they ask who says so, what do you answer?
4. If you wanted to see the first date again, could you? How?

At the end: "What was the hardest part?" and "What would you do next, if I weren't here?"

## Checks, at the end

Only now, because these show where things are kept. The participant runs them and reads out
the result.

```sh
exograph --version
shasum -a 256 "$(command -v exograph)"      # sha256sum on Linux without shasum
grep -rn Juniper ~/exograph/vaults --include='*.md'
grep -rh '^harness:' ~/exograph/vaults      # each client that wrote, with its version
```

The third shows what was really saved: a line with 9 March, and a `[supersedes]` line with
11 March that says `Replaces [[...#^...]]`. If they chose another folder, use that one.
Read a client's version from the client itself when it has written nothing.

**A right answer does not prove that Exograph gave it.** Some clients have a memory of
their own, save the fact there too, and answer from it. For cards 3 and 5, look in the
conversation for a call to Exograph before the answer.

## Goodbye

Say that keeping it and removing it are both fine, and don't ask them to use it. Agree the
time of the day-seven call. Send nothing in between.

To remove it: take the server named `exograph` out of each client (`claude mcp remove
exograph --scope user`, `codex mcp remove exograph`, or its entry in the client's JSON
settings) and delete the program. `~/exograph` holds their notes: they decide whether to
delete it.

## Day seven

A 15-minute call, seven or eight days after the session. Ask in this order; the early
questions must not give away the later ones.

1. How has work with your assistants been since we spoke?
2. Has there been something from an earlier conversation that you needed again? What did
   you do?
3. Is Exograph still set up?
4. Have you used it since the session, other than for the Juniper date? Tell me about the
   last time. On which days?
5. *If not:* what did you do instead? *If they stopped or removed it:* what happened just
   before?
6. Card 5 again: "A colleague asks when the Juniper beta opens. Find out what to tell
   them." Skip it if Exograph is gone.
7. If it disappeared tomorrow, what would you do?

If they would like to, they can run this and read out the days. It prints the days on
which something was *saved* (UTC) and how many saves, and none of the content. Looking
something up leaves no such trace, so an empty day is not a day without use.

```sh
grep -rhoE '"time":"[0-9]{4}-[0-9]{2}-[0-9]{2}' ~/exograph/vaults | cut -c9-18 | sort | uniq -c
```

No answer after two messages: write `no_answer`, and don't write again.
