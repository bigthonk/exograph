# The guide for AI agents

A person sends an assistant to `/agents/`. Can it tell what it may read, recover a
decision, and leave an update that the next agent can check? No agent comes here by
itself, and the page connects to nothing.

| File | What it is |
|---|---|
| `index.html`, `agents.css` | The page. It has no script |
| `guide.txt` | The same words, links and code as plain text |

Link to `agents/` from a served page, or to `agents/index.html` where the link should also
work in a copy on disk. `#handoff`, `#evidence`, `#update`, `#words` and `#limits` are its
deep links.

## Change it

Edit `index.html` and `guide.txt` together: a test compares them. In `guide.txt` a link is
a full address. A code block is one of these:

- a call: the tool's name, then its arguments as JSON;
- fields of the answer to the call above it. Objects may be shortened, lists may not, and a
  field that says an answer is incomplete or replaced has to stay;
- the end of that answer's `text`;
- an `{"error": ...}`: what the same call gets when it is sent again.

The test makes every call in page order on a disposable memory, as Cursor working for
Alice. Line ids, author ids, checksums and the stamped day differ from run to run, so it
checks that each one keeps its meaning down the page.

## Check it

From the repository root, with Node 22.12 or later and the
[Playwright setup](../../ui/e2e/README.md) for the browser checks:

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph --bin exograph
EXOGRAPH_BIN=rattle/rust/target/debug/exograph node --test site/agents/guide.test.mjs
node --test site/agents/browser.test.mjs
```

Without `EXOGRAPH_BIN`, the first file still checks the words, the links and the calls
against `docs/contract/tools-v2.json`, and skips the answers.
[`ui/scripts/check-web.sh`](../../ui/scripts/check-web.sh) runs all of it in CI.
