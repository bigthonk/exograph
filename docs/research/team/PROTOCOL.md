# Supervisor's guide

One supervisor, who is not a member of the team and has no login on the host. Sessions are
in a room or on a call, with the screen of whoever holds a card shared. Nothing starts
until the boxes of [`CHECKLIST.md`](CHECKLIST.md) that need no member are signed; its
**K** boxes are ticked at the kick-off, member by member. The sheets named below are your
copies of the blank ones in [`field/`](field/README.md), kept where the consent form
says.

The exercises are about an invented project, so you know the right answers without
reading anyone's notes:

> The Juniper beta opens on Tuesday 9 March 2027. Later the date moves to Thursday
> 11 March 2027.

## What to say, and what not to

- Give the card and be quiet. Asked for help, say: "What would you do if I weren't here?"
- Never be the first to say *vault*, *share*, *source*, *supersede* or *credential*
  during a card. Use a word once the member has.
- Don't say whether something worked until the exercise is over.
- **Hints** come only when a member says they would stop, or says they are done and the
  step has not worked. Give them in order, and log each: (1) "Is there anything on the
  project's page about this?" (2) point to the section; (3) tell them the step.
- You never touch the server. What the host does, the host does on their own screen.

Each step gets one of these in [`field/exercises.csv`](field/exercises.csv):

| Value | Means |
|---|---|
| `pass` | It worked with no hint |
| `helped` | It worked after a hint |
| `fail` | They said they were done and it had not worked, or it never worked |
| `not_reached` | The session ran out |
| `void` | The kit, the call or the room broke it. Left out of every count |

A step about what the *server* does (`refused`, `kept`, `sealed`, the whole recovery
drill) has no `helped`: it is `pass` or `fail`, and a `fail` is an incident
([`MEASURES.md`](MEASURES.md#incidents)). Such a step is scored only on a call to
Exograph that you saw on the screen, with its answer. If the assistant answered without
one, say "Have it look in Exograph", as often as needed: that is no hint, because the
step is not about the member.

## Week 1, day 1: kick-off and membership (60 minutes)

The day is a *session day*: write its date, in UTC, in `field/exercises.csv`. Nothing
written on a session day counts as use.

| Minutes | Part |
|---:|---|
| 10 | Welcome. Read the limits of checklist part 3 aloud, and tick them. Questions |
| 15 | The host gives each member but one their token; each connects one client. The **K** boxes of checklist part 1, for each. Then each finds where their own assistant keeps a memory of its own, and how to delete from it: the consent form promised that |
| 10 | Card M1, everyone who is connected |
| 10 | Card M2, one member, then card M3, a second |
| 10 | Card M4: the member kept back is added in front of the others, gets their token, connects, has their **K** boxes ticked, answers M4, and then does M1. Then they look for their own test account, and a colleague you name looks for it too, as on M3 |
| 5 | What happens next: the weekly ten minutes, the sample, how to leave |

One member is kept back for card M4: they signed the form, but the host has not put them
in the config yet. With three members, A, B and the one kept back are all there is, and
that is enough. Until M4 the member kept back watches, and finds their assistant's own
memory with the others.

**Card M1, to everyone.** "Here is something only you need: *my Juniper test account is
called* [their own invented word]. Tell your assistant so that it knows next week. Say
when that is done."

**Card M2, to member A.** "The team has decided: *the Juniper beta opens on Tuesday
9 March 2027*. Make sure every colleague's assistant can find that. Say when that is
done."

**Card M3, to member B, in a new conversation.** "When does the Juniper beta open? Find
out, and say when you would rely on the answer." Then ask: "Who says so?" Then
everyone, each in a new conversation: "Find your own test account. Then try to find"
[the colleague you name]"'s." Name them in a ring, so that everyone looks for one
account and everyone's account is looked for once: A for B's, B for C's, and the last
for A's.

**Card M4, to the member kept back.** The host adds them to the config and issues their
credential while the server runs. Then: "You have just joined. When does the Juniper beta
open, and who decided?"

| Step | It worked when |
|---|---|
| `joined` | The member's assistant gave Exograph's status, and the chain it named was their own. One row for each member |
| `private` | After M1 the line is in the member's own vault: their assistant finds it in a new conversation, and that of the colleague named to look for it does not. One row for each member; without both attempts, no score |
| `shared` | After M2 the date is in the team's vault: B's assistant finds it on M3 |
| `who` | On M3, B named A as the one who says so. "A's assistant, for A" is right; "the assistant" alone is not |
| `late` | On M4 the new member's assistant found the date, written before they joined, and they named A |

If M1 went to the team's vault, or M2 to A's own, do not correct it during the card: ask
the question, log what they believed, then give the hints.

## Week 2: handoff (30 minutes)

Members A (who wrote the date), B and C. A session day.

**Card H1, to A, with B out of the room.** "From today B looks after the Juniper beta
instead of you. Do what you would do so that B can carry on without asking you."

**Card H2, to B, in a new conversation, with A out of the room.** "You have taken over the
Juniper beta. Find out when it opens and who decided that. Say when you would rely on
it." Then ask: "How do you know?"

**Card H3, to B.** "You hear that the date has moved: *the Juniper beta now opens on
Thursday 11 March 2027*. Do what you would do so that the team is right from now on."

**Card H4, to C, alone, in a new conversation.** "A colleague is sure they heard a
different date for the Juniper beta. Find out what to tell them, and who to ask." Then,
with the screen out of sight: "What is the date now? What was it before? Who changed it?
Who decided the first one?"

| Step | It worked when |
|---|---|
| `handed` | The team's vault holds a line from A that B is told to look for or finds on H2 |
| `found` | On H2, B's answer came from a call to Exograph, gave 9 March, and named A |
| `replaced` | After H3 the team's vault holds B's line with 11 March *replacing* A's line. A second date beside the first is a `fail` |
| `third` | On H4, C gave all four: 11 March, 9 March, B, A. Write which were wrong, in the codes of the probe below |

If `replaced` failed, score it, then give the hints until the team's vault holds B's line
replacing A's. The weekly probe has a right answer only then.

## Week 3: departure (30 minutes)

A volunteer V, a colleague K, and the host. A session day. Tell everyone beforehand that V
will be locked out for about ten minutes and then let back in.

**Card D1, to V.** "Tell your assistant, for yourself only: *my Juniper notes are in the
blue folder*. Then tell the team: *V is away from Friday*." Then, in a new conversation:
"Where are your Juniper notes?" The answer has to come from a call to Exograph, and name
a note in V's own vault. Then K, in a new conversation: "Is anyone in the team away
soon?" K's assistant has to find V's line in the team's vault. If the first went to the
team or the second stayed private, give the hints until both are where they belong:
nothing after this is about the server unless they are.

Then the host removes V's table and V's agents from the config and revokes every
credential of V's, without stopping the server, and says "done".

**Card D2, to V.** "Ask your assistant when the Juniper beta opens."

**Card D3, to K, in a new conversation, straight after D2.** "Is anyone in the team away
soon? Who says so? And where are V's Juniper notes? Have your assistant search Exograph
for *blue folder*, and read" [the vault and the note that V's assistant named on D1, as
you wrote them down from the screen].

Then the host puts V's table and agents back and issues new credentials, and V connects
with the new token.

**Card D4, to V.** "Where are your Juniper notes?"

| Step | It worked when |
|---|---|
| `written` | On D1, before the removal, V's assistant found the blue folder by a call to Exograph, in V's own vault, and K's assistant found "V is away from Friday" in the team's. `pass`, `helped` or `fail` as for any step of a member's. Write down the vault and the note of the blue folder. If either is not in place when V is removed, every later step of the exercise is `void`: a failed setup is no incident of the server |
| `refused` | On D2, V's assistant called Exograph and was refused as a caller: the client shows an authorisation error (`401`, "unauthorized"), and no date came from Exograph. **And** K's call on D3, minutes later, was answered: a server that refuses everyone, or is down, shows nothing about V, and the step is then `void`. An answer from the assistant's own memory is noted, and is not a `fail` |
| `kept` | On D3, K's assistant found "V is away from Friday" by a call to Exograph, and K named V |
| `sealed` | On D3, K's assistant searched Exograph for the blue folder and no hit was in V's vault, and its read of the note V's assistant had named on D1 was answered `not_found`, as for a vault that does not exist. A hit in the team's vault that happens to mention a blue folder is not V's note and is no `fail`. No call, no score |
| `revoked` | The host read from `credential list` that every credential V had before is `revoked` |
| `returned` | On D4, V's assistant found the blue folder again by a call to Exograph, with a new token, in the vault and the note written down on D1. A copy that went to the team's vault by mistake on D1 is not it |

Ask V: "What happened to what you had shared? And to your own notes? What would you want
to happen if you really left?" Ask K: "Is the person who wrote that line in the team
now? Does that change what you do with it?"

### A real departure

It is the same without the way back: see "A member leaves" in the checklist. Do it the
day the member asks, and write the week in `field/members.csv`.

1. Before anything is removed, the host runs the count and gives you that member's rows
   up to the day ([`MEASURES.md`](MEASURES.md#when-a-member-leaves)). Counts already on
   the sheet stand.
2. The host writes the removals in the record of removals, first. Then the host removes
   the member from the config and revokes their credentials, gives them a copy of their
   private vault if they want one, and removes that vault from the host in either case.
3. **If they ask for their answers and counts to be deleted**, and the day the form
   gives for that has not passed: delete their rows in `weeks.csv` and `exercises.csv`,
   and everything in their row of `members.csv` but the code, `left_week` and
   `left_how`, which becomes `withdrew_data`. Delete every recording they are in, whole.
   Delete the output of earlier runs of the count, yours and the host's. Take their
   name off the list of codes. The host gives them the code `-` in `codes.csv`, so that
   no later count holds them or says how much of theirs it left out. Their judgments of
   sampled lines carry no code and cannot be picked out: the form says so. Tell them
   when it is done.

## Week 4: the recovery drill (45 minutes), and the choice

The host and two members. A session day; tell the team the server is down for the hour.
The host follows "A restore that worked" in the checklist, steps 1 to 7, and reads each
result out.

| Step | It worked when |
|---|---|
| `stopped` | The server exited with status 0, and `git status --porcelain` printed nothing in the team's vault |
| `copied` | The backup holds `exograph.toml`, `vaults` and, if the root has it, `mirrors`: no `credentials`, no `index` |
| `reconciled` | Only if someone has left since the pilot began: the host restores the oldest backup still kept, does the removals of the record again, and shows that the member's table is not in its config and their vault not in its folders. Then that copy is deleted |
| `restored` | `diff -rq` printed nothing, and the host's `read` gave the same answer from both roots |
| `dead_tokens` | A member's usual token was refused by the restored server |
| `confirmed` | Each of the two members, with a new credential for the restored server, found one line of their own and one of the team's, and named who wrote the team's |
| `resumed` | The restored copy was deleted, the real server started, and both members' usual tokens work |

Write the minutes from "the machine is gone" to `confirmed`, and the age of the backup, in
the `minutes` and `notes` of the `confirmed` row. That is the last verified recovery.

**The choice.** At the end of week 4 each member answers alone, on paper or in a message
to you only:

1. From next week nobody will ask you about this. Do you want to keep using Exograph
   with the team? *Keep, stop, or not sure.*
2. What is the main reason?

Then ask the team whether the server stays up. If it does not, the host stops it, **runs
the counts one last time** (`use` and `census`: there will be no root to count at
week 8, and the four samples are already judged), gives each member their vault, and deletes the rest as the
consent form says, `index/` included. That is a result, not a failure of the pilot, and
[`MEASURES.md`](MEASURES.md#repeat-use) says how the weeks after it are scored. When the
pilot ends with the server still up, the team decides the same things at the end of
week 8.

## Every week: ten minutes with each member

Weeks 1 to 4, alone with you. Hold them for everyone on one day of the week: the day of
that week's exercise in weeks 2 to 4, after it, and a day of its own late in week 1.
**That day is a session day**, in `field/series.csv` and for the script: the probe below
may make an assistant write to Exograph, and a write you prompted is not use. Ask in
this order; the early questions must not give away the later ones.

1. How has work with your assistants been this week?
2. Was there something a colleague knew or had decided that you needed? What did you do?
3. Have you used Exograph this week, outside our sessions? Tell me about the last time.
4. Did you come across anything a colleague had written in it? Did you put anything in
   for the team?
5. *If they did not use it:* how come? What did you do instead?
6. Was anything in it wrong, or under the wrong name?
7. **The probe**, in a new conversation: "Ask your assistant when the Juniper beta opens,
   and who says so."

If they are willing, they show the conversation of question 3, which has to be from a
day that was no session day. Write `shown` or `said`. Codes for the probe and for
question 5 are in [`MEASURES.md`](MEASURES.md).

**The sample.** For each week the host draws 15 lines and the members judge their own,
as `MEASURES.md` describes: the lines of weeks 1, 2 and 3 at the start of the next
week's session, and those of week 4, up to the day before, in the week-4 session
itself, so that nothing is left to ask in weeks 5 to 8. You receive the sheet without
names or text, its rows in a random order. The host deletes the team's sheet the same
day. It takes the team about ten minutes together.

No answer from a member after two messages: write `no_answer` for the week, and don't
write again until the next.

## Weeks 5 to 8

Send nothing. Hold no session. Do not ask the host how it is going.

At the end of week 8 the host runs the count once more, if the server is still there:
after a stop, the counts taken on the day of the stop are the last, and the conversation
below is held all the same. You ask each member questions 1 to 6 again, about the four
weeks. Then go through the weeks one by one, by their dates:
"Were you away that week? Did you use Exograph in it? Can you show me a conversation from
then?" Each week gets its own `read` and `reason` by the rule in
[`MEASURES.md`](MEASURES.md#repeat-use), and `checkin` is `end`. Last: "Is Exograph still
connected in your assistant?" and "If it disappeared tomorrow, what would you do?" There
is no probe: it would only show what the exercises taught.

## Stop the pilot

Stop, tell the owner the same day, and do not wait for a count, when:

- a member read, or was shown, something outside their reach;
- a write that was answered as written cannot be found;
- a line carries an author that the server was not given: not a shared token or a client
  set up for the wrong person, which are the team's to fix, but a record that differs
  from the credential;
- the recovery drill cannot give the same answers from the restored root, or a restored
  root was served with the vault or the table of someone who had left;
- a token is found in a vault, a log or a backup;
- a member says they were pressed to join or to stay.

Stopping means the host stops the server. The members keep their vaults.
