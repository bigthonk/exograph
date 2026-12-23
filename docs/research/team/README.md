# A team pilot: one engineering team, eight weeks

Will my colleagues choose to keep using this? This is the kit for finding out with one
engineering team that opts in: four supervised weeks on a server the team runs for itself,
four more weeks left alone, and then a count of who still uses it.

**Status: nothing has been observed.** No team has been asked and nobody has been
recruited. The sheets are blank. The only run so far is a
[rehearsal by a script](rehearsal/README.md), with invented people on one machine, which
says nothing about people. What a real team does will be written in [`field/`](field/README.md)
and nowhere else.

| File | For |
|---|---|
| [`CHECKLIST.md`](CHECKLIST.md) | The owner and the host: what must be true before the first session. Hosted readiness, consent, limits and recovery |
| [`PROTOCOL.md`](PROTOCOL.md) | The supervisor: the eight weeks, the four exercises (membership, handoff, departure, recovery), the weekly questions, and when to stop |
| [`MEASURES.md`](MEASURES.md) | The scorer: how repeat use and attribution errors are counted and reported |
| [`CONSENT.md`](CONSENT.md) | The consent template, one form for each person |
| [`measure.py`](measure.py) | The host: the counting script. It reads the vaults and prints counts |
| [`field/`](field/README.md) | The blank sheets, and the only place for results from people |
| [`rehearsal/`](rehearsal/README.md) | The rehearsal: a script that plays the four exercises against a local server, and what its run showed |

## The owner decides first

No team is approached, and no server is started for one, until the owner has approved each
of these. [`CHECKLIST.md`](CHECKLIST.md) has the same list with what to check.

- [ ] The team: which one, who asks them, and with what words
- [ ] Who hosts the server, on which machine, and who can log in to it
- [ ] How members reach it: a loopback address through SSH, or a proxy with TLS on the server's own machine. Never a public address without one
- [ ] The Exograph build, and that hosted mode, a preview, may be used by people for the first time
- [ ] The consent form with its blanks filled in, and whether sessions are recorded
- [ ] What the team may put in the memory: its own work, or invented content only. With invented content only, the exercises and the attribution checks can be run and **the pilot's question cannot be answered**: repeat use is use for one's own work ([`MEASURES.md`](MEASURES.md#the-four-counts-that-are-reported))
- [ ] How teammates share: an explicit write to the team's vault or the organisation's, which is all there is today, or what the sharing decision of #421 says once it is made
- [ ] Where the filled sheets are kept, who can open them, and when they are deleted
- [ ] What may be published afterwards
- [ ] Payment, or none

The pilot adds no tracking or telemetry to Exograph. What is known comes from the files the
server already writes, from asking, and from what members choose to show.

## Who takes part

One team of four to eight engineers who already work with AI coding assistants and with
each other. Each member decides alone whether to join, on a form of their own; a team
lead cannot join for them. The pilot runs if at least three join. Someone who does not
join gets no credential and no vault, and is not named in the server's config.

Leave out a team the owner works in, and anyone who has worked on Exograph: they know
what it is meant to do. People who took part in the
[first-use study](../first-use/README.md) may take part, and it is noted, because they have
seen the correction exercise before.

Three roles, held by different people where the team's size allows:

| Role | Does | Sees |
|---|---|---|
| Supervisor | Runs the sessions and the weekly questions, keeps the sheets | Counts, codes, and what members show. Never the server, a vault or a token |
| Host | A member of the team, or its administrator. Runs the server, issues and revokes credentials, makes backups, keeps the record of removals, runs `measure.py` | Everything on the machine: every vault is a folder of text files there, private ones too, and the words each assistant recently searched for |
| Member | Uses Exograph in their own work, and judges their own lines in the weekly sample | Their own vault, the team's, the organisation's, and those of the agents they own |

## What happens

| When | What | Who is there |
|---|---|---|
| Before | The checklist, the consent forms, a restore that worked | Owner, host, supervisor |
| Week 1, day 1 | Kick-off and the **membership** exercise, 60 minutes | Everyone |
| Week 2 | The **handoff** exercise, 30 minutes | Three members, supervisor |
| Week 3 | The **departure** exercise, 30 minutes | A volunteer, the host, a colleague, supervisor |
| Week 4 | The **recovery** drill, 45 minutes, then each member's private choice | Host, two members, supervisor; then every member, alone |
| Weeks 1 to 4 | Ten minutes with each member every week, on the day of the exercise (in week 1, a day of its own), and a sample of 15 lines of each week, judged at the next session (week 4's in its own) | Member and supervisor; the team for the sample |
| Weeks 5 to 8 | Nothing. No sessions, no reminders | |
| End of week 8 | One last count, and ten minutes with each member | Host, then member and supervisor |

The exercises use invented content, the Juniper beta of the first-use study, so the
supervisor knows the right answers without reading anyone's notes. Between them the team
uses Exograph for its own work or not at all, and that is what is counted.

## Versions

A result belongs to one team, one Exograph build and one config of people. They are a
*series*, named in every sheet.

- **Exograph.** One build for the whole pilot: a published release, or one commit built
  from source. `exograph --version` cannot tell builds apart, so record the SHA-256 of
  the binary on the host. The repository holds two implementations, the original (`src/`,
  frozen) and the rewrite (`rattle/rust/`); say which was built. If the build has to
  change, that is a new series, and counts from two series are never added together.
- **Clients.** Each member records the name, version and model of each client they
  connect. People keep the version they have.
- **The kit.** Record the commit of this folder that the supervisor and the host worked
  from.

## Related work

- **#349** asked the rewrite for hosted commits, a graceful stop and client
  registration. The pilot depends on the first two, and the rehearsal saw both on the
  rewrite and on the original. `exograph init` registers a local server only: connecting
  a client to a hosted server is done by hand, and has not been rehearsed with any real
  client.
- **#419** is designing backup verification and a guided restore. Until it lands, the
  recovery drill here is the manual procedure of [`eval/restore/README.md`](../../../eval/restore/README.md)
  with the hosted differences listed in the checklist. A date of "last verified recovery"
  is written down only when a drill measured one.
- **#421** is designing a preview of what will be shared, and asks for a sharing-policy
  decision. This pilot adds no way of sharing. Members share by naming the team's vault
  or the organisation's in a write, and by nothing else, and the consent form says what
  that means.
- [`eval/team_turnover/`](../../../eval/team_turnover/README.md) checks who reaches what
  across a change of membership, for seven agents, in local mode. The rehearsal here does
  not repeat it: it adds the hosted server, credentials, and the backup.

## What one team can and cannot show

One team is one case. It can show that a team *can* keep using Exograph, or name what
stopped this one. It cannot say how many teams would.

- Report people as counts: "4 of 6", never a percentage.
- The members know each other and the supervisor. People are polite about a tool
  someone they know brought, and try harder when asked each week. Weeks 5 to 8 are
  there because of this, and count for more than weeks 1 to 4.
- A lead who joins makes joining the normal thing to do. Ask each person alone, and
  never report who declined.
- The exercises teach the product. A member who replaced a date in week 2 knows how to
  do it in week 6; someone who installs Exograph alone does not.
- The sample of lines can bound how often attribution is wrong, not find rare errors:
  no error in 15 judged lines of a week still fits a rate of up to 22% among that week's
  lines (95% interval), it says nothing of the lines nobody could judge, and the four
  weeks together give an estimate with no interval.
- Reading is in no vault, and the pilot does not use the server's record of recent
  calls. A member who only ever reads is seen through what they say or show, and through
  nothing else.
