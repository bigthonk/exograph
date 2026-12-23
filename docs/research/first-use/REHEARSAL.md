# Internal rehearsal, 2026-12-23

**This is not a session and not a result.** An AI agent (Claude Opus 5.6) that had
written the kit played the participant, to find out whether the kit works. No person took
part. Nothing here goes into the sheets or into any count.

## What was run

On x86-64 Linux, in throwaway home folders, with release 0.1.0 installed by the README's
command (binary SHA-256 `abf15d65…b93bfad`) and Claude Code 2.1.354 on `claude-opus-5-6`,
one prompt per conversation (`claude -p`).

| Part | How |
|---|---|
| Card 1's page | Its own tests, at phone and desktop size, offline: passed. The zip was packed |
| Cards 2 to 5, `single` | While the kit was being written, with prompts close to the cards |
| Cards 2 to 5, `switch` | With the finished cards; card 4 has since gained "You are still there". The second client was simulated: Claude Code again, in another home folder, connected as `agent:cursor` |
| The checks, the day count, removal from Claude Code | Run as written |

## What it changed in the kit

- **A right answer from the wrong place.** Asked to "remember" the date, Claude Code saved
  it in its own memory. After the date had been saved in Exograph as well, a new
  conversation gave the right day from its own copy and never called Exograph. So recall
  counts only with a call to Exograph, and `own_memory` is a code of its own.
- **A correction that never arrived.** In the `switch` run, "The Juniper beta now opens on
  Thursday 11 March 2027", with no mention of Exograph, was saved only in the second
  client's own memory. The first client then gave 9 March, citing the Exograph note. The
  hint rule would have repaired this before anyone could see whether a person notices, so
  cards 4 and 5 are now an exception, and `stale` is a code of its own.
- **`exograph demo` is not in 0.1.0**, though a source build has it. Card 1 uses the page
  in `site/demo/` instead.
- **One version string, several builds.** Hence the SHA-256. The installed binary had the
  hash of the one in the release's archive for that platform.

These are what one client did once with one set of words. They say what to watch for, not
how often it happens.

## Not rehearsed

Anything that needs a person: time, whether the correction is understood, giving up,
coming back. Nor a real second client, Cursor, Claude Desktop, Codex, macOS, Homebrew, an
interactive session with its permission prompts, a screen share, or a call a week later.
