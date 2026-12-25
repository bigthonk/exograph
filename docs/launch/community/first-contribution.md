# Your first contribution

Start small. A clear report helps as much as code, and you don't need to know Rust, run a
model or pay for anything. Issues and pull requests are public, so read
[Before you post](before-you-post.md) first. Take a security problem
[to the maintainers privately](https://github.com/bigthonk/exograph/security/advisories/new),
and don't open a pull request for it.

| You have | A good first step |
| --- | --- |
| Five minutes | [Tell us where you got stuck](feedback.md) |
| Half an hour | Follow the [quickstart](../../contributing/README.md#try-a-client-with-just-python). It needs Python and works offline. Report the first step that didn't match |
| An evening | Fix a sentence, a broken link or a missing step you ran into yourself |
| A few evenings | Take one of the [starter drafts](../../contributing/starters.md). Each names its files and how to check the result |

## Send a small fix

1. **Say what you're doing.** Search the
   [issue list](https://github.com/bigthonk/exograph/issues) first. For a typo or a broken
   link, go straight to the pull request. For anything else, open an issue and wait for a
   reply, so that two people don't build the same thing.
2. **Fork the repository and make a branch** from `main`. Change one thing.
3. **Check it.** Follow the instructions you changed from the top, as a new reader would.
   The [contributor guide](../../contributing/README.md#choose-checks-for-your-change)
   lists the checks for code.
4. **Sign off your commit** with `git commit -s`. We
   [can't merge without it](../../../CONTRIBUTING.md#sign-off-every-commit-dco). It puts the
   name and email address from your Git settings into the public history, so check them
   first with `git config user.name` and `git config user.email`.
5. **Open the pull request.** Say what was wrong, what you changed, what you ran and what
   you couldn't check.

**Not a first change:** the original program in `src/` and `tests/` is
[frozen](../../decisions/2026-12-23-freeze-the-original.md), and new behaviour needs
[a failing evaluation question](../../../CONTRIBUTING.md#the-evaluation-rule) first.

## What happens next

We aim to give a first review within seven days. The reviewer says what has to change
before it can merge and what is only a suggestion. If you run out of time, say so, and
someone else can finish it. If you hear nothing for seven days, leave a comment. That is
not rude.
