# A place for early testers

How can someone who tries Exograph for five minutes tell us where they got stuck, without
posting anything private? These pages use what the repository already has, which is GitHub
Issues and private security reports. **Nothing here is posted yet.** Posting and pinning
are for the owner to do.

| Page | For |
| --- | --- |
| [welcome.md](welcome.md) | The text of the pinned issue |
| [feedback.md](feedback.md) | Testers. Five questions, and a link that fills them into a new issue |
| [before-you-post.md](before-you-post.md) | Testers. What is public, what is private, and how to take private things out |
| [first-contribution.md](first-contribution.md) | A first report, docs fix or starter task |
| [triage.md](triage.md) | Maintainers. The routine, reply times, follow-up questions and reply texts |

## Before posting

The owner decides whether these fit:

- **Seven days** to a first reply and to a first review. The security policy already aims
  for seven days to acknowledge a private report. The first two are new.
- **Twice a week** for triage, and **14 days** before an unanswered question closes an issue.

Then, with these pages on `main`:

1. Run the check with `--live`. It must print `OK`.
2. Sign in to GitHub as someone other than the maintainer. Open the link in
   [feedback.md](feedback.md) and see that the questions are filled in. Open the private
   report link and see that a form appears. Submit neither. The script only sees GitHub's
   sign-in page, so it can't check this.
3. Post the welcome and pin it. A repository can have up to three pinned issues.

```sh
sed 1,2d docs/launch/community/welcome.md | gh issue create -R bigthonk/exograph \
  --title 'Welcome, early testers: start here' --body-file -
gh issue pin <number> -R bigthonk/exograph
```

Lock or unpin it to stop. Later edits here don't change the posted text.

**If Discussions is switched on**, `--live` says so. Change the sentence about it in the
welcome, and decide where questions go. Issues can stay the place for feedback. **If the
[issue forms](../github/README.md#drafts-that-need-the-owners-approval) are switched on**,
repeat step 2, because GitHub may then show the forms first.

## Check the pages

From the repository root, with Python 3.9 or later:

```sh
python3 docs/launch/community/check.py
python3 docs/launch/community/check_test.py
```

These are offline. They check links, headings and the filled-in questions, and that each
page for testers names the private route. No workflow runs them. `check.py --live` also
opens each public address while signed out, and compares the pages with the repository's
settings and labels. Before a new page is on `main`, it reports a 404 for it.

To check the table and the example in [before-you-post.md](before-you-post.md) against the
program, on invented notes in temporary folders:

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph --bin exograph
EXOGRAPH_BIN=rattle/rust/target/debug/exograph python3 docs/launch/community/check_test.py
```

On 25 December 2026 this passed on Linux x86_64 with the source build at `872f65d3b` and
with the released 0.1.0 binary, which has no `exograph repo list` or `exograph ui`.
