# Collecting answers by hand

Optional. The scorecard works without it, and then says `nobody` or `unknown`. **No one is
contacted under this protocol until the owner has approved it.** It adds no
tracking to Exograph or to the website.

## The owner decides first

- [ ] The launch day, the channels and the sources in `launch.json`
- [ ] Each source: it gives totals only, exists already or needs no script on a page, and
      sets nothing in anyone's browser
- [ ] The private route people write to, and who reads it
- [ ] Where the sheets are kept, who can open them, and the day they are deleted
- [ ] The words below, checked against the law that applies
- [ ] The bars in [`DECISION.md`](DECISION.md)

## Never collect

- Cookies, IP addresses, browser or device details, or links that differ from person to person
- Prompts, notes, answers, file names, repository names, logs or screenshots of someone's own work
- Names, handles, addresses or employers in a sheet

If someone sends one of these anyway, do not copy it. Record the answer, tell them what
arrived, and delete the message where you can.

## What to say first

> Would you tell us how it goes? It is up to you, and Exograph works the same if you don't.
> We ask five short questions now, one after a week and one after two. Skip any of them.
> Please do not send notes, prompts or screenshots of your own work.
>
> We write down your answers and their dates under a code, not your name. [People] can read
> them, and they are deleted on [date]. We publish totals only. Quote your code to have your
> answers removed before then. Totals already published stay.

Give the code privately, never in a public issue or thread, and give the two dates to write
back. **By default no list links codes to people:** the person keeps the code and writes
back. If they ask for a reminder, keep the code and where to reach them in a file apart from
the sheets, and delete that line once they have answered or 17 days have passed since they
installed. Without reminders more answers will be `unknown`, and the report says so.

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

- Someone who has not installed yet can say so later: add a new answer, and leave the old one.
- A day they do not remember is `unknown`. Do not work it out for them.
- Write `no_answer` when they skipped a question, or have not written back three days after
  a date you gave them. If you neither asked nor gave a date, write nothing.
- Ask once. Do not chase.

**`shown`** needs you to have seen it: on a call where they share a conversation about
something harmless, or in one with the invented note below. Keep no recording and no copy.
Everything else is `said`.

> In one conversation: "Use Exograph to remember that the Juniper beta opens on Tuesday."
> In a new one: "Use Exograph to find when the Juniper beta opens. Which note says so?"

The invented note can show an install and a recall. It never shows reuse, which is about the
person's own work.

**Interviews.** Offer one to anybody, whatever they answered. Write `interview` with `yes`
and the day once it took place, `no` if they declined or did not come, and `no_answer` if
they did not reply. What was said is not kept here. The
[first-use study](../../docs/research/first-use/README.md) has a script and a consent form.

## Each week

1. The day after a launch week ends, read each source and add its rows to `counts.csv`.
   Missed one? Write `unknown`.
2. Add the week's answers. Correct a wrong one by adding a row with `replaces`. If you gave
   it to the wrong code, delete the row instead.
3. Run the report up to the last whole day, and fill in [`DECISION.md`](DECISION.md).
4. Run it again on day 30, and on day 46 when the last cohort is mature.

## When someone wants out

Delete every row with their code from `people.csv` and `answers.csv`, codes merged into it
included, and any reminder. Delete the earlier reports made from the sheets, and run the
report again. On the deletion day, delete the folder and its backups.
