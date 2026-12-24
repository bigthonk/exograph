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

## Check it

```sh
node scripts/discovery/discovery.mjs check
node scripts/discovery/discovery.mjs check path/to/export
node scripts/discovery/discovery.mjs live
node --test scripts/discovery/discovery.test.mjs
```

`check` compares the two files with the pages beside them, so a page that didn't make it into
an export is found there. `live` only reads. It runs `check` on your copy, compares the
deployed files with it, and expects each listed page and its social card to answer without
a redirect. GitHub Pages can serve an old copy for up to ten minutes after a deployment.

Lines that start with `for the page's owner:` report a canonical link, description or Open
Graph tag that is missing or names another address. They don't fail the check.
