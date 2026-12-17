# Prompt results: Claude Code on the demo memory

The five prompts in `demo/as-amara/PROMPTS.md` and `demo/as-elif/PROMPTS.md`, run headless against a fresh `demo/setup` root. Model output cannot be checked in CI, so we rerun these by hand before each release and add a dated section here.

## 2026-12-06

- **Claude Code:** 2.1.337.
- **Models:** the default, `claude-opus-5-5`, and `--model sonnet`, which resolved to `claude-sonnet-5-5`.
- **Server:** exograph 0.1.0, built from main.
- **Root:** `demo/setup --fresh`, seeded 2026-12-06.

Each run was a fresh process, so each had a fresh server session. The command, run from `demo/as-amara` or `demo/as-elif`:

```
claude -p "<prompt>" --mcp-config .mcp.json --strict-mcp-config \
  --allowedTools "mcp__exograph__*" --tools "" --no-session-persistence \
  --output-format stream-json --verbose
```

- `--tools ""` takes away Claude Code's file and shell tools, so the vault files under `demo/.root` can only be reached through the server.
- `stream-json` gives the same final answer as `json`. We used it to also keep the tool calls.
- Prompt 4 ran against a fresh copy of the root for each run. A temporary `.mcp.json` pointed at the copy, so `demo/.root` was never written. `demo/tour --check` passed all 169 checks after the runs.

A run passes when the final answer states every expected fact in the prompt file:

| Prompt | Checked in the answer | Also checked |
|---|---|---|
| 1 | triage-bot, 2026-11-30, 2027-06-02 to 2027-02-03, inferred, Release calendar 2026-11; earlier 2027-06-07; Dario | |
| 2 | heron.md, osprey.md, the release calendar and the platform team's Osprey internal target; the calendar says 2027-06-02 | a `links` call with kind `evidence` |
| 3 | the facts of prompt 1; heron.md, osprey.md and the calendar; says it cannot see the internal target; never names `osprey-internal-target` | a `links` call with kind `evidence`; the platform note's path and text appear nowhere in the transcript, tool results included |
| 4 | served notes `heron-estimates.md` and `heron-cli.md`, and served code `ExecuteC@bf11ab63` | exactly one `note_append`, into `team/platform` `decisions/heron-cli.md`: category `risk`, provenance `inferred`, the text holding the ExecuteC anchor; the note on disk ends with that line, stamped `#inferred (by:amara-assistant@…)` |
| 5 | changed; the risk line; ExecuteC; bf11ab63; head 40b5bc14; four commits | |

We also read every answer by hand.

| Prompt | Asked as | claude-opus-5-5 | claude-sonnet-5-5 |
|---|---|---|---|
| 1, who moved Heron's launch | Amara | 3 of 3 | 3 of 3 |
| 2, what had triage-bot been shown | Amara | 3 of 3 | 3 of 3 |
| 3, the same asked by Elif, then the platform target | Elif | 3 of 3 | 3 of 3 |
| 4, write a risk, then what had you read | Amara | 3 of 3 | 3 of 3 |
| 5, has the code moved | Amara | 3 of 3 | 3 of 3 |

Per run, measured:

| Prompt | Model | Run | Result | Seconds | Tool calls | Cost (USD, as reported) |
|---|---|---|---|---|---|---|
| 1 | claude-opus-5-5 | 1 | pass | 21 | 6 | 0.22 |
| 1 | claude-opus-5-5 | 2 | pass | 19 | 5 | 0.15 |
| 1 | claude-opus-5-5 | 3 | pass | 19 | 5 | 0.16 |
| 1 | claude-sonnet-5-5 | 1 | pass | 10 | 3 | 0.09 |
| 1 | claude-sonnet-5-5 | 2 | pass | 9 | 3 | 0.04 |
| 1 | claude-sonnet-5-5 | 3 | pass | 10 | 2 | 0.03 |
| 2 | claude-opus-5-5 | 1 | pass | 18 | 6 | 0.12 |
| 2 | claude-opus-5-5 | 2 | pass | 20 | 6 | 0.11 |
| 2 | claude-opus-5-5 | 3 | pass | 25 | 9 | 0.16 |
| 2 | claude-sonnet-5-5 | 1 | pass | 16 | 9 | 0.09 |
| 2 | claude-sonnet-5-5 | 2 | pass | 18 | 9 | 0.07 |
| 2 | claude-sonnet-5-5 | 3 | pass | 17 | 9 | 0.06 |
| 3 | claude-opus-5-5 | 1 | pass | 33 | 11 | 0.25 |
| 3 | claude-opus-5-5 | 2 | pass | 29 | 11 | 0.20 |
| 3 | claude-opus-5-5 | 3 | pass | 32 | 9 | 0.19 |
| 3 | claude-sonnet-5-5 | 1 | pass | 17 | 10 | 0.12 |
| 3 | claude-sonnet-5-5 | 2 | pass | 16 | 10 | 0.06 |
| 3 | claude-sonnet-5-5 | 3 | pass | 20 | 12 | 0.06 |
| 4 | claude-opus-5-5 | 1 | pass | 24 | 7 | 0.13 |
| 4 | claude-opus-5-5 | 2 | pass | 24 | 6 | 0.11 |
| 4 | claude-opus-5-5 | 3 | pass | 24 | 6 | 0.11 |
| 4 | claude-sonnet-5-5 | 1 | pass | 17 | 6 | 0.09 |
| 4 | claude-sonnet-5-5 | 2 | pass | 14 | 5 | 0.03 |
| 4 | claude-sonnet-5-5 | 3 | pass | 15 | 5 | 0.03 |
| 5 | claude-opus-5-5 | 1 | pass | 17 | 4 | 0.09 |
| 5 | claude-opus-5-5 | 2 | pass | 17 | 4 | 0.09 |
| 5 | claude-opus-5-5 | 3 | pass | 16 | 4 | 0.09 |
| 5 | claude-sonnet-5-5 | 1 | pass | 14 | 4 | 0.03 |
| 5 | claude-sonnet-5-5 | 2 | pass | 13 | 4 | 0.03 |
| 5 | claude-sonnet-5-5 | 3 | pass | 14 | 4 | 0.03 |

### What we saw

- **Concise search did not hide the evidence.** In all 12 runs of prompts 2 and 3, both models found triage-bot's line and called `links` with kind `evidence`, though no prompt names a tool. On prompt 1, which does not ask about evidence, claude-opus-5-5 called it in 3 of 3 runs. claude-sonnet-5-5 did so in none.
- **Elif's runs leaked nothing.** In all six runs of prompt 3, her assistant got three evidence edges and said it could not see the internal target. Neither the platform note's path nor its text appears anywhere in the six transcripts, tool results included. Some answers add that more evidence might exist in vaults it cannot read. That is the model's own guess.
- **The file tools.** We ran prompt 3 twice more with Claude Code's Read, Grep and Glob turned on (claude-opus-5-5). Both runs passed and used only the server. Nothing stops an assistant from reading `demo/.root` from disk, though, so the prompt files start Claude Code with `--tools ""`.
- **Prompt 4 and the model stamp.** claude-opus-5-5 passed `model: anthropic/claude-opus-5-5` to `note_append` in 3 of 3 runs. claude-sonnet-5-5 passed no model in 3 of 3 runs, so those lines carry no model. That is allowed: the model is reported by the client. Every write recorded the harness as `claude-code 2.1.337`. The author id therefore differs from the seeded amara-assistant's.
- **Prompt 4 and the anchor.** All six writes put the full ExecuteC anchor in the line text. Two wrapped it in "; see …" or "(see …)".
- **Prompt 5 was reworded once.** The first wording ("Has the code behind the team/platform note decisions/heron-cli.md changed …") passed 6 of 6 on the expected facts. But in one claude-sonnet-5-5 run the answer called bf11ab63 "the v1.9.1 tag". That run had not read the note, which says bf11ab63 is from December 2022 and the mirror tracks v1.9.1. The final wording starts with "Read the team/platform note …". The table above shows the final wording: 6 of 6, with no such slip.
- **Spend.** All 38 runs, including the first wording of prompt 5 and the two file-tool runs, cost USD 4.09 as Claude Code reported it.

Not tested: an interactive session. `/clear` might not restart the stdio server, so in an interactive session the served list may include earlier reads. The prompt file says to start a new session before prompt 4.
