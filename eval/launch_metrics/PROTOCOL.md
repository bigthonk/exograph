# Collecting answers by hand

Optional. The scorecard works without it, and then says `nobody` or `unknown`. **No one is
contacted under this protocol until the owner has approved it.** It adds no tracking to
Exograph or to the website.

## The owner decides first

- [ ] The launch day, the channels and the sources in `launch.json`
- [ ] Each source: it gives totals only, exists already or needs no script on a page, and
      sets nothing in anyone's browser
- [ ] The private route people write to, and who reads it
- [ ] Where the sheets are kept, who can open them, and the day they are deleted
- [ ] The words below, checked against the law that applies
- [ ] The bars in [`DECISION.md`](DECISION.md)

## Never collect

- Cookies, IP addresses, browser or device details, or links that differ from person to
  person
- Prompts, notes, answers, file names, repository names, logs or screenshots of someone's
  own work
- Names, handles, addresses or employers in a sheet

If someone sends one of these anyway, do not copy it. Record the answer, tell them what
arrived, and delete the message where you can.

## What to say first

> Would you tell us how it goes? It is up to you, and Exograph works the same if you don't.
> We ask five short questions now, one after a week and one after two. Skip any of them.
> Please do not send notes, prompts or screenshots of your own work.
>
> We write down your answers and their dates under a code, not your name, and then delete
> the messages on our side. A mail or chat service may keep copies for longer. [People] can
> read the answers, and they are deleted on [date]. We publish totals only. Put your code in
> every message to us: without it we cannot tell which answers are yours. Quote it, too, to
> have them removed before that day. Totals already published stay.

Draw each code at random, so that another person's is hard to guess, and draw again if
`people.csv` has it already:

```sh
python3 -c "import secrets; print(f'P{secrets.randbelow(10**6):06}')"
```

Give the code privately, never in a public issue or thread, and give the two dates to write
back: 7 and 14 days after they installed. Someone who has not installed is asked to write
when they have, and gets the dates then. Someone who does not remember the day gets none:
their install counts, and recall and reuse cannot. **Keep no list that links codes to
people.** The person keeps the code and writes back; someone who wants a reminder can put
the two dates in their own calendar. **The messages link a code to a person too**, sent ones
included. Delete the exchange once its answers are in the sheet, or once an interview has
been settled, and empty the bin. What a mail or chat service keeps beyond that is not in
your hands, so say so, as the words above do. Some will not write back. Their answers are
`unknown`, and the report says so.

## The questions

Ask them in these words, without explaining what a good answer would be.

| When | Question | Write down |
|---|---|---|
| First contact | How did you hear of Exograph? | `channel`, or `unknown` |
| | Did you reach "Handoff complete" in the demo on the website? | `demo` |
| | Has an assistant on your own computer listed Exograph's tools, or used one? On which day first? | `install` |
| | In a new conversation, has your assistant found something in Exograph that was saved in an earlier one? On which day first? Did it name the note? | `recall`: a yes only if Exograph supplied it |
| | If someone else ran Exograph for you, so that you had no server to look after, would you want to try that? This is not a signup, and nothing is for sale. | `hosting` |
| 7 days after installing, or later | The recall question again, if it was not a yes | `recall` |
| 14 days after installing, or later | Since [day 7] and up to [day 13], did you save or look up something of your own with Exograph? On which day? | `reuse` |

- Someone who had not installed and now has gets a new answer beside the old `no`. If both
  are of the same day, the script cannot tell which came first: put the old one's id in
  `replaces`.
- A day they do not remember is `unknown`. Do not work it out for them.
- Write `no_answer` when they skipped a question, or have not written back by the end of the
  second day after a date you gave them. If you neither asked nor gave a date, write
  nothing.
- An answer that comes without a code is not matched by guessing. Ask for the code, and if
  it is lost, write nothing.
- Ask once. Do not chase.

**`shown`** needs you to have seen it: on a call where they share a conversation about
something harmless, or in one with the invented note below. Keep no recording and no copy.
Everything else is `said`.

> In one conversation: "Use Exograph to remember that the Juniper beta opens on Tuesday." In
> a new one: "Use Exograph to find when the Juniper beta opens. Which note says so?"

The invented note can show an install and a recall. It never shows reuse, which is about the
person's own work.

**Interviews.** Offer one to anybody, whatever they answered. Write `interview` with
`no_answer` on the day you offer it: the offer then counts as open. Add a `yes` with the day
once it took place, or a `no` if they declined or did not come. What was said is not kept
here. The [first-use study](../../docs/research/first-use/README.md) has a script and a
consent form.

## Each week

1. The day after a launch week ends (days 8, 15, 22, 29 and 31), read each source and add
   its rows to `counts.csv`. Missed one? Write `unknown`. Read soon after midnight in the
   time zone of the sheets, at the same hour each time.
2. Add the week's answers. If the person corrects an answer, add a row with `replaces`. If
   the mistake was yours, such as a typing error the script refuses or the wrong code, edit
   or delete the row itself.
3. The day after that (days 9, 16, 23, 30 and 32), run the report up to the day you read the
   sources, and fill in [`DECISION.md`](DECISION.md).
4. On day 47 run it once more, up to day 46, when the last cohort is mature.

## When someone wants out

The code they quote is the proof that the answers are theirs. Look up its row in
`people.csv`: the person's codes are that one, the one it is a duplicate of, and every other
duplicate of the same code. Delete all rows with any of them from `people.csv` and
`answers.csv`, in every backup too, or delete the backup. Delete the earlier reports made
from the sheets, and run the report again. Put its numbers in the weekly decision records,
and take out an obstacle that only this person met. On the deletion day, delete the folder
and its backups.
