# Building Exograph with Exograph

[index.html](index.html) tells one real story from this repository: an AI agent
misread a review summary, and a draft of the [mission essay](../../docs/WHY.md)
repeated the misreading until it was corrected. The review record shows why it was
a misreading. The page is static and has no script. Serve `site/` and open
`experience/`, or open the file from a copy of the repository, even offline. Its
source links go to GitHub, which shows them without an account. Only the logs of the
CI jobs ask for one.

Each step has its own link: `#claim`, `#question`, `#source`, `#correction`,
`#check`, `#decision` and `#unknown`.

[record.json](record.json) is the page's public fixture: each excerpt it quotes, the
review rounds it lists and the sources of each step.

## Rules for the page

- Public sources only. No private notes, chats or infrastructure details. Anything
  that was private needs the owner's review before it is published here.
- Say who said it, and mark it **on record** or **retold**. Say what isn't known.
- Quote exactly, mark a cut with an ellipsis, and link to a commit where there is one.
  The descriptions of pull requests and issues can change. The excerpts from #497 were
  compared with it by hand on December 24, 2026. Read it again before you change them.

## Check it

With Node 22.12 or later, from the repository root. The browser test also needs the
[Playwright setup](../../ui/e2e/README.md).

```sh
node --test site/experience/record.test.mjs
node --test site/experience/browser.test.mjs
```

The first compares the page with the record, and the record with the commits it names.
It skips the commits in a shallow clone, which is what the web job in CI has, so run it
in a full clone after you change the record. The second follows the page on a phone and
a desktop, with a keyboard, by direct link and without JavaScript. It answers each
GitHub link itself and uses no network.
