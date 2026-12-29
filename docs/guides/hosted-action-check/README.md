# Try the hosted action check as a fresh client

`fresh_client_smoke.py` replays [the guide](../hosted-action-check.md) on a disposable
service on your own machine. It makes a root in a temporary folder, serves it on loopback
and acts as a client that starts with no MCP servers. No model takes part, nothing leaves
loopback and the folder is removed at the end.

## Run it

From the repository root, on Linux or macOS with Git, Python 3.9 or later and an `exograph`
binary:

```sh
python3 docs/guides/hosted-action-check/fresh_client_smoke.py --binary "$(command -v exograph)"
```

Without `--binary` it takes `$EXOGRAPH`, or the debug build that
`cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph` leaves in
`rattle/rust/target/debug/`. The binary only serves the disposable root. The client
side runs without it: the companion is started with a PATH that holds `python3` and
nothing else.

A line for each step goes to standard error and one JSON verdict to standard output.
The exit status is 0 when every step did what the guide says, and 1 when one did not.
The verdict then ends at that step, with a `failure` that names a `reason`.
A wrong option gives 2.

SIGTERM and Ctrl-C are noted and acted on after the step in progress, so that nothing a
step started is lost track of. The service is stopped, the folder removed, the verdict is
`stopped` and the exit status 128 plus the signal. A step waits at most half a minute for
an answer, and longer only for a service that does not start or stop. A signal that comes
during the last step, the cleanup, changes nothing.

| Step | What must happen |
| --- | --- |
| `service` | The guide's configuration is one entry of type `http` and one with a `command`, names no address but its invented one and holds no token. Only then the root is made from the invented [Juniper case](../../../eval/handoff/case.json), with Alice's assistant as the writer and Bob's as the reader |
| `empty` | The client's configuration file has no servers. No tool is offered, and asked to check, the client stops |
| `discover` | The file gets the guide's two entries, with the loopback URL and this checkout's path in place of the invented ones. `search` comes from the entry with a `url` and `action_check` from the entry with a `command`. The file holds `${EXOGRAPH_TOKEN}`, not the token |
| `capture` | Steps 1 to 5 of the guide: `status`, `search`, a detailed `read` of the hit, a complete `read` of its source, and the handoff saved to a file that only its owner can read |
| `proceed` | `action_check` with the saved file answers `proceed` and echoes the references |
| `review` | The writer corrects the launch day in another note. The pinned note keeps its checksum, and the same saved file now answers `review` with the place of the correction |
| `unavailable` | One more reference to a file that is not there gives `unavailable`. So does a reference into the writer's own vault, and so does a companion started without `env`, which is still listed |
| `absent` | Without the second entry, and with a `server.py` path that does not exist, the client stops and says that no check ran. The service refuses the name `action_check`, and `search` still works |
| `guide` | Every JSON block of the guide was replayed, and no two of its names in angle brackets stood for the same value |
| `cleanup` | The service has stopped and the temporary folder is gone |

Each step's `shows` holds what it sent or got: the tools of each entry, the saved
handoff, the three answers and the two stops. Ids, checksums, days and the loopback port
may differ from run to run. No token is printed.

## How the guide is held to the run

Every JSON block of the guide is under a line `<!-- block: name -->`. So that none is
missed, the guide is read line by line and may hold code blocks of four exact forms
only: a line of three backticks and `json`, `sh`, `toml` or `markdown` opens one, and
the next line of three backticks alone ends it. A JSON block without a block line is
refused, and so is a block of another kind whose whole text is a JSON object or list.
An object that names a member twice is refused as well, since a reader would see both.
Every other way Markdown has to show a block of code needs a fence, an indentation or an
HTML tag. So outside the blocks no line may hold three backticks or tildes, a tab, four
spaces in a row, or a `<` before a letter, `/`, `!` or `?`, but for a block line. Inside
a block no other line may hold three backticks or tildes, and the page may not start
with `---`. A block is one of two things. The smoke either sends it (`config`,
`search`), or compares it with what it built or got.
`status`, `found`, `line` and `source-loc` show part of an answer: every member they
show must be in the answer with that value, and a list is shown whole. All other blocks
must be equal to what was sent or got. A name in angle brackets is bound to the value in
its place the first time it is met, and must stand for that value from then on.

Two options exist for trying a change before it is made:

```sh
python3 docs/guides/hosted-action-check/fresh_client_smoke.py --guide /path/to/edited-guide.md
python3 docs/guides/hosted-action-check/fresh_client_smoke.py --checkout /path/to/exograph-checkout
```

`--guide` replays another copy of the page. `--checkout` starts the companion of another
source checkout, which needs only its `examples/action-check/` and
`examples/hosted-smoke/` folders.

## What it does not show

- The client is this script. It reads the JSON form of the configuration, replaces
  `${NAME}` from its environment and gives a started process only what its entry's `env`
  names. A real client may differ. [What was tried](../hosted-action-check.md#what-was-tried)
  with two real clients is in the guide, and was done by hand.
- No model reads the instruction text. Whether an assistant calls the tool and stops is
  not tested.
- The service is on loopback over plain HTTP. TLS, a proxy and a real secret manager are
  not part of the run. The [hosted smoke](../../../examples/hosted-smoke/README.md)
  checks a real endpoint.
- The companion's own cases, such as expiry, drift, revoked credentials and the calls it
  makes, are held by [its tests](../../../examples/action-check/README.md#reproduce).

## Tests

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
EXOGRAPH=rattle/rust/target/debug/exograph python3 -m unittest discover -s docs/guides/hosted-action-check -v
```

The tests run the smoke as a command, in a temporary folder of their own that must be
empty afterwards. They replay copies of the guide with one block changed and expect the
step that replays it to fail, run the companion from a copy of the two folders alone,
stop a run with SIGTERM and with SIGINT while the service starts and while it is being
removed, kill the service under the walk, give it a companion that never answers, and
check the links, the two forms of
the configuration and the instruction text of the guide.
