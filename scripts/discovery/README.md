# Search engines and the project website

Crawlers read two files at <https://exograph.ai/>. [`robots.txt`](../../site/robots.txt)
lets them read every page and points to [`sitemap.xml`](../../site/sitemap.xml), which
lists the pages. `discovery.mjs` writes both. Run it from the repository root with Node 22
or later. It has no dependencies.

## Add a page

A page is a folder in `site/` with an `index.html` that closes its head with `</head>`.
After adding, moving or removing one, run this and commit the two files with the page.

```sh
node scripts/discovery/discovery.mjs write
```

CI fails while the files don't match the pages. If two branches each add a page and
`sitemap.xml` conflicts, run the command again after the merge.

The sitemap lists a page once, by its folder (`https://exograph.ai/scenarios/`), without
`index.html` or a fragment. It leaves out

- a page with `<meta name="robots" content="noindex">` in its head;
- HTML files with another name, such as `404.html`;
- folders named `test`, `tests` or `fixtures`, or ending in `-test`, `-tests` or
  `-fixtures`. Leaving them out of the sitemap doesn't keep them off the website. That is up
  to whatever publishes `site/`.

The same page also answers at `…/index.html`. Its canonical link tells search engines which
address to keep, so give each page one with the address in the sitemap. `robots.txt` doesn't
block the other address, because a crawler has to read the page to see that link.

A shared link shows the page's title, a sentence and an image. For that, and for search
results, each listed page has in its head

- `<meta name="description">` and the canonical link;
- `og:type`, `og:title`, `og:description`, `og:url` with the address in the sitemap, and
  `og:image` with a full `https://exograph.ai/` address;
- `twitter:card`.

[The mission page](../../site/mission/index.html) has them all. Say only what the page shows.

## Check it

```sh
node scripts/discovery/discovery.mjs check
node scripts/discovery/discovery.mjs check path/to/export
node scripts/discovery/discovery.mjs live
node --test scripts/discovery/discovery.test.mjs
```

`check` compares the two files with the pages beside them, so a page that didn't make it
into an export is found there. It also fails when a listed page lacks one of the tags above,
when its canonical link or `og:url` names another address, or when its `og:image` is not
under `https://exograph.ai/`. `write` runs the same check after writing the two files.

`live` only reads. It runs `check` on your copy, compares the deployed files with it, looks
for the same tags on the deployed pages, and expects each listed page and its social card to
answer without a redirect. GitHub Pages can serve an old copy for up to ten minutes after a
deployment.
