Exograph gives your AI assistants a shared memory: Markdown notes on your own computer, with who said what and why. It is **pre-alpha**. This release adds a web UI and is the first one built from the [portable Rust rewrite](https://github.com/bigthonk/exograph/tree/v0.2.0/rattle/rust).

## New since 0.1.0

- **See your memory.** `exograph ui --open` shows your notes as a map in the browser, with search, recent activity and a review queue. It listens on your own machine only and is a preview.
- **Try it with nothing set up.** `exograph demo` replays a handoff between two simulated assistants, offline, in a temporary folder.
- **Add a repository without a restart.** Run `exograph repo add .` in a full clone. Running servers pick it up.
- **Ask in your own words.** Searching notes for "When does Kestrel launch?" now finds the line. In 0.1.0 the question mark hid it.
- **Fewer silent failures.** An assistant is told when its correction points at no existing line, and `status` says why a repository could not be fetched.
- **Your Codex settings stay yours.** `exograph init` leaves a server named `exograph` that Codex already has, and says how to replace it. 0.1.0 replaced it without asking.

## Install

macOS or Linux, on 64-bit Intel, AMD or Arm. You also need `git`. There is no Windows build.

```sh
curl -fsSL https://github.com/bigthonk/exograph/releases/download/v0.2.0/install.sh | sh
~/.local/bin/exograph init
```

Or `brew install bigthonk/tap/exograph`, then `exograph init`. `cargo install exograph` still builds 0.1.0.

The installer checks the archive it downloads. To check and read the installer first, run this in an empty folder. On macOS, write `shasum -a 256` in place of `sha256sum`.

```sh
curl -fsSL -O https://github.com/bigthonk/exograph/releases/download/v0.2.0/install.sh -O https://github.com/bigthonk/exograph/releases/download/v0.2.0/SHA256SUMS
grep ' install.sh$' SHA256SUMS | sha256sum -c -
less install.sh
sh install.sh
```

## Upgrade from 0.1.0

1. Quit every assistant that uses Exograph, and any server you started yourself.
2. Copy your memory: `cp -Rp ~/exograph ~/exograph-before-0.2.0`. Use your own folder if it is elsewhere. A Git remote is no substitute, because Exograph does not commit local notes.
3. Run the `curl … | sh` line above. If you used Homebrew, run `brew update && brew upgrade bigthonk/tap/exograph` instead.
4. Check that `exograph --version` says 0.2.0 (`~/.local/bin/exograph --version` if the command is not found), then start your assistants again. You don't need to run `init` again.

Your notes and settings are used as they are. Notes can be searched at once, and code once a server has indexed it again.

**To go back,** quit your assistants and run the installer of 0.1.0:

```sh
curl -fsSL https://github.com/bigthonk/exograph/releases/download/v0.1.0/install.sh | sh
```

0.1.0 reads the notes that 0.2.0 wrote, so you can leave your memory where it is. Putting the copy back also takes away everything written since. The Homebrew tap only has the newest version: run `brew uninstall exograph` first. The installer puts the program in `~/.local/bin`, so change the path in each assistant's settings.

## Your data

- Your memory is a folder, `~/exograph` unless you chose another. Any program that can read your files can read it, and local access rules don't prevent that.
- What an assistant reads from Exograph goes to its model provider, like the rest of your conversation.
- A correction keeps the line it replaces. Exograph has no command that erases a line, and deleting the index does not remove anything from your notes.

## Hosting your own server is a preview

- You provide HTTPS. Every credential can read all the code indexed on that server, so vaults protect notes only.

Start with the [self-hosted quickstart](https://github.com/bigthonk/exograph/blob/v0.2.0/docs/GUIDE.md#self-hosted-quickstart) and invented data.

## Known limits

- Tool calls may be slower than in 0.1.0. In [one replay](https://github.com/bigthonk/exograph/blob/v0.2.0/eval/compare/retirement/README.md) of 423 calls on a busy machine, an earlier build of the rewrite took 24 ms at the median. A build of the original from December 18 took 4 ms.
- The [published benchmark](https://github.com/bigthonk/exograph/blob/v0.2.0/docs/BENCHMARKS.md) measured the original implementation, not this release.
- The two [audits](https://github.com/bigthonk/exograph/blob/v0.2.0/docs/audits/README.md) of December 2026 read the original implementation. Findings are still open in [the first](https://github.com/bigthonk/exograph/blob/v0.2.0/docs/audits/2026-12-p0-fixes.md#still-open) and [the second](https://github.com/bigthonk/exograph/blob/v0.2.0/docs/audits/2026-12-p1-fixes.md#still-open). The rewrite has not had an audit of its own.
- The project proves some properties of a separate native version. [None of those proofs](https://github.com/bigthonk/exograph/blob/v0.2.0/rattle/assurance/README.md) apply to these downloads.

[All changes](https://github.com/bigthonk/exograph/compare/v0.1.0...v0.2.0) · [Guide](https://github.com/bigthonk/exograph/blob/v0.2.0/docs/GUIDE.md) · [Report a security problem](https://github.com/bigthonk/exograph/blob/v0.2.0/SECURITY.md)
