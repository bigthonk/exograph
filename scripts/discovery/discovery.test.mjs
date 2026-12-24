import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { cpSync, mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { BASE, check, files, hidden, live, metadata, pages, SITE } from "./discovery.mjs";

const HEAD = (path) => `<!doctype html><html><head>
<meta name="description" content="Shared memory -> for people">
<link rel="canonical" href="${BASE}${path}">
<meta property="og:type" content="website">
<meta property="og:title" content="Exograph">
<meta property="og:description" content="Shared memory">
<meta property="og:url" content="${BASE}${path}">
<meta property="og:image" content="${BASE}social/card.png">
<meta name="twitter:card" content="summary_large_image">
</head><body></body></html>`;
const NOINDEX = '<meta content="noindex, follow" name="robots">';

/** A folder with these files, removed when the test ends. */
function folder(t, contents) {
  const dir = mkdtempSync(join(tmpdir(), "discovery-"));
  t.after(() => rmSync(dir, { recursive: true }));
  for (const [name, text] of Object.entries(contents)) {
    mkdirSync(dirname(join(dir, name)), { recursive: true });
    writeFileSync(join(dir, name), text);
  }
  return dir;
}

test("site/robots.txt and site/sitemap.xml match the pages, and each page has its tags", () => {
  assert.deepEqual(
    check(SITE),
    [],
    "`node scripts/discovery/discovery.mjs write` writes the two files; scripts/discovery/README.md lists the tags",
  );
});

test("the sitemap lists each published page once, by its folder", (t) => {
  const dir = folder(t, {
    "index.html": HEAD(""),
    "scenarios/index.html": HEAD("scenarios/"),
    "agents/setup/index.html": HEAD("agents/setup/"),
    "draft/index.html": `${NOINDEX}</head>`,
    "404.html": "",
    "scenarios/stories.js": "",
    "layout-tests/index.html": "",
    "scenarios/fixtures/index.html": "",
  });
  const listed = pages(dir);
  assert.deepEqual(listed, ["", "agents/setup/", "scenarios/"]);
  const { "robots.txt": robots, "sitemap.xml": sitemap } = files(listed);
  assert.deepEqual(
    [...sitemap.matchAll(/<loc>(.*?)<\/loc>/g)].map(([, url]) => url),
    [
      "https://exograph.ai/",
      "https://exograph.ai/agents/setup/",
      "https://exograph.ai/scenarios/",
    ],
  );
  assert.match(robots, /^Sitemap: https:\/\/exograph\.ai\/sitemap\.xml$/m);
  assert.doesNotMatch(robots, /Disallow/i);
});

test("a folder name that would need escaping in an address is refused", (t) => {
  const dir = folder(t, { "Q&A/index.html": "" });
  assert.throws(() => pages(dir), /Q&A\/: name a page's folder/);
});

test("a page whose head has no end is refused", (t) => {
  const body = `<title>Public</title><main><template>${NOINDEX}</template></main>`;
  for (const html of [
    body,
    `<head>${NOINDEX}<!-- </head> --><body>Draft</body>`,
    HEAD("a/").replace("</head>", "<!-- draft\n</head>"),
  ]) {
    assert.throws(() => pages(folder(t, { "a/index.html": html })), /a\/index.html: close the head/);
  }
});

test("the command writes nothing without a homepage and checks an export by itself", (t) => {
  const dir = folder(t, { "site/index.html": HEAD(""), "export/index.html": HEAD("") });
  const script = join(dir, "scripts/discovery/discovery.mjs");
  cpSync(fileURLToPath(new URL("discovery.mjs", import.meta.url)), script, { recursive: true });
  const node = (...args) => {
    const { status, stderr } = spawnSync(process.execPath, args, { encoding: "utf8" });
    return [status, stderr];
  };
  const run = (...args) => node(script, ...args);
  assert.deepEqual(run("write"), [0, ""]);
  const sitemap = readFileSync(join(dir, "site/sitemap.xml"), "utf8");
  assert.equal(sitemap, files([""])["sitemap.xml"]);

  writeFileSync(join(dir, "site/index.html"), HEAD("").replace("<link", `${NOINDEX}<link`));
  assert.deepEqual(run("write"), [1, "WRONG: the site has no homepage to list\n"]);
  assert.equal(readFileSync(join(dir, "site/sitemap.xml"), "utf8"), sitemap);

  // site/ cannot be read at all, and the export is right.
  writeFileSync(join(dir, "site/index.html"), "");
  for (const [name, text] of Object.entries(files([""]))) writeFileSync(join(dir, "export", name), text);
  assert.deepEqual(run("check", join(dir, "export")), [0, ""]);
  assert.equal(run("check")[0], 1);
  // It also runs when a symbolic link leads to it.
  symlinkSync(join(dir, "scripts"), join(dir, "linked"));
  const linked = join(dir, "linked/discovery/discovery.mjs");
  assert.equal(node(linked, "check")[0], 1);
  assert.equal(node("--preserve-symlinks-main", linked, "check")[0], 1);
  assert.equal(run("write", "site")[0], 2);
});

test("a listed page without a tag fails the check, and a hidden one needs none", (t) => {
  const dir = folder(t, {
    "index.html": HEAD(""),
    "demo/index.html": HEAD("demo/"),
    "draft/index.html": `${NOINDEX}</head>`,
    ...files(["", "demo/"]),
  });
  const command = fileURLToPath(new URL("discovery.mjs", import.meta.url));
  const run = () => {
    const { status, stderr } = spawnSync(process.execPath, [command, "check", dir], { encoding: "utf8" });
    return [status, stderr];
  };
  assert.deepEqual(run(), [0, ""]);
  const tags = HEAD("demo/").match(/^<(meta|link) .*\n/gm);
  assert.equal(tags.length, 8);
  for (const tag of tags) {
    writeFileSync(join(dir, "demo/index.html"), HEAD("demo/").replace(tag, ""));
    const name = tag.startsWith("<link") ? "canonical link" : tag.match(/(?:name|property)="([^"]*)"/)[1];
    assert.deepEqual(run(), [1, `WRONG: demo/index.html: ${name} is missing\n`]);
  }
});

test("a missing file, a new page and a page left out of an export are found", (t) => {
  const dir = folder(t, { "index.html": HEAD(""), "demo/index.html": HEAD("demo/") });
  assert.deepEqual(check(dir), ["robots.txt is missing", "sitemap.xml is missing"]);
  for (const [name, text] of Object.entries(files(pages(dir)))) writeFileSync(join(dir, name), text);
  assert.deepEqual(check(dir), []);
  assert.deepEqual(check(folder(t, { "demo/index.html": HEAD("demo/") })), [
    "the site has no homepage to list",
  ]);
  const stale = ["sitemap.xml does not match the pages of the site"];
  const exported = folder(t, {});
  cpSync(dir, exported, { recursive: true });
  rmSync(join(exported, "demo"), { recursive: true });
  assert.deepEqual(check(exported), stale);
  mkdirSync(join(dir, "agents"));
  writeFileSync(join(dir, "agents/index.html"), HEAD("agents/"));
  assert.deepEqual(check(dir), stale);
});

test("a page is hidden only by its own robots tag", () => {
  assert.equal(hidden(`${NOINDEX}</head>`), true);
  assert.equal(hidden("<head><meta name='robots' content='none'></head>"), true);
  assert.equal(hidden(`<!-- ${NOINDEX} --></head>`), false);
  assert.equal(hidden('<meta name="robots" content="index, max-image-preview:none"></head>'), false);
  assert.equal(hidden(`<meta name="robots" content="max-snippet:-1">${NOINDEX}</head>`), true);
  assert.equal(hidden(`<head></head><body><template>${NOINDEX}</template></body>`), false);
  assert.equal(hidden('<meta name="description" content="What noindex means"></head>'), false);
});

test("a head that disagrees with its address is reported", () => {
  assert.deepEqual(metadata(HEAD("demo/"), "demo/"), []);
  const old = HEAD("").replaceAll(BASE, "https://example.com/");
  assert.deepEqual(metadata(old, ""), [
    `canonical link is https://example.com/, not ${BASE}`,
    `og:url is https://example.com/, not ${BASE}`,
    `og:image is https://example.com/social/card.png, not under ${BASE}`,
  ]);
  const twice = HEAD("demo/").replace("<link", `<link rel="canonical" href="${BASE}"><link`);
  assert.deepEqual(metadata(twice, "demo/"), [
    `canonical link is ${BASE} and ${BASE}demo/, not ${BASE}demo/`,
  ]);
  // Nothing in the body counts, so a head moved there is missing whole.
  assert.deepEqual(metadata(HEAD("").replace("<head>", "<head></head><body>"), ""), [
    "canonical link is missing",
    "og:url is missing",
    "description is missing",
    "og:type is missing",
    "og:title is missing",
    "og:description is missing",
    "og:image is missing",
    "twitter:card is missing",
  ]);
});

test("the live check reads both files, every listed page and its card", async (t) => {
  const dir = folder(t, { "index.html": HEAD(""), "demo/index.html": HEAD("demo/") });
  assert.deepEqual(await live(dir, assert.fail), check(dir));
  for (const [name, text] of Object.entries(files(pages(dir)))) writeFileSync(join(dir, name), text);
  const served = (changes = {}) => {
    const replies = {
      "robots.txt": [200, "text/plain; charset=utf-8", files([])["robots.txt"]],
      "sitemap.xml": [200, "application/xml", files(pages(dir))["sitemap.xml"]],
      "": [200, "text/html; charset=utf-8", HEAD("")],
      "demo/": [200, "text/html; charset=utf-8", HEAD("demo/")],
      "social/card.png": [200, "image/png", "PNG"],
      ...changes,
    };
    return async (url) => {
      const reply = replies[url.slice(BASE.length)];
      if (!reply) throw new TypeError("fetch failed", { cause: new Error("no route") });
      const [status, type, body] = reply;
      return new Response(body, { status, headers: { "content-type": type } });
    };
  };
  assert.deepEqual(await live(dir, served()), []);

  const broken = await live(
    dir,
    served({
      "robots.txt": [404, "text/html", ""],
      "sitemap.xml": [200, "application/xml", files([""])["sitemap.xml"]],
      "": [200, "text/html", HEAD("").replace("<link", `${NOINDEX}<link`)],
      "demo/": [301, "text/html", ""],
      "social/card.png": [200, "text/html", ""],
    }),
  );
  assert.deepEqual(broken, [
    `${BASE}robots.txt answers 404, not 200`,
    `${BASE}sitemap.xml is not the one of this copy`,
    `${BASE} asks not to be indexed`,
    `${BASE}demo/ answers 301, not 200`,
    `${BASE}social/card.png is sent as text/html`,
  ]);
  const open = `<head>${NOINDEX}<body>Public</body>`;
  assert.deepEqual(await live(dir, served({ "": [200, "text/html", open] })), [
    `${BASE}: close the head with </head>`,
  ]);

  const old = HEAD("demo/").replace(`href="${BASE}demo/"`, `href="${BASE}demo/index.html"`);
  const wrong = await live(
    dir,
    served({
      "demo/": [200, "text/html", old],
      "": undefined,
      "social/card.png": [200, "image/png", ""],
    }),
  );
  assert.deepEqual(wrong, [
    `${BASE} cannot be read: no route`,
    `${BASE}demo/: canonical link is ${BASE}demo/index.html, not ${BASE}demo/`,
    `${BASE}social/card.png is empty`,
  ]);
});
