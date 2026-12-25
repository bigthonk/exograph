Exograph gives your AI assistants a shared memory: Markdown notes on your own computer, with who said what and why. It is **pre-alpha**. This release adds a web UI and is the first full release built from the [portable Rust rewrite](https://github.com/bigthonk/exograph/tree/v0.2.0/rattle/rust).

## New since 0.1.0

`exograph ui --open` opens a web UI for your memory in the browser. It listens on your own machine only and is a preview. In it:

- **See your notes as a map.** The Atlas has search, and shows your assistants' calls as they happen while **Live firing** is on. Other pages hold recent activity, a review queue and each line with its source.
- **Start from an empty memory.** The Atlas gives you a prompt to copy for your assistant, says where the first note will show and how to ask for it again.
- **Catch up in the Briefing.** "While you were away" lists what your assistants wrote, and the notes and links that are new, since you last marked it as seen. It can replay them on a map. Under it, for one project: what changed, open questions, inferences nobody reviewed and evidence that went stale.
- **Look further back.** The Briefing can also offer an older line worth another look, at most one a day, or a private recap of a week or a year. From a recap you can save a picture to share. It shows only the rough size of your memory, drawn with made-up dots, and you see it before you save it.
- **Play back the past.** **Timelapse**, under the map, steps through the days on which your notes changed.
- **Leave it on a second screen.** **Display and sound** opens a full-window display. It starts with an illustration and shows your own graph only when you ask. Sounds for your assistants' calls are off until you turn them on.

On the command line and for your assistants:

- **Try it with nothing set up.** `exograph demo` replays a handoff between two simulated assistants, offline, in a temporary folder.
- **Add a repository without a restart.** Run `exograph repo add .` in a full clone. Running servers pick it up.
- **Ask in your own words.** Searching notes for "When does Kestrel launch?" now finds the line. In 0.1.0 the question mark hid it.
- **Fewer silent failures.** An assistant is told when its correction points at no existing line, and `status` says why a repository could not be fetched.
- **Your Codex settings stay yours.** `exograph init` leaves a server named `exograph` that Codex already has, and says how to replace it. 0.1.0 replaced it without asking.

## Install

macOS or Linux, on 64-bit Intel, AMD or Arm. You also need `git`. There is no Windows build.

```sh
curl -fsSL https://github.com/bigthonk/exograph/releases/download/v0.2.0/install.sh | sh
```

Once it says `Installed exograph 0.2.0`, run `~/.local/bin/exograph init`. It makes your memory and connects your assistants.

Or `brew install bigthonk/tap/exograph`, then `exograph init`. `cargo install exograph` still builds 0.1.0.

The installer checks the archive it downloads. To check and read the installer first, run this in an empty folder. On macOS, write `shasum -a 256` in place of `sha256sum`. If it says `install.sh: OK` and you agree with what you read, run `sh install.sh`.

```sh
curl -fsSL -O https://github.com/bigthonk/exograph/releases/download/v0.2.0/install.sh -O https://github.com/bigthonk/exograph/releases/download/v0.2.0/SHA256SUMS
grep ' install.sh$' SHA256SUMS | sha256sum -c - && less install.sh
```

## Upgrade from 0.1.0

1. Quit every assistant that uses Exograph, and any server you started yourself.
2. Copy your memory to a new folder that only you can open. If your memory is not in `~/exograph`, use its folder in the `memory=` line. A Git remote is no substitute, because Exograph does not commit local notes.

   ```sh
   (
   set -e
   memory=~/exograph
   [ ! -e "$memory" ] || memory="$(cd -P "$memory" && pwd -P)"
   links="$(
     [ -e "$memory" ] || exit 0
     cd "$memory" || exit 1
     [ ! -L exograph.toml ] || [ -f exograph.toml ] || echo ./exograph.toml
     for d in . ./credentials ./index ./mirrors ./vaults ./vaults/person ./vaults/team ./vaults/agent; do
       if [ "$d" = . ] || [ -L "$d" ]; then
         [ -d "$d" ] || echo "$d"
         find -H "$d" -type l ! -path ./exograph.toml ! -path ./credentials ! -path ./index ! -path ./mirrors \
           ! -path ./vaults ! -path ./vaults/person ! -path ./vaults/team ! -path ./vaults/agent || exit 1
       fi
     done
   )"
   if [ -n "$links" ]; then
     printf '%s\n' "Nothing was copied. There are links in $memory:" "$links"
     exit 1
   fi
   backup="$(mktemp -d ~/exograph-before-0.2.0.XXXXXX)"
   cp -RLp "$memory" "$backup/memory"
   echo "Copied to $backup/memory"
   )
   ```

   Go on once it says `Copied to` and a folder. If it stops because of links, move those out of your memory and paste the lines again. A copy would take in the files they lead to. Only these may be links: your memory folder itself and, in it, `exograph.toml` to a file, and to a folder `credentials`, `index`, `mirrors`, `vaults`, `vaults/person`, `vaults/team` and `vaults/agent`.
3. Run the `curl … | sh` line above. If you used Homebrew, run `brew update && brew upgrade bigthonk/tap/exograph` instead.
4. Check that `exograph --version` says 0.2.0 (`~/.local/bin/exograph --version` if the command is not found), then start your assistants again. You don't need to run `init` again.

Your notes and settings are used as they are. Notes can be searched at once, and code once a server has indexed it again.

**To go back,** quit your assistants and run the installer of 0.1.0:

```sh
curl -fsSL https://github.com/bigthonk/exograph/releases/download/v0.1.0/install.sh | sh
```

It says `Installed exograph 0.1.0` when it worked. 0.1.0 reads the notes that 0.2.0 wrote, so you can leave your memory where it is. Putting the copy back also takes away everything written since. The Homebrew tap only has the newest version: run `brew uninstall exograph` first. The installer puts the program in `~/.local/bin`, so change the path in each assistant's settings.

## Your data

- Your memory is a folder, `~/exograph` unless you chose another. Any program that can read your files can read it, and local access rules don't prevent that.
- What an assistant reads from Exograph goes to its model provider, like the rest of your conversation.
- A correction keeps the line it replaces. Exograph has no command that erases a line, and deleting the index does not remove anything from your notes.

## Hosting your own server is a preview

- You provide HTTPS. Every credential can read all the code indexed on that server, so vaults protect notes only.
- New: with `--ui`, `exograph serve --http` also serves the web UI. Each person signs in with a credential of their own.

Start with the [self-hosted quickstart](https://github.com/bigthonk/exograph/blob/v0.2.0/docs/GUIDE.md#self-hosted-quickstart) and invented data.

## Known limits

- The web UI is tested in Chromium. It has not been tested as a whole in Firefox or Safari.
- The browser keeps what you marked as seen, pinned or left out in the Briefing. Another browser starts over. The first recap covers 24 hours, and can't tell which notes are new until you have marked one as seen.
- The timelapse shows your notes as they read today on earlier days, not as they stood then. It shows at most 24 days at a time.
- The display hides your graph as soon as you work in another window, and shows the illustration instead.
- Tool calls may be slower than in 0.1.0. In [one replay](https://github.com/bigthonk/exograph/blob/v0.2.0/eval/compare/retirement/README.md) of 423 calls on a busy machine, an earlier build of the rewrite took 24 ms at the median. A build of the original from December 18 took 4 ms.
- The [published benchmark](https://github.com/bigthonk/exograph/blob/v0.2.0/docs/BENCHMARKS.md) measured the original implementation, not this release.
- The two [audits](https://github.com/bigthonk/exograph/blob/v0.2.0/docs/audits/README.md) of December 2026 read the original implementation. Findings are still open in [the first](https://github.com/bigthonk/exograph/blob/v0.2.0/docs/audits/2026-12-p0-fixes.md#still-open) and [the second](https://github.com/bigthonk/exograph/blob/v0.2.0/docs/audits/2026-12-p1-fixes.md#still-open). The rewrite has not had an audit of its own.
- The project proves some properties of a separate native version. [None of those proofs](https://github.com/bigthonk/exograph/blob/v0.2.0/rattle/assurance/README.md) apply to these downloads.

[All changes](https://github.com/bigthonk/exograph/compare/v0.1.0...v0.2.0) · [Guide](https://github.com/bigthonk/exograph/blob/v0.2.0/docs/GUIDE.md) · [Report a security problem](https://github.com/bigthonk/exograph/blob/v0.2.0/SECURITY.md)
