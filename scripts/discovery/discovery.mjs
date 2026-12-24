// robots.txt and sitemap.xml of the project website. README.md, beside this file, says how
// to use it and which pages the sitemap lists. Node's standard library only.
import { readdirSync, readFileSync, realpathSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

export const BASE = "https://exograph.ai/";
export const SITE = fileURLToPath(new URL("../../site/", import.meta.url));

/** A page up to the end of its head, comments left out. A comment that is never closed runs to
 *  the end of the page, as it does in a browser. HTML lets a page leave `</head>` out,
 *  but then tags in its body could not be told from those in its head. */
function head(html) {
  const found = html.replace(/<!--[^]*?(-->|$)/g, "").match(/^[^]*?(?=<\/head\s*>)/i);
  if (!found) throw new Error("close the head with </head>");
  return found[0];
}

/** The attributes of every `<name ...>` in the head of a page. */
function elements(html, name) {
  const tag = new RegExp(`<${name}\\s((?:"[^"]*"|'[^']*'|[^>"'])*)>`, "gi");
  return [...head(html).matchAll(tag)].map(([, text]) =>
    Object.fromEntries(
      [...text.matchAll(/([\w:-]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))/g)].map(
        ([, key, double, single, bare]) => [key.toLowerCase(), double ?? single ?? bare],
      ),
    ),
  );
}

const meta = (html, key, value) =>
  elements(html, "meta").find((tag) => tag[key]?.toLowerCase() === value)?.content;

/** Whether a robots tag of the page asks search engines to leave it out. */
export const hidden = (html) =>
  elements(html, "meta")
    .filter((tag) => tag.name?.toLowerCase() === "robots")
    .flatMap((tag) => (tag.content ?? "").toLowerCase().split(","))
    .some((directive) => ["noindex", "none"].includes(directive.trim()));

/** The folders of `dir` that hold a page to list, as paths of the site: "", "demo/". */
export function pages(dir, path = "") {
  const found = [];
  for (const entry of readdirSync(join(dir, path), { withFileTypes: true })) {
    if (entry.isDirectory()) {
      // Test folders are not pages for readers.
      if (/^\.|^node_modules$|^(.*-)?(tests?|fixtures)$/.test(entry.name)) continue;
      found.push(...pages(dir, `${path}${entry.name}/`));
    } else if (entry.name === "index.html") {
      if (!/^([a-z0-9_-]+\/)*$/.test(path)) {
        throw new Error(`${path}: name a page's folder with a-z, 0-9, "-" and "_" only`);
      }
      const html = readFileSync(join(dir, path, entry.name), "utf8");
      try {
        if (!hidden(html)) found.push(path);
      } catch (error) {
        throw new Error(`${path}${entry.name}: ${error.message}`);
      }
    }
  }
  return found.sort();
}

/** Both files for these pages, by name. */
export const files = (paths) => ({
  // Nothing is disallowed: a crawler has to read a page to see its canonical link or a
  // request not to index it.
  "robots.txt": `User-agent: *\nAllow: /\n\nSitemap: ${BASE}sitemap.xml\n`,
  "sitemap.xml": [
    '<?xml version="1.0" encoding="UTF-8"?>',
    '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ...paths.map((path) => `  <url><loc>${BASE}${path}</loc></url>`),
    "</urlset>",
    "",
  ].join("\n"),
});

const NO_HOMEPAGE = "the site has no homepage to list";

/** What is wrong with the two files of a copy of the site. */
export function check(dir) {
  const paths = pages(dir);
  if (!paths.includes("")) return [NO_HOMEPAGE];
  return Object.entries(files(paths)).flatMap(([name, want]) => {
    let have;
    try {
      have = readFileSync(join(dir, name), "utf8");
    } catch {
      return [`${name} is missing`];
    }
    return have === want ? [] : [`${name} does not match the pages of the site`];
  });
}

/** Where a page's head disagrees with its address. These belong to the page's owner. */
export function metadata(html, path) {
  const url = BASE + path;
  const canonical = elements(html, "link").filter((tag) => tag.rel?.toLowerCase() === "canonical");
  const said = {
    "canonical link": canonical.map((tag) => tag.href).join(" and "),
    "og:url": meta(html, "property", "og:url"),
  };
  const wrong = Object.entries(said)
    .filter(([, value]) => value !== url)
    .map(([what, value]) => (value ? `${what} is ${value}, not ${url}` : `${what} is missing`));
  for (const [key, name] of [
    ["name", "description"],
    ["property", "og:type"],
    ["property", "og:title"],
    ["property", "og:description"],
    ["property", "og:image"],
  ]) {
    if (!meta(html, key, name)) wrong.push(`${name} is missing`);
  }
  const image = meta(html, "property", "og:image");
  if (image && !image.startsWith(BASE)) wrong.push(`og:image is ${image}, not under ${BASE}`);
  return wrong;
}

/** Reads the deployed site and compares it with this copy, whose own two files have to be
 *  right first. Returns what is wrong with the files and the listed addresses, and what is
 *  wrong with the heads of the pages. */
export async function live(dir, get = fetch) {
  const wrong = check(dir);
  if (wrong.length) return { wrong, heads: [] };
  const heads = [];
  const read = async (url, type) => {
    let reply;
    try {
      reply = await get(url, { redirect: "manual", signal: AbortSignal.timeout(20_000) });
      const body = await reply.text();
      const sent = reply.headers.get("content-type") ?? "no content type";
      if (reply.status !== 200) wrong.push(`${url} answers ${reply.status}, not 200`);
      else if (!type.test(sent)) wrong.push(`${url} is sent as ${sent}`);
      else if (!body) wrong.push(`${url} is empty`);
      else return body;
    } catch (error) {
      wrong.push(`${url} cannot be read: ${error.cause?.message ?? error.message}`);
    }
  };
  const paths = pages(dir);
  const types = { "robots.txt": /^text\/plain\b/, "sitemap.xml": /^(application|text)\/xml\b/ };
  for (const [name, want] of Object.entries(files(paths))) {
    const have = await read(BASE + name, types[name]);
    if (have !== undefined && have !== want) wrong.push(`${BASE}${name} is not the one of this copy`);
  }
  const images = new Set();
  for (const path of paths) {
    const html = await read(BASE + path, /^text\/html\b/);
    if (html === undefined) continue;
    try {
      if (hidden(html)) wrong.push(`${BASE}${path} asks not to be indexed`);
      heads.push(...metadata(html, path).map((what) => `${BASE}${path}: ${what}`));
      const image = meta(html, "property", "og:image");
      if (image?.startsWith(BASE)) images.add(image);
    } catch (error) {
      wrong.push(`${BASE}${path}: ${error.message}`);
    }
  }
  for (const image of images) await read(image, /^image\//);
  return { wrong, heads };
}

const USAGE = `usage: node scripts/discovery/discovery.mjs write         writes site/robots.txt and site/sitemap.xml
       node scripts/discovery/discovery.mjs check [DIR]   checks them in site/ or in an export of it
       node scripts/discovery/discovery.mjs live          checks ${BASE} against site/`;

async function main([mode, dir, ...rest]) {
  if (rest.length || !["write", "check", "live"].includes(mode) || (dir && mode !== "check")) {
    console.error(USAGE);
    return 2;
  }
  const from = dir ?? SITE;
  const paths = pages(from);
  if (mode === "write") {
    if (!paths.includes("")) throw new Error(NO_HOMEPAGE);
    for (const [name, text] of Object.entries(files(paths))) writeFileSync(join(SITE, name), text);
  }
  const { wrong, heads } =
    mode === "live"
      ? await live(from)
      : {
          wrong: check(from),
          heads: paths.flatMap((path) =>
            metadata(readFileSync(join(from, path, "index.html"), "utf8"), path).map(
              (what) => `${path}index.html: ${what}`,
            ),
          ),
        };
  for (const path of paths) console.log(`listed: ${BASE}${path}`);
  for (const what of heads) console.log(`for the page's owner: ${what}`);
  for (const what of wrong) console.error(`WRONG: ${what}`);
  if (!dir && check(SITE).length) {
    console.error("Run `node scripts/discovery/discovery.mjs write` and commit site/.");
  }
  return wrong.length ? 1 : 0;
}

/** Whether this file is the command that runs, and not a module that another one imports. */
function isCommand() {
  try {
    const [run, self] = [process.argv[1], fileURLToPath(import.meta.url)].map((f) => realpathSync(f));
    return run === self;
  } catch {
    return false;
  }
}

if (isCommand()) {
  try {
    process.exitCode = await main(process.argv.slice(2));
  } catch (error) {
    console.error(`WRONG: ${error.message}`);
    process.exitCode = 1;
  }
}
