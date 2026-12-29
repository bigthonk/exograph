# Your first Exograph change

Both examples use invented notes. You can leave your own memory and client
settings alone. No model, account, API key or paid service is needed.
Start at the top of a clean checkout. To get one, run

```sh
git clone https://github.com/bigthonk/exograph.git
cd exograph
```

## Try a client with just Python

With Python 3.9 or later, you can disconnect as soon as you have the checkout.
When does the support rota change hands?

```sh
python3 docs/contributing/client.py
python3 examples/current-answer/test_current_answer.py Answers.test_every_case
```

Look for Alice's **Tuesday** decision on line 12 and Bob's **Thursday**
replacement on line 13. The test should report one test and `OK`. It checks
the [cases](../../examples/current-answer/cases.json) including
`changed-wording`, where searching for “support rota” alone misses the new wording.

The [small client](client.py) calls `read` twice using
[recorded MCP replies](../../examples/current-answer/responses.json).
Compare `result["text"]` with the [Markdown](../../examples/current-answer/fixture/vaults/org/policies/on-call.md).
Try printing `line["sources"]` inside the loop. Which meeting did Bob cite?
Replay only knows the recorded requests.

## Run the launch demo from source

On Linux or macOS, have Git, a C compiler and rustup on your path.
With an empty cache, **stay online for setup**. Rustup installs the
[pinned toolchain](../../rust-toolchain.toml) and Cargo downloads dependencies.

```sh
cargo fetch --locked --manifest-path rattle/rust/Cargo.toml
```

Now you can run this demo offline. Use the portable release workspace.
The published 0.1.0 binary predates the command. If you configured a
different Cargo target or output directory, use the executable path from
Cargo's `Running` line for `--binary` below.

```sh
cargo run --locked --offline --manifest-path rattle/rust/Cargo.toml -p exograph -- demo
cargo test --locked --offline --manifest-path rattle/rust/Cargo.toml -p exograph --test demo
python3 docs/contributing/client.py --binary "${CARGO_TARGET_DIR:-rattle/rust/target}/debug/exograph"
```

- The [launch sample](../../demo/memory/replay-v1.json) should show **Friday**
  as Alice's current decision, Thursday as history and Scout's explanation
  as unconfirmed. Add `--without-correction` after `demo` and Thursday stays current.
- The [demo tests](../../rattle/rust/crates/exograph/tests/demo.rs) check both answers,
  a fresh session with the same client and cleanup. Expect four passing tests.
- The Python client should print the same rota lines as before. This time it
  indexes a temporary [fixture copy](../../examples/current-answer/fixture)
  with `sync --no-fetch`, then [speaks MCP over stdio](../../examples/current-answer/tool_client.py)
  as Alice. Both the demo and the client remove their temporary roots.

To try another note, change `policies/on-call.md` to `policies/expenses.md`
in the client and repeat the live call. Lines 12 and 13 now show receipt
thresholds of 50 and 25 euros. Undo the edit when you're done.

The [Larkspur tour setup](../../demo/README.md#run-the-tour) downloads public repositories.
You can skip it for this exercise.

## Choose checks for your change

Run the [checks for both Cargo workspaces](../../CONTRIBUTING.md#the-gates-every-change-passes).
Go back online to fetch the root dependencies with `cargo fetch --locked`.
Full CI checks the frozen root package and the portable release separately.
Use the relevant focused checks below as well.

| Changed area | Where to run | Focused check |
| --- | --- | --- |
| Docs or examples | Repository root | Replay the affected instructions and check the links and expected output. |
| Brain Inspector | `ui/` with Node 22.12+ | `npm ci && npm run check` and the [UI instructions](../../ui/README.md) |
| Portable Rust rewrite | `rattle/rust/` | `cargo test --locked -p exo_mcp` for the MCP crate. Substitute your package. Run `cargo test --workspace --locked` for the workspace. |
| Rattle builds of dialect and native crates | `rattle/` | `python3 rt/check.py` checks native rules. With the [toolchain](../../rattle/TOOLCHAIN.md), run `bazel build //... && bazel test //...` for both trees. |

Cargo runs integration tests such as the [contract comparison](../../rattle/rust/crates/exo_mcp/tests/contract.rs).
Only Bazel builds native `.rt` files and runs Rattle proofs and the native
comparisons with their Rust twins. Rattle needs x86-64 Linux with AVX2 and a
bootstrapped compiler. You can start with the client or docs without it.

## Send a small PR

1. Pick a [starter draft](starters.md) and agree on scope and ownership with a
   maintainer. Branch from current `main`. Keep the example synthetic or public.
2. Follow the [freeze](../decisions/2026-12-23-freeze-the-original.md).
   Leave the [original implementation](https://github.com/bigthonk/exograph/issues/347)
   (root `src/` and `tests/`) for approved compatibility work. New features
   start with a [failing evaluation question](../../CONTRIBUTING.md#the-evaluation-rule)
   and belong in `rattle/rust/` and its [native twin](../RATTLE.md) where applicable.
   A fix needs a failing test. A contract change needs a recorded decision.
3. [Sign off](../../CONTRIBUTING.md#sign-off-every-commit-dco) each commit with
   `git commit -s`. Open the PR against `main`. Include the agreed task, what
   changed, the revision tested (`git rev-parse HEAD`), exact commands, results
   and anything you couldn't run. Remove private data and local paths from output.
