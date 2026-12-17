# Sourcebot

Looked at on 2026-12-03 (probe) and scored on 2026-12-06. Three releases were started:
v6.1.3 (the latest, released 2026-11-30), v5.1.16 and v4.17.4 (released 2026-05-30).
**Every score here is from v4.17.4**, for the reason given below. About 4,050 stars on
2026-12-03. Revised 2026-12-11: every statement below is from the project's own
repository at the tag [`v6.1.3`][repo] or its documentation, read on that date, or from
the committed result file. Findings that rested only on the unpublished probe were
removed, except one measurement in which Exograph comes off worse, which is marked.
`../README.md` says how these pages were made.

## What its own material says

- **What it is.** Sourcebot is "a self-hosted code context layer for humans and AI
  agents", with an
  MCP server that "exposes code search, file reading, and symbol definitions and
  references for the repos you've indexed". "Permission syncing controls access based
  on your code host's repository permissions" ([README][readme]).
- **The licence file is MIT** ([`LICENSE.md`][licence]).
- **From v5.0.0, MCP is under the enterprise licence.** The changelog for 5.0.0
  (2026-06-04): "[**Breaking Change**] Relicensed Ask Sourcebot and MCP under ee"
  ([changelog][changelog]).
- **From v6.0.0, a deployment must be registered and activated.** The changelog for
  6.0.0 (2026-10-10): "[**Breaking Change**] Deployments must now be registered and
  activated by an owner, including on the free Basic plan, which is limited to five
  seats", and "[**Breaking Change**] Removed anonymous access"
  ([changelog][changelog]). The upgrade guide says the Basic plan "is free but requires
  an activation code", requested with an email address; that until activation the
  deployment is in a restricted mode in which search, Ask, file browsing, the REST API
  and the MCP server are blocked; and that a deployment that "can't reach the license
  server for 7 days ... enters restricted mode until it reconnects"
  ([v5 to v6 guide][v6guide]).
- **Telemetry in v6 follows the licence.** "Starting in v6, telemetry is only disabled
  when your license includes it" ([v5 to v6 guide][v6guide]).
- **The public repository at v6.1.3 holds no application source.** The tag has 58
  files: the README, the licence, the changelog, a compose file, a `.gitignore`, 17
  configuration schemas, two tool scripts, three editor settings files and 31 files of
  GitHub metadata (counted on 2026-12-11 from the tag's tree).
  The compose file runs the image `ghcr.io/sourcebot-dev/sourcebot`
  ([`docker-compose.yml`][compose]).
- **History tools in v6.1.3 are marked enterprise.** The 6.1.3 changelog lists
  `get_commit`, `get_blame`, `get_line_history` and pull-request tools for the MCP
  server, each marked `[EE]` ([changelog][changelog]).

## Why v4.17.4

The evaluation runs every tool on one machine with no account at a vendor. By the
project's own documentation v6 answers nothing until it is activated, and v5 puts MCP
under the enterprise licence. v4.17.4 is the newest release whose MCP server ran
without either. It is six months older than the latest release, and nothing here
describes what v6 can do once activated.

## Set 2, on v4.17.4

`eval/compare/results/2026-12-06/sourcebot.json`, one run of 199 questions on
2026-12-06: **75 exact**, 51,061 input tokens per exact answer.

| Group | Exact |
|---|---|
| Access | 18 of 36, all of them NOT_AVAILABLE where that is the expected answer |
| Authorship, chain, kind, owner | 0 of 38 |
| Read-set | 0 of 10 |
| As-of, current, supersession | 2 of 44, both NOT_AVAILABLE |
| History | 34 of 34 |
| Code | 21 of 37 (code 15/15, code-cross-repo 6/6, fact-code 0/16) |

How it was set up (`eval/compare/system_sourcebot.py`): Docker Compose, one `git`
connection over the eight repositories mounted read-only, one user and one API key,
every advertised tool passed to the agent unchanged. It stores no memory, so every
organisational question is unanswerable and 20 of its 75 points are abstentions
(`../matrix.md`, "Abstentions"). Its 55 real answers are every code, code-cross-repo,
history and history-past-state question of the set.

**It is the only other tool that answered every history question**, as Exograph and,
bar one, the plain agent did.

## Seen only in the probe

The probe's output is not published, so this cannot be checked here. It is kept because
Exograph comes off worse.

- v4.17.4 indexed the eight repositories in under a second, against Exograph's 24 s,
  which also covers the history of 9,554 commits.

## Not tried

Anything on v6.1.3 beyond start-up, including its blame, line-history and pull-request
tools. Also permission syncing, scoped tokens, SSO, and index freshness after new
commits.

## What it means for Exograph

At v4.17.4 Sourcebot put code search and commit history behind MCP for many
repositories, and on set 2 it answered every code and history question. The current
release needs activation with the vendor and licenses MCP separately, which rules it
out for a deployment that must run with no outside account; that is a constraint of
this evaluation and of some users, not a judgement of the product. Sourcebot does not
store what people and agents know, which is the part Exograph is for.

[repo]: https://github.com/sourcebot-dev/sourcebot/tree/v6.1.3
[readme]: https://github.com/sourcebot-dev/sourcebot/blob/v6.1.3/README.md
[licence]: https://github.com/sourcebot-dev/sourcebot/blob/v6.1.3/LICENSE.md
[changelog]: https://github.com/sourcebot-dev/sourcebot/blob/v6.1.3/CHANGELOG.md
[compose]: https://github.com/sourcebot-dev/sourcebot/blob/v6.1.3/docker-compose.yml
[v6guide]: https://docs.sourcebot.dev/docs/upgrade/v5-to-v6-guide
