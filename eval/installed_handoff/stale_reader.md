# Does an open Linux reader use the replacement binary?

After [running the installed handoff](README.md#run-both-directions), keep
`EXOGRAPH` set to the portable checkout build. Stage and checksum the
[published Linux x86-64 v0.2.0 archive](README.md#release-and-checkout-results)
as described there. From the repository root run

```sh
export BEFORE=target/release-check/exograph-v0.2.0-x86_64-unknown-linux-musl/exograph
python3 eval/installed_handoff/stale_reader.py --before "$BEFORE" --after "$EXOGRAPH"
python3 eval/installed_handoff/stale_reader_test.py -v
```

Use only trusted Linux executables you have approved. Both must report
the same MCP version. This pair reproduces [#1196](https://github.com/bigthonk/exograph/pull/1196)
with two different 0.2.0 builds. The live tests expect the release to lack
`codex-workflow` and the checkout to offer it. Without both environment
variables they skip the live cases. Use Python 3.11+ with Git, `claude`
and `codex` on PATH. The driver needs readable and executable child images
under `/proc` and a temporary filesystem that allows execution and links.

## Read the result

Expect exit zero and `PASS`. Each row starts from a new synthetic farm and
isolated client homes. The driver copies the inputs and registers a disposable
hard link through `init`. Blair's Codex reader finds Monday. With that pipe
still open, the driver atomically replaces the launch path with a symlink,
Mira supersedes Monday and a second reader starts from the same registration.

| Target of the new link | Held image | Fresh image | Expected result |
| --- | --- | --- | --- |
| Original file | Release | Release | `stable alias: restart=no` |
| Replacement file | Release | Checkout | `swap: restart=yes` |

**Restart the held MCP server connection to use the replacement when its
image differs from the verified fresh launch.** The unchanged alias needs
no restart. Both readers can see a new note immediately while running
different code. No real client is restarted or reconfigured by this drill.

The output separates four observations.

* **Registration** comes from `codex mcp get exograph` and the command and
  arguments in the temporary profile. Python launches that command twice.
* **Executable identity** compares SHA-256 of each live child's
  `/proc/<pid>/exe` with the staged original and the configured file.
  Each pipe independently supplies its version and caller through `status`.
* **CLI capability** runs `codex-workflow --help` separately through each
  verified child image. Only explicit unknown-command output with exit 2
  means absent. Successful command-specific usage means present. Equal help
  can occur with different bytes. This checks dispatch only.
* **Live MCP behavior** comes from each open pipe. A complete search for
  `orchard pickup` must link to Mira's exact Friday write. Detailed reads
  verify the replacement, checksums and the revised plan's `m2` passage.
  Alex first retrieves the private canary through the sender's installed
  server. Blair must never see the canary or Alex's vault and both of
  Blair's complete `locker key` searches must have zero hits.

Missing or ambiguous observations give `unknown` and a nonzero exit. A
missing hit, incomplete page, truncated read or failed launch cannot prove
absence or a safe restart decision. A failed control or an identical pair
of swap inputs also fails the drill. Investigate and rerun before relying
on a result. The test uses real local CLI registration and stdio, with
scripted tool selection. It does not exercise interactive clients, a hosted
connection, workflow installation, model decisions or other platforms.
