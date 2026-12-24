# Building Exograph with Exograph

[index.html](index.html) tells one real story from this repository: an AI agent
misread a review summary, and a draft of the [mission essay](../../docs/WHY.md)
repeated the misreading until it was corrected. The review record shows
why it was a misreading. It is a
static page without a script. Open it from a copy of the repository, even offline,
or serve `site/` and link to `building/`. Its source links go to GitHub, which shows all
of them without an account except the logs of the CI jobs.

Each step has its own link: `#claim`, `#question`, `#source`, `#correction`,
`#check`, `#decision` and `#unknown`.

## Rules for the page

- Public sources only. No private notes, chats or infrastructure details. Anything
  that was private needs the owner's review before it is published here.
- Say who said it, and mark it **on record** or **retold**. Say what isn't known.
- Quote exactly and link to a commit where there is one. A pull request's
  description can change, so read #497 again before you change a quotation from it.
  Its two quotations were compared with it on December 24, 2026.

## Check it

With Node 22.12 or later and the [Playwright setup](../../ui/e2e/README.md), from the
repository root:

```sh
node --test site/building/browser.test.mjs
```

It follows the story from the homepage on a phone and a desktop, with a keyboard, by
direct link and without JavaScript. It answers each GitHub link itself and uses no
network. `cargo test --locked -p exograph --test site` in `rattle/rust` compares the
quotations from commits with this repository's history, so it needs a full clone.
