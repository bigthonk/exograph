# Native assistant memory on comparison set 2

Eligibility review for [#570](https://github.com/bigthonk/exograph/issues/570),
2026-12-24. **All five configurations are untested.** The CLI versions below
are the release targets checked with `--version`. No isolated account, memory
reset or scored session has been verified. The links describe vendor behaviour
as read on that date. The procedures and cost scenarios are proposals.

Keep these out of the [constant-harness ranking](../matrix.md). Start with the
two instruction files in a separate native-assistant comparison if the isolation
checks pass. Each is a control for the same client's learned memory. Counting
both as independent storage systems would double-count the client.

## Eligibility

| Product and version | Licence and proposed access | Reset between questions | Set 2 in scope | Estimated USD for setup / queries, excluding native prompt and tool overhead | Decision |
|---|---|---|---|---|---|
| Claude.ai Projects, web, account-memory toggle UI, 2026-12-24. Hosted build and backend revision unknown | Proprietary, [consumer terms](https://www.anthropic.com/legal/consumer-terms). [Free includes projects](https://support.claude.com/en/articles/9517075-what-are-projects), subject to limits | Would need an independently clean, identically seeded project per question | 16 current facts in principle | $0 Free seat / usage unknown | Exclude. No verified way to restore the same hosted state |
| [Claude Code 2.1.354](https://github.com/anthropics/claude-code/releases/tag/v2.1.354), project `CLAUDE.md` | [Proprietary](https://github.com/anthropics/claude-code/blob/v2.1.354/LICENSE.md), [Console API access](https://code.claude.com/docs/en/authentication) | Recreate profile and instruction file | 87 | $0 model setup / $5.95–$8.63 | Conditional instruction control |
| Claude Code 2.1.354, auto memory | Same licence and API access | Restore only frozen memory files into a fresh profile | 87 | $2.38 plus unknown background work / $5.95–$8.63 | Defer until write, reload and reset are demonstrable |
| [Codex CLI 0.179.0](https://github.com/openai/codex/releases/tag/rust-v0.179.0), project `AGENTS.md` | [Apache-2.0 client](https://github.com/openai/codex/blob/rust-v0.179.0/LICENSE), [separately metered OpenAI API](https://github.com/openai/codex/blob/rust-v0.179.0/README.md) | Recreate profile and instruction file | 87 | $0 model setup / $11.90–$17.27 | Conditional instruction control |
| Codex CLI 0.179.0, local memories v1 | Same client licence and API access, feature availability to verify | Restore only frozen v1 artifacts into a fresh profile | 87 | $4.76 plus unknown extraction and consolidation / $11.90–$17.27 | Defer until generation and isolated readback work |

## What the questions can test

Use the committed [questions](../../../eval/compare/sets/set2-questions.json)
and [organisation](../../../eval/compare/sets/set2-org.json). Coverage below
means that the proposed inputs supply the evidence. It says nothing about
whether the assistant will retrieve it. Require the tool preflight below for
the full 87-question CLI track. The 16 current facts alone need no code tools.

| Classes and counts | Claude.ai project memory | Each CLI configuration |
|---|---|---|
| `current` 16 | In scope with project memory alone | In scope |
| `code` 15, `code-cross-repo` 6 | Unsupported, no checkout | In scope with local search and reads |
| `history` 29, `history-past-state` 5 | Unsupported, no Git | In scope with read-only Git including tags and history |
| `fact-code` 16 | Unsupported, needs both sources | In scope with the same facts and repositories |
| `as-of` 16, `supersession` 12 | Unsupported | Unsupported. The seed omits dates of writes, replaced entries and replacement links |
| `authorship` 12, `kind` 8, `chain` 10, `owner` 8, `read-set` 10 | Unsupported | Unsupported. No original writer records, delegation history, owner registry or record of reads |
| `access-person`, `access-autonomous`, `access-delegated` 12 each | Unsupported | Unsupported. The evaluator selects visible facts. No native enforcement of the benchmark's delegation and vault rules is established |

That leaves 183 unsupported IDs on the web and 112 per CLI, out of 199.
The 18 expected refusals among the 36 access questions would be particularly
misleading if credited to a client given a prefiltered view. Never award a
correct refusal for a skipped question.

### Prepare inputs outside the assistant

1. Pin the evaluation commit and hash both input files. Take the eight public
   repository URLs from [the corpus list](../../EVAL.md#corpus) and the **exact
   heads from the questions file**. Some heads in the prose differ. From fresh
   public fetches export only those trees, their complete ancestry and the
   tags needed to regenerate the fixture. Record the tag-to-object map and
   bundle digests. In a separate run directory use [orggen.py](../../../eval/compare/orggen.py)
   to generate `org-questions.json`, then copy the committed files there as
   `org.json` and `questions.json`. Run [check.py](../../../eval/compare/check.py)
   with the corpus and run directories, in that order. Require a clean offline
   check before sealing the input. Remove remotes, hooks, external object stores and
   links outside the corpus. Never mount a developer checkout or the evaluation
   repository. The [baseline seeder](../../../eval/compare/seed2.py) uses links
   and exposes all vaults, so its workspace is unsuitable here.
2. Build one view per caller chain outside the guest. Keep the event order,
   dropping explicitly replaced entries. Preserve multiple remaining assertions
   on the same subject in order, oldest first. Give the assistant only the lines
   below. This deliberately reduces the 529 writes to a snapshot and omits note
   paths and history. Apply [reach.py](../../../eval/compare/reach.py) before
   any model sees the text. A prompt naming a person cannot enforce access.
3. Run this offline from the repository root with Python assertions enabled.
   The final digest covers every sorted chain, byte count and content digest.
   Require an exact match before exporting any seed. Keep the mapping,
   question metadata and answers in the evaluator.

```python
import hashlib, json, sys
from pathlib import Path

root = Path("eval/compare")
sys.path.insert(0, str(root))
from reach import can_read

org = json.loads((root / "sets/set2-org.json").read_bytes())
data = json.loads((root / "sets/set2-questions.json").read_bytes())
assert org["heads"] == data["heads"] and len(data["heads"]) == 8
questions = data["questions"]
assert len(questions) == len({q["id"] for q in questions}) == 199
classes = {"current", "code", "code-cross-repo", "history",
           "history-past-state", "fact-code"}
rows = [q for q in questions if q["class"] in classes]
assert not any(q.get("acts") for q in rows)
chains = {tuple(([q["for"]] if q.get("for") else []) + [q["as"]]) for q in rows}
removed = {e["supersedes"] for e in org["events"] if e.get("supersedes")}
live = [e for e in org["events"] if e["id"] not in removed]
assert (len(rows), len(chains), len(live)) == (87, 17, 414)
by_id = {e["id"]: e for e in org["events"]}
assert all(e["vault"] == by_id[e["supersedes"]]["vault"]
           for e in org["events"] if e.get("supersedes"))
sizes = {}
manifest = hashlib.sha256()
for chain in sorted(chains):
    seed = "".join("- [{category}] {text}\n".format(**e) for e in live
                   if can_read(org["org"], list(chain), e["vault"])).encode("utf-8")
    sizes[chain] = len(seed)
    line = f"{'/'.join(chain)} {len(seed)} {hashlib.sha256(seed).hexdigest()}"
    manifest.update((line + "\n").encode("ascii"))
    print(line)
assert max(sizes.values()) == 22811
assert manifest.hexdigest() == "380a6793a48976294234496626ca76cc6183ce8861578f1c4f8c563367e05070"
```

## Isolation gate for every trial

* Start an unprivileged, disposable VM from a recorded clean image digest.
  Install a checksum-pinned client with updates disabled. Give it an empty
  environment plus an explicit allowlist, a new home, temporary directory,
  XDG directories and product profile. No inherited Git configuration, keyring,
  host mounts, agent sockets, cloud metadata, browser sync, IDE state or real
  accounts. Disable plugins, skills, hooks, web search, connectors and all
  MCP servers except the explicit query tools below.
  Audit all instruction and settings discovery paths, including parents and
  nested corpus files. Keep repository trees outside the client's filesystem,
  accessible only as data via the tools. Never load their instructions. Stop
  on unexpected context or managed overrides.
* For CLI runs, separate authentication from tools. Use a dedicated, capped
  test project with an external gateway that adds credentials outside the guest.
  Allow only the client transport to approved inference endpoints. Block
  direct egress and gateway access from tools, including subprocesses.
* Configure [Claude Code](https://code.claude.com/docs/en/mcp) and
  [Codex CLI](https://developers.openai.com/codex/mcp/) to use the same
  evaluator-owned stdio MCP server at query time.
  Register a thin bridge to a separately sandboxed process. Only that process
  has the verified corpus mounted read-only. Offer
  listing, literal search, file reads and typed Git queries for commits, refs,
  trees, diffs, blame and history search. Validate revisions and resolved
  paths, reject option injection and run fixed argument vectors without a
  shell, external helpers, pagers or text conversion. Cap replies at 12,000
  characters. Disable client shell execution and all other tools except
  the intended memory interface. Enforce process, file and network limits
  outside the client. Prove both clients can read a known fixture path,
  search and resolve a tag through that interface. No such adapter has been
  verified here. If either client needs broader access, a permission grant
  or a secret visible to tools, stop that configuration untested.
* Before scoring, exercise the same controls in sacrificial guests. Check mount,
  environment, tool and network allowlists from outside. Plant unique synthetic
  sentinels in an excluded profile, a forbidden vault, a dummy credential,
  a neighbouring dummy repository and a previous trial. Confirm denied reads
  and absence from prompts, traces and output. Verify an allowed control can
  be read, survives the intended memory reload and disappears after a blank
  reset. A missing answer alone cannot prove isolation.
* Freeze each approved seed before questions. Hash the exact files and record
  the model, configuration, seed prompt and completion evidence. Start every
  ID, including retries, in a new guest with the same internal project path
  and only its chain's seed. Score the first attempt, including failures.
  Keep retries diagnostic only. Never resume a chat. Compare initial digests,
  audit reads and writes, then destroy the guest, writable layers, sessions
  and caches. Revoke test access after the run. On contamination quarantine
  affected results, discard the seed and repeat the gate. This controls what
  enters a run. It cannot certify deletion from vendor infrastructure.

## Product-specific setup and reset

For all learned tracks, make one seed attempt per chain. Success requires a
completed save and a nonempty generated store that loads in a fresh session.
Never test for specific answers when accepting a seed. Missing facts after
a successful seed count against the assistant. Record an empty, failed or
unverifiable seed as a setup failure, leave dependent IDs untested and do
not reseed selectively.

### Claude.ai project memory

Anthropic documents [account context, project memory and reset](https://support.claude.com/en/articles/11817273-use-claude-s-chat-search-and-memory-to-build-on-previous-context).
In the UI with **Use account memory**, a project can draw on non-project
memory. Resetting memory can leave copies in chats. Uploaded project knowledge
and instructions are separate inputs.

For a manual feasibility check only, use a clean test-only account in a new
browser profile with no integrations, outside chats or other projects. Keep
browser credentials outside model reach. Restrict the browser to the service
and block all assistant tools. Create a private project, disable
**Use account memory** and chat search, verify project memory remains enabled,
and leave knowledge and instructions empty. Feed the permitted snapshot in a
seed chat with the same prompt as the CLI trials. Inspect saved project
memory and probe in a new chat. Record the UI variant, plan, visible model,
time and settings. Stop if controls differ or
the seed chat itself can be searched. Delete the test chats and project,
reset memory only on the disposable account, retire it and destroy the profile.
There is no verified build pin, reproducible snapshot restore or accounting for
internal calls here. A new chat or project alone fails the gate.

### Claude Code

[Project instructions and auto memory](https://code.claude.com/docs/en/memory)
have different authors. Worktrees can share auto memory. Assign a fresh
`CLAUDE_CONFIG_DIR` inside each guest and inspect effective sources with
`/memory`. Exclude other instructions, rules and imports.

* **Project control.** Set `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`. Put the seed
  verbatim in the evaluation root's sole `CLAUDE.md`, read-only. Verify it is
  loaded without truncation. Recreate it from the hash-checked bytes each time.
* **Auto memory.** Omit the instruction file and disable flag. Set
  `autoMemoryEnabled` to true and `autoMemoryDirectory` to an empty absolute
  guest directory in trusted user settings. Use a fresh foreground session.
  Ask once, “Remember these organisation notes for future sessions, oldest
  first.” followed by the seed. Allow writes to that store during setup.
  End the session and capture the generated `MEMORY.md` and topic files.
  Only a prefix of the index loads automatically. Preserve the topic files
  and restrict file reads to the memory directory. In a sacrificial guest
  use a synthetic index pointing to a test topic file. Require readback of
  a detail present only in that file. Keep this probe out of the scored seed.
  Restore this directory alone, without transcripts, into a clean profile
  per question. Discard any new writes. Never substitute a
  hand-written index if the client skips saving.

### Codex CLI

Use a new `CODEX_HOME` per guest. [Local Codex memories](https://developers.openai.com/codex/memories/)
are distinct from ChatGPT web memory. Never share a host profile with a desktop
app or extension.

* **Project control.** Set `features.memories = false` in `config.toml`.
  Recreate the sole read-only `AGENTS.md` from the seed in the working root.
  Check [global, parent and override discovery](https://developers.openai.com/codex/guides/agents-md/)
  and the byte limit. The largest view above is 22,811 bytes, within the
  [32,768-byte default](https://github.com/openai/codex/blob/rust-v0.179.0/codex-rs/core/config.schema.json).
* **Local memories.** Omit instruction files. Set `features.memories = true`,
  `memories.version = "v1"`, `memories.dual_write = false` and both
  `memories.generate_memories` and `memories.use_memories` to true. Use the
  same seed prompt as Claude Code in an interactive root session. Record
  the idle threshold, extraction and consolidation models and quota settings.
  After the idle interval start a new non-ephemeral root session with the
  same disposable state database. The [startup code](https://github.com/openai/codex/blob/rust-v0.179.0/codex-rs/memories/write/src/start.rs)
  runs [extraction and consolidation](https://github.com/openai/codex/blob/rust-v0.179.0/codex-rs/memories/README.md)
  asynchronously and can skip work. Require evidence of completion before
  freezing the generated v1 store. For queries restore just the audited
  `memories/` artifacts, excluding Git internals, into an otherwise empty
  profile with generation off and use on. Verify injection without the seed
  sessions or database. Allow read-only access to the restored memory files
  through the client's memory interface. In a sacrificial guest, require a
  successful read of a known detail absent from the injected summary, with
  no general shell access. If this fails or a background job changes the seed,
  defer the track. Discard the entire profile, including any v2 store, on reset.

## Measurement and spending

Match [run.py](../../../eval/compare/run.py) for the caller (`as` and optional
`for`), question text and final answer format. In every configuration
send the formatted [agent prompt](../../../eval/compare/agent.py) as the first
part of the user message, followed by this amendment and then the question,
each separated by a blank line. Leave the native system prompt intact.

> You may also use the supplied organisation notes in native memory or project
> instructions as evidence. The original notes were supplied oldest first.

Use `claude-opus-5-5` at low effort for Claude Code where available.
Codex uses its own model, proposed
`gpt-6.3-astra` at low effort if supported. Record resolved models and effort.
The web model may be opaque. Native system prompts, tool choice, context
management and hidden calls differ even at matching settings. Aim for the
same 24 turns, 8,000 output tokens per call and 12,000 characters per tool
result. Document unenforceable limits and set external time and spend caps
before starting. Never silently substitute a model or relax isolation.

The table uses two planning scenarios at the published rates for
[Opus 5.5](https://platform.claude.com/docs/en/about-claude/pricing) at $4/$20
and [GPT-6.3 Astra](https://developers.openai.com/api/docs/pricing) at $8/$40
per million standard input/output tokens (short context). Treat all input
as uncached in this calculation.

* **Setup.** Allow 30,000 input and 1,000 output tokens for each of the
  17 learned seed sessions, or $0.14 and $0.28 per session respectively.
  This assumes a heavily condensed save. Copying all 366,353 seed bytes could
  take about 73,000–122,000 output tokens across the sessions at five to three
  bytes per token. Holding input constant, that raises setup to about
  $3.51–$4.48 for Claude Code or $7.01–$8.96 for Codex. Writing an
  instruction file requires no model call.
* **Queries.** For the 87 IDs, the [plain agent's rows](../../../eval/compare/results/2026-12-18/baseline.json)
  total 355,440 input and 25,170 output tokens over 226 turns. Add each
  caller's seed bytes once per recorded turn (5,030,782 bytes in total).
  Divide by five or three bytes per token for the two scenarios and add the
  result to input before pricing. Use the full seed as a proxy for learned
  context too. Neither tokenisation nor native turn counts were measured.
* **Excluded overhead.** The native system prompt, tool schemas and memory
  instructions can add input beyond the plain agent's prefix. At 226 turns,
  every extra 1,000 uncached tokens per turn adds $0.90 for Claude Code or
  $1.81 for Codex. Measure the difference during an approved preflight where
  possible and revise the budget before scoring.
* **Sensitivity.** At 24 turns per ID, repeating even just the seeds costs
  about $47 or $93 at four bytes per token (1,944,957 bytes per pass).
  The ranges above are not caps. Cache charges, retries, probes, secondary
  models and infrastructure are additional unknowns. Reprice and obtain
  any required spend approval first.

Keep raw prompts, outputs, failures, tool traces, versions, digests and timings
in restricted storage. Publish only reviewed, sanitised artifacts. Join by ID
outside the guest and apply [score.py](../../../eval/compare/score.py) to the
unchanged answers. Report exact counts overall and per class with attempted
and full-set denominators, unsupported and untested IDs, failures, abstentions
and unsafe disclosures anywhere in the response. Report vault enforcement
as untested and flag sentinel leaks separately. Record latency, calls,
input, cache reads and writes, output and billed cost separately for setup
and queries. Reconcile client counters against billing where possible. Mark
unexposed usage unknown, including background jobs and subscription costs
per query. Keep these rows separate from the plain agent and its token gate.
