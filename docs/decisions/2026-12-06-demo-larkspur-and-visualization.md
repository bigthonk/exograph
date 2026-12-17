# The demo is rebuilt on Larkspur, with a live visualization

- Date: 2026-12-06
- Decided by: the owner, accepting the demo plan of 2026-12-06 (a planning document kept
  outside this repository) with its seven decisions all as recommended, then adding the
  visualization
- Status: in effect

## Decision

The old demo showed contract version 1: one vault, one agent, no identities or access.
It is replaced by a demo built on a hand-written scenario, "Larkspur, one week", that
shows what contract version 2 adds. The owner took each of the plan's seven decisions as
recommended:

1. **Front door.** A "Without / With" GIF of `demo/tour` at the top of the README: the
   same questions asked of a plain folder of notes in git and of Exograph. Claude Code is
   the hands-on path. A guided web page as the front door was rejected.
2. **Data.** The hand-written Larkspur scenario (`demo/scenario/larkspur.json`), with eval
   set 2 as an opt-in `demo/setup --full`. Set 2 is too noisy to follow cold.
3. **The old console, `Dockerfile` and `docker-compose.yml`** are deleted, with
   `demo/entrypoint.sh`, `demo/seed-notes/` and `.dockerignore`. Git history keeps them.
   `fixtures/vault/` stays: it is a test fixture, not demo data.
4. **Release binaries** with SHA-256 checksums, built in parallel with the demo
   (`.github/workflows/release.yml`), so a hands-on path need not start with a build.
5. **CI cadence.** The `demo` job runs on every pull request: `demo/setup`, then
   `demo/tour --check`, then the visualization's check.
6. **One identity per Claude Code folder.** `demo/as-amara/` and `demo/as-elif/` each
   hold one `.mcp.json`, so the model cannot blend two identities' answers.
7. **No live-model replay in the contrast.** The tour shows tool output only and calls
   no model. The five prompts for Claude Code are rerun by hand before each release and
   their results dated (`demo/scenario/prompt-results.md`).

## The visualization

After approving the plan, the owner added a requirement in his own words:

> people love visualization ... Having a really kickass ability to see a graphical
> representation of a brain with information flowing through it as it's queried by an
> AI or human user is killer. That's necessary, even.

So the demo also has a live visualization, `demo/viz/`: a local page that draws a root
as one picture, as one identity may see it, and shows each tool call moving through it.
It runs from Claude Code sessions (through a pass-through tap in front of
`exograph serve`), from its own query bar, and from the tour's beats.

## What this changes

- **KICKOFF "Not doing (yet)", Human UI.** Amended for the demo only. The visualization
  lives outside the crate, in `demo/viz/` (Python standard library and hand-written
  Canvas 2D, nothing vendored), and talks to the server only through the eight tools. It
  is not a product module and does not count toward the cap of ten. A human UI inside
  the product is still not being built.
- **KICKOFF rule 2, "no feature without a failing evaluation question".** It does not
  apply to demo tooling outside the crate (`demo/`). Any change the demo needs inside the
  crate still needs a failing evaluation question, or a failing test for a fix, as
  before.
- **The plan's other rules stand.** The demo's data is invented, its repositories are
  public and permissively licensed, its scripts use the Python standard library only, and
  no third-party code is vendored without a licence check recorded in
  `docs/DEPENDENCIES.md`.

## Product follow-ups the demo exposed

Both are inside the crate, so each needs its own decision and, where it changes
behaviour, a failing evaluation question or test:

- **Concise `search` and line text.** A concise hit carries no line text, so a model may
  not see what a line says without a second call. Decide whether concise hits should
  carry it.
- **`unsourced` on `#hunch` and `#inferred` lines.** The server accepts
  `(unsourced - ...)` on a line that is a hunch or an inference, although the grammar
  describes `unsourced` as the owner's own rules and decisions ("owner fiat"). Either
  reject it on those lines, or reword the grammar.
- **`note_append`'s result names its `vault`, and the contract does not.** The binary
  sends `vault` in the result (`src/mcp/types.rs`, `AppendResult`), and the viz reads
  it, but `AppendResult` in `docs/CONTRACT.md` section 3.2 and the table in 7.6 do not
  name it. `demo/viz/fields.json` declares the gap, so `check.py` fails when it widens
  and when it closes. Adding `vault` to the contract is a documentation change.

## Consequences

- `demo/README.md` describes the new demo; the README links it from the top ("See it")
  and from the quickstart.
- The demo is checked on every pull request, so a contract change that breaks its story
  fails CI.
- `tests/public_repo.rs` checks the deleted `Dockerfile` (finding SC-5), so that test
  must change with it. The proposed replacement checks that `ci.yml` and `release.yml`
  pin the same Rust release, which is what SC-5 was about.
- Release archives carry `THIRD-PARTY-LICENSES.txt`, the licence files of every crate in
  the binary (`docs/DEPENDENCIES.md`).
- A product image (Docker) is not part of the demo any more. One can be built when
  hosted mode leaves preview, reusing the old file's patterns (pinned digests, non-root
  user, healthcheck, loopback publish).
