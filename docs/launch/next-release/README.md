# The next release on GitHub

Drafts for the first release after 0.1.0, and the evidence for what they say. Nothing here
is published, and only the owner tags, publishes or changes the repository's settings.

| File | For |
| --- | --- |
| [release-notes.md](release-notes.md) | The text of the GitHub release |
| [readme.patch](readme.patch) | The change to the root README, for the release coordinator |
| [social-preview.md](social-preview.md) | What the repository's social image has to be |
| [post_publish.py](post_publish.py) | The checks after publishing |
| [compare.py](compare.py), [evidence.json](evidence.json) | 0.1.0 and the candidate, asked the same questions |
| [reachable.py](reachable.py) | New UI code that no page of the app opens yet |

**The version is a proposal.** The drafts say 0.2.0, because the program behind the command
changes. Both builds below call themselves 0.1.0, so the version has to be raised first.

## What each build has

| | Latest public release | Pinned candidate | `main`, 25 December 2026 |
| --- | --- | --- | --- |
| Build | [v0.1.0](https://github.com/bigthonk/exograph/releases/tag/v0.1.0) | [Run 51730738049](https://github.com/bigthonk/exograph/actions/runs/51730738049) at `57d5d5685` ([ledger](../candidate/README.md)) | `b29f48eb1`, no archives |
| Who can download it | Everyone | People signed in to GitHub, until 25 March 2027 | Source only |
| Program | Original Rust (`src/`) | Portable Rust (`rattle/rust/`) | Portable Rust |
| Web UI, `demo`, `repo` | No | In the archives. The UI is a preview | The same |
| Self-hosting | Preview | Preview, with [#744](https://github.com/bigthonk/exograph/issues/744) | Preview, #744 fixed |
| Recap, briefing, trails and other new Atlas parts | No | No | Code only: no page of the app opens them |
| crates.io | 0.1.0 | No (`publish = false`) | No |

The last row but one is why the notes don't mention those parts. 22 folders of UI code came
to `main` after the candidate, such as `ui/src/recap/player` and `ui/src/atlas/trails`, and
no page opens any of them. `reachable.py 57d5d5685 b29f48eb1` lists them.

### Asked of both builds

On x86-64 Linux, each installed with its own `install.sh`:

<!-- compare.py's table() writes this from evidence.json -->
| Asked of both | 0.1.0 | Candidate |
| --- | --- | --- |
| `exograph --version` | exograph 0.1.0 | exograph 0.1.0 |
| `exograph demo` | unknown command | runs |
| Views that `exograph ui` serves | unknown command | atlas search inspect activity review status setup |
| `exograph repo add` beside a running server | unknown command | found with no restart |
| `init` when Codex already has a server named `exograph` | replaced | kept, and says how to replace it |
| Searching notes for "When does Kestrel launch?" | found only without the question mark | found |
| A correction that names no existing line | written with no warning | reported |
| `status` for a repository that cannot be cloned | no reason given | reason given |
| A note written in local mode | a file, not committed | a file, not committed |
| The replaced line, after a correction and a rebuilt index | still readable | still readable |
| Hosted: an open session after its person leaves the team | not_found | still reads the team's note |
| Hosted: an open session after its credential is revoked | HTTP 401 | HTTP 401 |
<!-- end -->

The Codex row used Codex 0.179.0 in a temporary home. A memory made and indexed by 0.1.0 was
then opened by the candidate, with its notes found at once, its code after a sync, and its
settings and note unchanged. Back on 0.1.0, both old and new notes were found. A copy made
before the upgrade could be restored, without what was written later.

### Platforms

| Archive | Built, installed, upgraded | Handoff check | Questions above |
| --- | --- | --- | --- |
| Linux x86-64 | Ubuntu 24.04 | Passed | Asked |
| Linux arm64 | Ubuntu 24.04 | Not run | Not asked |
| macOS Apple silicon | macOS 15 | Not run | Not asked |
| macOS Intel | macOS 15 | Not run | Not asked |

The second column is the workflow run's. The [handoff check](../../../eval/release_handoff/README.md)
has to pass on all four before a release. No Homebrew upgrade or downgrade was tried: those
steps in the notes follow from the formula. There is no Windows build.

## Before the tag

The candidate can't become the release as it is. The version has to be raised, and the
candidate has four faults that `main` has since fixed. The notes leave them out, so a tag
must hold these commits:

| Fault in the candidate | Fixed by |
| --- | --- |
| Hosted: someone taken out of a team keeps its notes in an open session (#744) | [#773](https://github.com/bigthonk/exograph/pull/773), `0386913a9` |
| Atlas: a repository opens to a blank panel in some windows (#704) | [#739](https://github.com/bigthonk/exograph/pull/739), `4606bada5` |
| Atlas: the key is unreadable in the dark theme (#705) | [#741](https://github.com/bigthonk/exograph/pull/741), `02b9f400b` |
| Atlas: a phone can't scroll to a repository's files (#706) | [#738](https://github.com/bigthonk/exograph/pull/738), `fd55efdb4` |

1. Follow the [ledger](../candidate/README.md#owner-release-and-recovery) to a new candidate.
   Put its name, version, commit and the SHA-256 of its `SHA256SUMS` in `BUILDS` in
   `compare.py`, run it, and compare the answers. "Hosted: an open session after its person
   leaves the team" must now say `not_found`. Run `reachable.py` too: a part that a page now
   opens may belong in the notes. Change the notes wherever an answer changed.
2. Apply the README patch in the pull request that raises the version. The archives carry the
   README of their commit, so it can't wait until after publishing. Merge it shortly before
   the tag: until the release is public, the README describes a version nobody can install.
   If the release is held, revert it.
3. In the same pull request, read the [essays](../../../site/engineering/index.html) against
   the new "Limits" section and change its digest in `site/engineering/essays.test.mjs` to
   `c3480e404d018c4d204a38bf14a7452b6c8ffaf9d29b9bb34f66d81877f0daab`. That test fails until you do.
4. These also name 0.1.0 as the current release, and need their own edits: `docs/GUIDE.md`
   (opening, Install, Add your code, Check the clients, Self-hosted quickstart, Browse your
   memory), `docs/support/setup.md`, `examples/memory-workflow/clients/codex.md`,
   `site/index.html` (Limits, Read more) and `site/engineering/index.html`.

   The patched README links to the guide's "Browse your memory: source build". If that heading
   changes, change the link too.

**For a prerelease** such as `v0.2.0-rc.1`, leave the README alone, because
`releases/latest` and Homebrew stay at 0.1.0. The handoff check does not take such a version
yet ([ledger](../candidate/README.md#owner-release-and-recovery)), and has to first. In the
notes, write `v0.2.0-rc.1` in the links, and put this in place of "Install" and "Upgrade from
0.1.0". Give the edited notes to `post_publish.py` with `--notes`.

````markdown
## Try this prerelease

For macOS or Linux, on 64-bit Intel, AMD or Arm, with `git`. The usual install command and
Homebrew still give you 0.1.0. Quit your assistants, then run these lines. They try the
prerelease on a copy of your memory, in a folder of its own, and your assistants stay on
0.1.0. Skip the `exograph init` that the installer suggests.

```sh
mkdir ~/exograph-rc
curl -fsSL https://github.com/bigthonk/exograph/releases/download/v0.2.0-rc.1/install.sh | EXOGRAPH_INSTALL_DIR="$HOME/exograph-rc/bin" sh
cp -Rp ~/exograph ~/exograph-rc/memory
~/exograph-rc/bin/exograph ui --root ~/exograph-rc/memory --open
```

If you have no memory yet, run
`~/exograph-rc/bin/exograph init --root ~/exograph-rc/memory --no-clients` in place of the
`cp` line. `SHA256SUMS` below has the checksum of every file.

Delete `~/exograph-rc` when you are done. What you write there is not in your own memory.
````

## After publishing

`publish.yml` updates the Homebrew tap a few minutes after the release is public. Then:

```sh
python3 docs/launch/next-release/post_publish.py v0.2.0 \
    --revision "$(git rev-parse 'v0.2.0^{commit}')" --sums reviewed/SHA256SUMS
```

`reviewed/SHA256SUMS` is the one from the tag's own workflow run, saved before publishing. The
script reads the release, its six files, the tag's README, the tap and crates.io. It needs
no account and changes nothing.

As a control, against v0.1.0 it passes 11 checks and fails the three that 0.1.0 cannot pass:
it has no commit stamp, these notes or this README patch.

By hand, afterwards:

- On a machine or account without Exograph, run the README's install command, then
  `~/.local/bin/exograph --version`, `demo` and `ui --open`.
- Signed out, open the release page and follow each link in the notes.
- Upload the social image and check it as [its page](social-preview.md#after-uploading) says.

If a check fails, don't replace files under the same tag. Mark v0.1.0 as the latest release
again, revert the tap's last commit, and fix it in a new version.

## What the drafts don't claim

| Not said | Because |
| --- | --- |
| That a note can be deleted, forgotten or erased | [No such command exists](../../proposals/forgetting-a-memory.md), and a corrected line stays readable |
| That notes are private or stay on the machine | What an assistant reads goes to its model provider, and local files are open to local programs |
| That the release is proved or verified | [The proofs](../../../rattle/assurance/README.md) are about a separate native build |
| 199/199, or any speed or token figure as this release's | The benchmark ran the original implementation |
| That the release was audited | Both [audits](../../audits/README.md) read the original implementation |

## Run it again

You need Git, Python 3.11 or later, GitHub CLI signed in (for the candidate's files) and, for
one question, Codex. `compare.py` takes about 20 seconds.

```sh
gh release download v0.1.0 -R bigthonk/exograph -D target/next/pub
gh run download 51730738049 -R bigthonk/exograph -n exograph-release -D target/next/cand
python3 docs/launch/next-release/compare.py --public target/next/pub --candidate target/next/cand
python3 docs/launch/next-release/reachable.py 57d5d5685 origin/main
python3 docs/launch/next-release/next_release_test.py
```

The tests need no network. They hold the table above to `evidence.json`, the patch to the
current README, and every link in the drafts to a file in the checkout. They also damage a
made-up release in each way that `post_publish.py` should notice. CI does not run them.
