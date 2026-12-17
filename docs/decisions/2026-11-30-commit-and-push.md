# Claude may add, commit and push; commits carry the owner's name

- Date: 2026-11-30
- Decided by: the owner, at the Session 1 gate
- Status: in effect, narrowed on 2026-12-05 for going public (see the last section)

## Decision

The owner's words: "You can actually commit, add, and push, that's fine. The repository is
private, so that's okay. Anything that's being pushed from this computer can come from my
name."

For `git add`, `git commit` and `git push`, this replaces the "do not push without being
asked" part of KICKOFF rule 6.

## How it is applied

- `.claude/settings.json` allows `git add`, `git commit` and `git push` without a prompt.
  Since 2026-12-05 only pushes of other branches than `main` (see below).
- Commits are authored under the owner's git identity, as before.
- Interpretation, not the owner's words: "can come from my name" is taken to cover the
  DCO line, so commits are made with `git commit -s` from this decision on. The eight
  earlier commits have no `Signed-off-by` line and are left as they are.
- Interpretation, not the owner's words: the decision names add, commit and push only.
  Force-pushing, rewriting history and creating remotes still need asking, as KICKOFF
  rule 6 says.
- The reason given is that the repository is private. Revisit this when it becomes public.

## Revised for going public (2026-12-05)

The reason given, a private repository, no longer holds once the repository is public:
anything pushed to `main` is then published under the owner's name at once. The owner
accepted, on 2026-12-05, a hygiene batch for going public (decision D5 of a planning table kept outside
this repository), which includes narrowing this permission. From this date:

- **Committing stays allowed without asking**, with `git commit -s` (the DCO sign-off that
  `CONTRIBUTING.md` asks of every contributor).
- **Pushing a branch other than `main` stays allowed without asking**
  (`git push origin <branch>`, `git push -u origin <branch>`). Work reaches `main` only
  through a pull request, which runs CI (tests, clippy, fmt, `cargo deny`).
- **Asking is needed for** any push that names `main` (as a branch or as a refspec
  destination), a bare `git push` or `git push origin` (which push the current branch,
  possibly `main`), `HEAD` as a refspec, `--all`, `--mirror`, `--tags`, deleting a remote
  branch, and every force push (including a `+` refspec such as `+main`, since
  2026-12-06), as before.
- **Merging a pull request into `main` is the owner's**, or needs asking.

How it is applied: `.claude/settings.json` allows `git push origin *` and
`git push -u origin *`, and lists the cases above under `ask`. Claude Code's patterns are
globs over the command text, so this is a guard against mistakes, not a security
boundary: a push that names `main` in an unusual way could still match the allow rule.
The real boundary is branch protection on `main` in the GitHub repository settings, which
the owner should turn on before the repository is made public (require a pull request
and passing CI; no direct pushes). That setting is not in this repository and was not
changed by this revision.

## Moved out of the committed settings (2026-12-06)

A security review (finding SC-1) found that the committed `.claude/settings.json` applies to
everyone who opens the public repository in Claude Code, and that its wildcard rules ran
code without a prompt (`rg --pre <script>`, `cargo build --config build.rustc-wrapper=...`,
and `cargo build/test/run` of whatever branch is checked out, such as a pull request).
From this date:

- The committed `.claude/settings.json` holds only exact, read-only commands, the `ask`
  list above, and `deny` rules for `rg --pre`, `cargo ... --config` and `git ... --output`.
- The owner's rules (add, commit, push of other branches, cargo build and test) live in
  `.claude/settings.local.json`, which is gitignored. The decision itself is unchanged.
