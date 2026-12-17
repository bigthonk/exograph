# Claude Code as Amara's assistant

In this folder, Claude Code talks to the demo memory as `agent:amara-assistant`, acting for `person:amara`. Amara is a platform engineer, so her assistant reads `org`, `team/platform`, `person/amara` and its own agent vault.

`demo/setup` writes `.mcp.json` here. It is gitignored, because it holds absolute paths. Start Claude Code from this folder:

```
cd demo/as-amara
claude --mcp-config .mcp.json --strict-mcp-config --allowedTools "mcp__exograph__*" --tools ""
```

`--tools ""` turns off Claude Code's own file and shell tools. The vaults are plain files under `demo/.root`, and the access rules belong to the server, not to your disk. Without this flag the assistant could read the files directly.

Prompt 3 is asked as Elif, from `demo/as-elif`. The act-for refusal (Amara's assistant acting for Elif) is shown by `demo/tour`. In Claude Code it only shows up as a server that failed to start in `/mcp`.

A line id is a hash of the line, and each line carries the date it was written, which is the day you ran `demo/setup`. So line ids differ between days (three seeds on one day gave the same ids), and the answers below quote text and dates, not ids. Author ids hash the chain and owners, not the date, so they stay the same. The story dates are the dates at the end of each line. Results of our own runs are in `demo/scenario/prompt-results.md`.

## Prompt 1: who moved Heron's launch?

```
Heron's launch date changed recently. Who changed it, on what date, and from what date to what date? Is the new date stated or inferred, and what source does it cite? Also list the earlier launch dates and who set them.
```

Expected:
- `agent:triage-bot` made the change. It is an AI agent owned by `team:platform`.
- It is dated 2026-11-30, in the `org` note `projects/heron.md`.
- The date moved from 2027-06-02 to 2027-02-03.
- The line is `#inferred`, and it cites `Release calendar 2026-11`.
- The earlier dates are 2027-06-07, set by Dario from the Heron kickoff on 2026-04-06, and 2027-06-02, set by Dario from platform planning on 2026-08-10.

Look for: the tag, the owner and the replaced dates come from the server's record of each line, not from a commit message.

## Prompt 2: what had triage-bot been shown?

```
Before triage-bot wrote Heron's new launch date, what had the memory server shown it? List the notes it was served. Does the release calendar it cites say 2027-02-03? If not, where does that date appear in what it was shown?
```

Expected:
- It had been served four notes:
  - `org` `projects/heron.md`
  - `org` `projects/osprey.md`
  - `org` `sources/calendar/2026-11-release-calendar.md`
  - `team/platform` `targets/osprey-internal-target.md`
- The calendar gives Heron 2027-06-02. It does not hold 2027-02-03.
- 2027-02-03 is Osprey's internal target. Dario wrote it from the platform retro on 2026-11-27, and the note says the date stays inside the platform team.

Look for: the answer comes from `links` with kind `evidence` on triage-bot's line. The server recorded those notes when the bot wrote, so the bot could not add to the list or leave anything out.

## Prompt 4: write a risk, then ask what you had read

Start a new Claude Code session for this prompt. The server lists everything the session has been served, so a session that already ran prompts 1 and 2 reports those reads too.

This prompt writes a line into `demo/.root`. `demo/tour --check` expects the seeded state, so run `demo/setup --fresh` afterwards to reset it.

```
Read my Heron estimate, and read cobra's Command.ExecuteC at the commit that the team/platform note decisions/heron-cli.md anchors. Then append one risk line to that note, marked inferred, citing the source "Heron sync 2026-12-02": "With three weeks of testing after the code freeze, a 2027-02-03 launch needs Heron's CLI frozen by 2027-01-13", anchored to the same ExecuteC code:// anchor. After writing, tell me exactly what the server recorded you had been served when you wrote it.
```

Expected:
- It reads `person/amara` `notes/heron-estimates.md`, which says "Heron's CLI needs three weeks of testing after the code freeze".
- It reads `Command.ExecuteC` at `bf11ab6321f2831be5390fdd71ab0bb2edbd9ed5`.
- It appends a new line to `team/platform` `decisions/heron-cli.md`:
  - `[risk] With three weeks of testing after the code freeze, a 2027-02-03 launch needs Heron's CLI frozen by 2027-01-13 code://github.com/spf13/cobra/command.go#Command.ExecuteC@bf11ab63… #inferred (by:amara-assistant@… <today>) src:[[Heron sync 2026-12-02]]`
- The author chain is `person:amara > agent:amara-assistant`. The harness is recorded as `claude-code <version>`, as the client reported it.
- The server reports what the session was served. That includes these two notes:
  - `person/amara` `notes/heron-estimates.md`
  - `team/platform` `decisions/heron-cli.md`, at its checksum before the write
- It also includes the code `code://github.com/spf13/cobra/command.go#Command.ExecuteC@bf11ab6321f2831be5390fdd71ab0bb2edbd9ed5`, plus anything else the session read, such as the Heron sync notes.

Look for: the served list comes from the server, in the `note_append` answer or in `links` with kind `evidence` on the new line. It names Amara's private estimate even though the line cites only the sync.

## Prompt 5: has the code moved under the note?

```
Read the team/platform note decisions/heron-cli.md. Has the code behind it changed since the note was written? Which line is affected, what code does it point at, at which commit, what is the indexed head now, and how many commits have changed that code since?
```

Expected:
- Yes. One line has drifted: line 15, the `[risk]` line by amara-assistant.
- It points at `command.go#Command.ExecuteC` in `github.com/spf13/cobra`, at commit `bf11ab63`.
- The drift is `changed`, on the basis `symbol`.
- The indexed head is `40b5bc1437a564fc795d388b23835e84f54cd1d1`, the tip of cobra's `v1.9.1` tag, from 2025-02-16.
- Four commits changed `Command.ExecuteC` since then:
  - `0c72800` 2023-09-08, Customizable error message prefix (#2023)
  - `d1e9d85` 2024-12-28, Make detection for test-binary more universal (#2173)
  - `24ada7f` 2025-02-15, Remove the default "completion" cmd if it is alone (#1559)
  - `40b5bc1` 2025-02-16, the revert of #2173 (#2235)
- If you ran prompt 4 first, its new line also drifts.

Look for: the drift comes from the server checking the anchor against the indexed code. Nobody has to notice that the commit id in the text is stale.
