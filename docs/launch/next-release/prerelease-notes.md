Exograph gives your AI assistants a shared memory: Markdown notes on your own computer, with who said what and why. It is **pre-alpha**. This release adds a web UI and is the first one built from the [portable Rust rewrite](https://github.com/bigthonk/exograph/tree/v0.2.0-rc.1/rattle/rust).

**This is a prerelease of 0.2.0, to try out.** The usual install command, Homebrew and `cargo install exograph` still give you 0.1.0.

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

## Try this prerelease

For macOS or Linux, on 64-bit Intel, AMD or Arm, with `git`. There is no Windows build. Quit your assistants, then paste these lines as one block. They make a new folder in your home directory and try the prerelease there, on a copy of your memory. Your assistants stay on the version they have.

```sh
(
set -e
trial="$(mktemp -d ~/exograph-rc.XXXXXX)"
echo "Trial folder: $trial"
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
curl -fsSL -o "$trial/install.sh" https://github.com/bigthonk/exograph/releases/download/v0.2.0-rc.1/install.sh
EXOGRAPH_VERSION=v0.2.0-rc.1 EXOGRAPH_INSTALL_DIR="$trial/bin" sh "$trial/install.sh"
cp -RLp "$memory" "$trial/memory"
"$trial/bin/exograph" ui --root "$trial/memory" --open
)
```

- The installer ends by suggesting a change to your `PATH` and `exograph init`. Skip both here.
- If your memory is not in `~/exograph`, use its folder in the `memory=` line.
- If it stops because of links, move those out of your memory and paste the lines again. A copy would take in the files they lead to. Only these may be links: your memory folder itself and, in it, `exograph.toml` to a file, and to a folder `credentials`, `index`, `mirrors`, `vaults`, `vaults/person`, `vaults/team` and `vaults/agent`.
- If you have no memory yet, replace the `cp` line with `"$trial/bin/exograph" init --root "$trial/memory" --no-clients`.
- `SHA256SUMS` below has the checksum of every file. The installer checks the archive it downloads against it.

What you write there is not in your own memory. When you are done, press Ctrl-C and delete the trial folder that the first line of output named.

## Your data

- Your memory is a folder, `~/exograph` unless you chose another. Any program that can read your files can read it, and local access rules don't prevent that.
- What an assistant reads from Exograph goes to its model provider, like the rest of your conversation.
- A correction keeps the line it replaces. Exograph has no command that erases a line, and deleting the index does not remove anything from your notes.

## Hosting your own server is a preview

- You provide HTTPS. Every credential can read all the code indexed on that server, so vaults protect notes only.
- New: with `--ui`, `exograph serve --http` also serves the web UI. Each person signs in with a credential of their own.

Start with the [self-hosted quickstart](https://github.com/bigthonk/exograph/blob/v0.2.0-rc.1/docs/GUIDE.md#self-hosted-quickstart) and invented data.

## Known limits

- The web UI is tested in Chromium. It has not been tested as a whole in Firefox or Safari.
- The browser keeps what you marked as seen, pinned or left out in the Briefing. Another browser starts over. The first recap covers 24 hours, and can't tell which notes are new until you have marked one as seen.
- The timelapse shows your notes as they read today on earlier days, not as they stood then. It shows at most 24 days at a time.
- The display hides your graph as soon as you work in another window, and shows the illustration instead.
- Tool calls may be slower than in 0.1.0. In [one replay](https://github.com/bigthonk/exograph/blob/v0.2.0-rc.1/eval/compare/retirement/README.md) of 423 calls on a busy machine, an earlier build of the rewrite took 24 ms at the median. A build of the original from December 18 took 4 ms.
- The [published benchmark](https://github.com/bigthonk/exograph/blob/v0.2.0-rc.1/docs/BENCHMARKS.md) measured the original implementation, not this release.
- The two [audits](https://github.com/bigthonk/exograph/blob/v0.2.0-rc.1/docs/audits/README.md) of December 2026 read the original implementation. Findings are still open in [the first](https://github.com/bigthonk/exograph/blob/v0.2.0-rc.1/docs/audits/2026-12-p0-fixes.md#still-open) and [the second](https://github.com/bigthonk/exograph/blob/v0.2.0-rc.1/docs/audits/2026-12-p1-fixes.md#still-open). The rewrite has not had an audit of its own.
- The project proves some properties of a separate native version. [None of those proofs](https://github.com/bigthonk/exograph/blob/v0.2.0-rc.1/rattle/assurance/README.md) apply to these downloads.

[All changes](https://github.com/bigthonk/exograph/compare/v0.1.0...v0.2.0-rc.1) · [Guide](https://github.com/bigthonk/exograph/blob/v0.2.0-rc.1/docs/GUIDE.md) · [Report a security problem](https://github.com/bigthonk/exograph/blob/v0.2.0-rc.1/SECURITY.md)
