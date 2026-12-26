# From an investigation to a session that has only the memory

Printed by `handoff.py`, which fails when a run differs. The people, the code and the notes are invented, and the script
plays the people. [README.md](README.md#read-it-back) says what the words mean.

## 1. Mara's assistant investigates

On a connection of its own it searches for "overview", and reads the issue, the code and the README. The search shows it:

- `person/mara / sources/talk.md`
- `src/overview.py`
- `team/map / sources/check-run-31.md`
- `team/map / sources/issue-7.md`
- `team/map / sources/tour.md`

The harbour tour was only shown. It is cited nowhere below, and no later step names it.

## 2. A private source cannot go to the team

```text
agent:helper$ check.py --share team/map
Not saved. Claim 1: team/map has no source 'Private talk'. One in another vault cannot be cited from here
```

## 3. A preview, and nothing is written

```text
agent:helper$ check.py --share team/map
Save this to development memory?
  Author    person:mara > agent:helper
  Memory    the one of your opt-in
  Vault     team/map (SHARED with everyone who reads it)
  Note      decisions/overview.md, new: Overview

  [decision] The overview shows every indexed repository  (stated)
    is        a person's decision
    because   a repository nobody wrote about yet is still worth opening
    says      Issue 7 @m1: “Show every indexed repository”
  [finding] The overview draws only repositories that some anchor names  (inferred)
    is        an agent's inference, not a decision
    shows     src/overview.py:1-3 at 025c30bdd5b9: a.repo for a in anchors
  [result] test_overview fails, with one of two repositories drawn  (stated)
    is        an automated result
    says      Check run 31 @m1: “1 of 2 repositories drawn”
    missing   the code revision this is the result for

  Read, and not cited: README.md

Written to the note, word for word. The server fills in <id>, and <day> with the day of the save:

  - [decision] The overview shows every indexed repository (reason: a repository nobody wrote about yet is still worth opening) #stated (by:helper@<id> <day>) src:[[Issue 7]] @m1 (<day>)
  - [finding] The overview draws only repositories that some anchor names code://example.test/lantern/atlas/src/overview.py#repo_markers@025c30bdd5b968b8b605e04484368a5298a1a089 #inferred (by:helper@<id> <day>) (<day>)
  - [result] test_overview fails, with one of two repositories drawn #stated (by:helper@<id> <day>) src:[[Check run 31]] @m1 (<day>)

The write log keeps when this was saved, how many calls that took, and which versions of the sources the save was shown:

  sources/check-run-31.md at sha256:3a194e87464e
  sources/issue-7.md at sha256:362d52a83406

Nothing else shown here is kept: no quote, passage or comparison, and nothing of what was read and not cited.

Reply save, say what to change, or dismiss. After save, the assistant runs, with this proposal:

python3 examples/dev-memory/save.py <code> --config helper.json --share team/map <<< '{...}'
```

If Mara dismisses it, that is all: the memory is as it was. She asks for another word instead. The edited proposal does not pass under the old preview:

```text
agent:helper$ save.py <code> --share team/map
Not saved. This is not what the preview showed: the proposal, a source, the note, the indexed commit or the memory is another. Check it again and show the new preview.
```

Neither does the first one, once somebody added to the issue. The words quoted are still there, but this is not the version Mara saw cited:

```text
agent:helper$ save.py <code> --share team/map
Not saved. This is not what the preview showed: the proposal, a source, the note, the indexed commit or the memory is another. Check it again and show the new preview.
```

## 4. A fresh preview, and the save

Mara reads the new preview and says save.

```text
agent:helper$ check.py --share team/map
Save this to development memory?
  Author    person:mara > agent:helper
  Memory    the one of your opt-in
  Vault     team/map (SHARED with everyone who reads it)
  Note      decisions/overview.md, new: Overview

  [decision] The overview shows every indexed repository  (stated)
    is        a person's decision
    because   a repository nobody wrote about yet is still worth opening
    says      Issue 7 @m1: “Show every indexed repository”
  [finding] The overview draws only repositories that a note anchors to  (inferred)
    is        an agent's inference, not a decision
    shows     src/overview.py:1-3 at 025c30bdd5b9: a.repo for a in anchors
  [result] test_overview fails, with one of two repositories drawn  (stated)
    is        an automated result
    says      Check run 31 @m1: “1 of 2 repositories drawn”
    missing   the code revision this is the result for

  Read, and not cited: README.md

Written to the note, word for word. The server fills in <id>, and <day> with the day of the save:

  - [decision] The overview shows every indexed repository (reason: a repository nobody wrote about yet is still worth opening) #stated (by:helper@<id> <day>) src:[[Issue 7]] @m1 (<day>)
  - [finding] The overview draws only repositories that a note anchors to code://example.test/lantern/atlas/src/overview.py#repo_markers@025c30bdd5b968b8b605e04484368a5298a1a089 #inferred (by:helper@<id> <day>) (<day>)
  - [result] test_overview fails, with one of two repositories drawn #stated (by:helper@<id> <day>) src:[[Check run 31]] @m1 (<day>)

The write log keeps when this was saved, how many calls that took, and which versions of the sources the save was shown:

  sources/check-run-31.md at sha256:3a194e87464e
  sources/issue-7.md at sha256:7fb2578e25ab

Nothing else shown here is kept: no quote, passage or comparison, and nothing of what was read and not cited.

Reply save, say what to change, or dismiss. After save, the assistant runs, with this proposal:

python3 examples/dev-memory/save.py <code> --config helper.json --share team/map <<< '{...}'
```

```text
agent:helper$ save.py <code> --share team/map
Saved, and read back:
  team/map / decisions/overview.md:12 ^<line 1>
    - [decision] The overview shows every indexed repository (reason: a repository nobody wrote about yet is still worth opening) #stated (by:helper@<id> <day>) src:[[Issue 7]] @m1 (<day>)
  team/map / decisions/overview.md:13 ^<line 2>
    - [finding] The overview draws only repositories that a note anchors to code://example.test/lantern/atlas/src/overview.py#repo_markers@025c30bdd5b968b8b605e04484368a5298a1a089 #inferred (by:helper@<id> <day>) (<day>)
  team/map / decisions/overview.md:14 ^<line 3>
    - [result] test_overview fails, with one of two repositories drawn #stated (by:helper@<id> <day>) src:[[Check run 31]] @m1 (<day>)
```

Sent again, for example because the answer was lost, it adds nothing:

```text
agent:helper$ save.py <code> --share team/map
Not saved. There is nothing new to save.
  Already recorded at team/map / decisions/overview.md:12 ^<line 1>
  Already recorded at team/map / decisions/overview.md:13 ^<line 2>
  Already recorded at team/map / decisions/overview.md:14 ^<line 3>
```

## 5. Theo's assistant asks why

Another person's assistant, a new process, and none of the above but the memory.

```text
agent:scout$ recall.py decisions/overview.md --vault team/map
team/map / decisions/overview.md, read by person:theo > agent:scout

Holds now

  team/map / decisions/overview.md:12 ^<line 1>  [decision]
    The overview shows every indexed repository
    is        a person's decision
    because   a repository nobody wrote about yet is still worth opening
    source    Issue 7 @m1, sources/issue-7.md now at sha256:7fb2578e25ab, the version the session that saved this was shown
    says      “m1 mara: Show every indexed repository in the overview, because a repository nobody wrote about yet is still worth opening.”
    saved by  person:mara > agent:helper, <day>
    shown     sources/check-run-31.md (team/map) to the session that saved this. The line does not cite it: no support

  team/map / decisions/overview.md:13 ^<line 2>  [finding]
    The overview draws only repositories that a note anchors to
    is        an agent's inference, not a decision
    code      code://example.test/lantern/atlas/src/overview.py#repo_markers@025c30bdd5b968b8b605e04484368a5298a1a089 (unchanged since)
              | def repo_markers(anchors):
              |     """The repositories the overview draws."""
              |     return sorted({a.repo for a in anchors})
    saved by  person:mara > agent:helper, <day>
    shown     sources/check-run-31.md (team/map) to the session that saved this. The line does not cite it: no support
    shown     sources/issue-7.md (team/map) to the session that saved this. The line does not cite it: no support

  team/map / decisions/overview.md:14 ^<line 3>  [result]
    test_overview fails, with one of two repositories drawn
    is        an automated result
    source    Check run 31 @m1, sources/check-run-31.md now at sha256:3a194e87464e, the version the session that saved this was shown
    says      “m1 ci: test_overview FAILED, 1 of 2 repositories drawn”
    saved by  person:mara > agent:helper, <day>
    shown     sources/issue-7.md (team/map) to the session that saved this. The line does not cite it: no support
    missing   the code revision this is the result for

From a later day: nothing

Replaced or over, and kept: nothing

What an investigation read before a save is not recorded, unless a line cites it.
Nothing here approves a change or permits a deployment.
```

## 6. A correction

Mara decides otherwise in a new issue. Somebody also edits the old one in place.

```text
agent:helper$ check.py --share team/map
Save this to development memory?
  Author    person:mara > agent:helper
  Memory    the one of your opt-in
  Vault     team/map (SHARED with everyone who reads it)
  Note      decisions/overview.md

  [supersedes] The overview shows every indexed repository that is not archived  (stated)
    is        a person's decision
    because   nobody can open them
    says      Issue 9 @m1: “Leave archived repositories out”
    replaces  team/map / decisions/overview.md:12 ^<line 1>: The overview shows every indexed repository (reason: a repository nobody wrote about yet is still worth opening)
    compare   team/map / decisions/overview.md:12 ^<line 1>: The overview shows every indexed repository (reason: a repository nobody wrote about yet is still worth opening)
    compare   team/map / decisions/overview.md:13 ^<line 2>: The overview draws only repositories that a note anchors to
    compare   team/map / decisions/overview.md:14 ^<line 3>: test_overview fails, with one of two repositories drawn

  Read, and not cited: README.md

Written to the note, word for word. The server fills in <id>, and <day> with the day of the save:

  - [supersedes] The overview shows every indexed repository that is not archived (reason: nobody can open them) replaces [[decisions/overview.md#^<line 1>]] as decision #stated (by:helper@<id> <day>) src:[[Issue 9]] @m1 (<day>)

The write log keeps when this was saved, how many calls that took, and which versions of the sources the save was shown:

  sources/issue-9.md at sha256:c1e47da686f7

Nothing else shown here is kept: no quote, passage or comparison, and nothing of what was read and not cited.

Reply save, say what to change, or dismiss. After save, the assistant runs, with this proposal:

python3 examples/dev-memory/save.py <code> --config helper.json --share team/map <<< '{...}'
```

```text
agent:helper$ save.py <code> --share team/map
Saved, and read back:
  team/map / decisions/overview.md:15 ^<line 4>
    - [supersedes] The overview shows every indexed repository that is not archived (reason: nobody can open them) replaces [[decisions/overview.md#^<line 1>]] as decision #stated (by:helper@<id> <day>) src:[[Issue 9]] @m1 (<day>)
```

## 7. Theo's assistant asks again, in a fresh session

```text
agent:scout$ recall.py decisions/overview.md --vault team/map
team/map / decisions/overview.md, read by person:theo > agent:scout

Holds now

  team/map / decisions/overview.md:13 ^<line 2>  [finding]
    The overview draws only repositories that a note anchors to
    is        an agent's inference, not a decision
    code      code://example.test/lantern/atlas/src/overview.py#repo_markers@025c30bdd5b968b8b605e04484368a5298a1a089 (unchanged since)
              | def repo_markers(anchors):
              |     """The repositories the overview draws."""
              |     return sorted({a.repo for a in anchors})
    saved by  person:mara > agent:helper, <day>
    shown     sources/check-run-31.md (team/map) to the session that saved this. The line does not cite it: no support
    shown     sources/issue-7.md (team/map) to the session that saved this. The line does not cite it: no support

  team/map / decisions/overview.md:14 ^<line 3>  [result]
    test_overview fails, with one of two repositories drawn
    is        an automated result
    source    Check run 31 @m1, sources/check-run-31.md now at sha256:3a194e87464e, the version the session that saved this was shown
    says      “m1 ci: test_overview FAILED, 1 of 2 repositories drawn”
    saved by  person:mara > agent:helper, <day>
    shown     sources/issue-7.md (team/map) to the session that saved this. The line does not cite it: no support
    missing   the code revision this is the result for

  team/map / decisions/overview.md:15 ^<line 4>  [supersedes]
    The overview shows every indexed repository that is not archived
    is        a person's decision
    because   nobody can open them
    source    Issue 9 @m1, sources/issue-9.md now at sha256:c1e47da686f7, the version the session that saved this was shown
    says      “m1 mara: Leave archived repositories out of the overview, because nobody can open them.”
    saved by  person:mara > agent:helper, <day>
    replaces  ^<line 1> in decisions/overview.md

From a later day: nothing

Replaced or over, and kept

  team/map / decisions/overview.md:12 ^<line 1>  [decision]
    The overview shows every indexed repository
    is        a person's decision
    because   a repository nobody wrote about yet is still worth opening
    source    Issue 7 @m1, sources/issue-7.md now at sha256:a721933d497c
    says now  “m1 mara: Show repositories in the overview.”
    saved by  person:mara > agent:helper, <day>
    replaced  <day>, by team/map / decisions/overview.md:15 ^<line 4>
    shown     sources/check-run-31.md (team/map) to the session that saved this. The line does not cite it: no support
    missing   the words of Issue 7 @m1 at sha256:7fb2578e25ab, the version the session that saved this was shown

What an investigation read before a save is not recorded, unless a line cites it.
Nothing here approves a change or permits a deployment.
```
