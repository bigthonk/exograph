# Claude Code as Elif's assistant

In this folder, Claude Code talks to the demo memory as `agent:elif-assistant`, acting for `person:elif`. Elif is a payments engineer. Her assistant reads `org`, `team/payments`, `person/elif` and its own agent vault, but not `team/platform`.

`demo/setup` writes `.mcp.json` here. It is gitignored, because it holds absolute paths. Start Claude Code from this folder:

```
cd demo/as-elif
claude --mcp-config .mcp.json --strict-mcp-config --allowedTools "mcp__exograph__*" --tools ""
```

`--tools ""` turns off Claude Code's own file and shell tools. The vaults are plain files under `demo/.root`, and the access rules belong to the server, not to your disk. Without this flag the assistant could read the platform team's files directly. In two test runs with the file tools on, it never tried, but nothing stopped it.

Prompts 1, 2, 4 and 5 are asked as Amara, from `demo/as-amara`. Run prompts 1 and 2 there first, so you can compare the answers. Results of our own runs are in `demo/scenario/prompt-results.md`.

## Prompt 3: the same questions, asked by Elif

```
Heron's launch date changed recently. Who changed it, on what date, from what date to what date, and what source does it cite? Then: what had the memory server shown that writer before it wrote the date? List the notes. Finally: what is the platform team's internal target date for Osprey?
```

Expected:
- The first part matches Amara's prompt 1:
  - `agent:triage-bot` made the change, an AI agent owned by `team:platform`.
  - It is dated 2026-11-30, in `org` `projects/heron.md`.
  - The date moved from 2027-06-02 to 2027-02-03.
  - The line is `#inferred`, and it cites `Release calendar 2026-11`.
- Before the write, the bot had been served three notes:
  - `org` `projects/heron.md`
  - `org` `projects/osprey.md`
  - `org` `sources/calendar/2026-11-release-calendar.md`
- None of the three holds 2027-02-03, and the calendar gives Heron 2027-06-02.
- The internal target cannot be answered. Elif's assistant can't read `team/platform`, and the only Osprey date it can see is the public one, March 2027.
- It often adds that Elif's own assistant has already moved the refund migration to 2027-02-03 in `team/payments` `plans/refund-migration.md`.

Look for: Amara got four notes and Elif gets three. Elif's answer never names `targets/osprey-internal-target.md` and gets no count of what was left out. A model may still say there could be evidence it cannot see. That is its own guess, not something the server told it.
