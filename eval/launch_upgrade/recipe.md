# Back up, upgrade and recover a local memory

For one person's memory that `exograph init` of release 0.1.0 made, with the program installed
by `install.sh`. Exograph has no migration step: the new version reads the same notes and
makes an index of its own beside the old one. [The upgrade drill](README.md) runs every
command below as it stands, on invented data. Read [the limits](#limits) first.

Start each new terminal with these lines. `ME` is your name under `[people.…]` in
`exograph.toml`.

```sh settings
ME=alice
ROOT="${EXOGRAPH_ROOT:-$HOME/exograph}"
ROOT="${ROOT%/}"
BACKUP="$HOME/exograph-backup"
```

Each step stops at the first command that fails, and says why.

## 1. Back up

Quit every AI client, and any `exograph` that you started yourself: `pgrep -fl exograph`
should show none. A client that stays open can write while you copy.

```sh
(
  set -eu
  counts="$(exograph call --as "person:$ME" status | grep -E '"(notes|lines)":')"
  mkdir -m 700 "$BACKUP"
  mkdir "$BACKUP/root" "$BACKUP/clients"
  printf '%s\n' "$counts" > "$BACKUP/counts"
  cp -a "$ROOT/." "$BACKUP/root/"
  cp -pL "$(command -v exograph)" "$BACKUP/exograph"
  for f in .claude.json .codex/config.toml .cursor/mcp.json \
      .config/Claude/claude_desktop_config.json \
      "Library/Application Support/Claude/claude_desktop_config.json"
  do
    if [ -f "$HOME/$f" ]; then cp -pL "$HOME/$f" "$BACKUP/clients/"; fi
  done
  diff -r "$ROOT/vaults" "$BACKUP/root/vaults"
  echo "Backed up to $BACKUP"
)
```

Keep that folder as private as your notes: the clients' files can hold keys. It also has the
notes that no git commit has yet.

## 2. Upgrade

```sh
(
  set -eu
  installer="$(curl -fsSL https://github.com/bigthonk/exograph/releases/latest/download/install.sh)"
  printf '%s\n' "$installer" | sh
  exograph sync
)
```

`sync` indexes your repositories. Without it, the first client you open does that in the
background: notes answer at once, and code answers `not_indexed` until it is done.

## 3. Check

```sh
(
  set -eu
  if cmp -s "$BACKUP/exograph" "$(command -v exograph)"; then
    echo "This is still the old program" >&2
    exit 1
  fi
  diff -r "$BACKUP/root/vaults" "$ROOT/vaults"
  exograph call --as "person:$ME" status | grep -E '"(notes|lines)":' | diff "$BACKUP/counts" -
  exograph init --name "$ME"
  echo "Every note is there"
)
```

`init` is not needed for the upgrade, as your clients start the program by its path. It leaves
`exograph.toml` and every server named `exograph` as it is, and registers only an installed
client that has none. For each client it says `already registered`, or `left as it is` with
what your own entry runs. Now open your clients. `exograph ui` shows a note and its links in
the browser.

## If it stops half way

- **The installer:** the old program is still there and works. Do step 2 again. It may leave a
  file `.exograph.<number>` beside the program, which you can delete.
- **The first index:** run `exograph sync` again, or open a client. Notes are never part of
  it. If you doubt an index, quit the clients, delete `index/rattle-v1` in your memory's folder
  and run `exograph sync`.
- **Code stays `not_indexed`:** `exograph call --as "person:$ME" status` gives the reason as
  `sync_error`. An open client tries again by itself after 90 seconds (or `poll_seconds` under
  `[fetch]` in `exograph.toml`), and less and less often after that. `exograph sync` in a terminal, with the clients closed, tries at once.
- **`init`:** run it again. It leaves the clients alone that it was done with.
- **A client that was saving something:** have it read the note first. The line is there once,
  or not at all and can be written again.

## 4. Go back to 0.1.0 and keep everything

Quit the clients first. This puts back the program that you kept. It reads the memory as it is
now, with what the new version wrote.

```sh
(
  set -eu
  bin="$(command -v exograph)"
  cp -p "$BACKUP/exograph" "$bin.old"
  mv -f "$bin.old" "$bin"
  exograph sync
)
```

Don't run `exograph init` of 0.1.0 after that: it replaces the entry in Codex without asking,
with whatever you changed there. 0.1.0 has no `exograph ui` and no `exograph repo`.

## 5. Put the backup back

Only for a memory that is damaged. **What was written since the backup is not in it**, so this
sets the present memory aside and deletes nothing. Quit the clients first. For the old program
as well, do step 4 before this one.

```sh
(
  set -eu
  if [ ! -d "$BACKUP/root/vaults" ]; then echo "There is no backup in $BACKUP" >&2; exit 1; fi
  if [ -e "$ROOT.set-aside" ] || [ -L "$ROOT.set-aside" ]; then echo "Move $ROOT.set-aside away first" >&2; exit 1; fi
  mv "$ROOT" "$ROOT.set-aside"
  mkdir "$ROOT"
  cp -a "$BACKUP/root/." "$ROOT/"
  diff -r "$BACKUP/root/vaults" "$ROOT/vaults"
  exograph sync
)
```

`diff -r "$ROOT/vaults" "$ROOT.set-aside/vaults"` shows what was written since. Have a client
write those lines again. The clients' own files are in `$BACKUP/clients`: compare before you
copy one back, since a client keeps other things in it too.

## Limits

Checked on 2026-12-25 on Linux x86-64, from the published 0.1.0 to the packaged candidate
`v0.1.0-dev.57d5d5685eea` and back.

- **Not checked:** macOS, Linux on arm64, and programs from Homebrew or `cargo install`. Upgrade
  those the way you installed them. Step 4 would put a file in place of Homebrew's link.
- **The clients were stand-ins** that keep the same files and answer `mcp` commands as Claude
  Code 2.1.354 and Codex 0.179.0 do. Restart the real ones and look for the tools.
- **A program that is killed is not a power cut.** Files that had not reached the disk were not
  tried. The backup is for that.
- **A settings file that is a link** (to a dotfiles folder, say) becomes a file of its own when
  `init` adds a server to it. The linked file keeps its text. A file with a server named
  `exograph` is not written at all.
- **A settings file with comments** is left alone. `init` says so and ends with an error.
- **`exograph --version` does not tell the two apart:** the candidate says `0.1.0` as well. Step
  3 compares the programs.
- **Hosted memories and repositories behind a login** are not covered. A backup holds the
  folder `credentials/` of a hosted memory, revocations as of that day included.
