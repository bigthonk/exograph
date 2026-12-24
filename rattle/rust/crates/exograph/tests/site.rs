//! The project website in `site/`, checked as files: what it shows is what the program
//! writes, every link leads somewhere, it can reach nothing but its own files, and it stays
//! light. No network and no browser. `site/demo/`, `site/scenarios/` and `site/building/`
//! have their own checks; here each has to exist, all but the demo have to be linked from
//! the landing page, and the repository's README has to say how a visitor reaches each. The
//! quotations from commits in `site/building/` are compared with this repository's history.
#![cfg(unix)]

mod common;
use exo_json::{Map, ObjectBuilder, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};
use std::process::Command;

/// Where the site is to be served from. Social cards and the canonical link need a full
/// address, so it is written in the page; `site/README.md` says how to change it.
const BASE: &str = "https://bigthonk.github.io/exograph/";
const REPO: &str = "https://github.com/bigthonk/exograph";

fn root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../..")
}

fn read(rel: &str) -> String {
    let path = root().join(rel);
    std::fs::read_to_string(&path).unwrap_or_else(|e| panic!("{}: {e}", path.display()))
}

fn page() -> String {
    read("site/index.html")
}

/// Every tag of the page, comments left out: `<a href="x">` gives `a href="x"`.
fn tags(html: &str) -> Vec<String> {
    let mut out = Vec::new();
    let mut rest = html;
    while let Some(at) = rest.find('<') {
        rest = &rest[at + 1..];
        let end = if rest.starts_with("!--") { "-->" } else { ">" };
        let len = rest.find(end).expect("a tag ends");
        if end == ">" {
            out.push(rest[..len].to_string());
        }
        rest = &rest[len + end.len()..];
    }
    out
}

/// The value of a double-quoted attribute.
fn attr<'a>(tag: &'a str, name: &str) -> Option<&'a str> {
    let start = tag.find(&format!(" {name}=\""))? + name.len() + 3;
    Some(&tag[start..start + tag[start..].find('"')?])
}

/// The `content` of the `<meta>` whose `key` (`name`, `property`, `http-equiv`) is `value`.
fn meta(html: &str, key: &str, value: &str) -> String {
    tags(html)
        .iter()
        .find(|t| t.starts_with("meta ") && attr(t, key) == Some(value))
        .and_then(|t| attr(t, "content"))
        .unwrap_or_else(|| panic!("no <meta {key}=\"{value}\">"))
        .to_string()
}

/// The page's words: tags out, white space folded.
fn words(html: &str) -> String {
    let mut out = String::new();
    let mut in_tag = false;
    for c in html.chars() {
        match c {
            '<' => in_tag = true,
            '>' => in_tag = false,
            c if !in_tag => out.push(c),
            _ => {}
        }
    }
    out.split_whitespace().collect::<Vec<_>>().join(" ")
}

/// A stamped line with what differs from run to run made the same: the day, and the id of
/// the line it replaces, which is a hash that takes in the day. So the day and the id printed
/// on the page are those of the recording, and are not checked.
fn settled(line: &str) -> String {
    let mut out = String::new();
    let mut rest = line;
    while let Some(c) = rest.chars().next() {
        let day = rest.get(..10).is_some_and(|d| {
            d.char_indices().all(|(i, c)| match i {
                4 | 7 => c == '-',
                _ => c.is_ascii_digit(),
            })
        });
        if day {
            out.push_str("DAY");
            rest = &rest[10..];
        } else if rest.starts_with("#^") {
            out.push_str("#^LINE");
            rest = rest[2..].trim_start_matches(|c: char| c.is_ascii_hexdigit());
        } else {
            out.push(c);
            rest = &rest[c.len_utf8()..];
        }
    }
    out
}

/// Runs the program in `home` with nothing of this machine's own settings.
fn exograph(home: &Path, args: &[&str]) -> String {
    let out = Command::new(env!("CARGO_BIN_EXE_exograph"))
        .args(args)
        .env_clear()
        .env("HOME", home)
        .env("PATH", "/usr/bin:/bin")
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "{args:?}: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    String::from_utf8(out.stdout).unwrap()
}

const ALICE: &[&str] = &["--as", "person:alice"];
const CLAUDE_CODE: &[&str] = &["--as", "agent:claude-code", "--for", "person:alice"];
const CURSOR: &[&str] = &["--as", "agent:cursor", "--for", "person:alice"];

fn call(home: &Path, who: &[&str], tool: &str, args: &Value) -> Value {
    let args = args.to_string();
    let answer = exograph(home, &[&["call"], who, &[tool, args.as_str()]].concat());
    exo_json::parse(&answer).unwrap()
}

/// The story on the page, the one the browser demo tells (`demo/memory/replay-v1.json`),
/// played through the program with Claude Code as the writer and Cursor as the reader. The
/// lines printed on the page are the lines in the note, and the second client gets what the
/// page says it gets.
#[test]
fn the_page_shows_what_the_program_writes() {
    let dir = common::Home::new();
    let home = dir.path();
    let story: Value = exo_json::parse(&read("demo/memory/replay-v1.json")).unwrap();
    let note = story["note"].as_str().unwrap();
    let said = exograph(home, &["init", "--name", "alice", "--no-clients"]);
    assert!(said.contains(" serve --root "), "{said}");
    // Again, as a reader who already has a memory adds another client.
    let again = exograph(home, &["init", "--no-clients"]);
    assert!(again.contains(" serve --root "), "{again}");

    let vault = home.join("exograph/vaults/person/alice");
    let source = vault.join(story["source"]["note"].as_str().unwrap());
    std::fs::create_dir_all(source.parent().unwrap()).unwrap();
    std::fs::write(source, story["source"]["text"].as_str().unwrap()).unwrap();
    exograph(home, &["sync", "--no-fetch"]);

    let mut before: Option<String> = None;
    let mut ids: Vec<String> = Vec::new();
    for event in story["events"].as_array().unwrap() {
        let who = match event["actor"].as_str().unwrap() {
            "person:alice" => ALICE,
            _ => CLAUDE_CODE,
        };
        let mut line = Map::new();
        line.insert("category", event["category"].clone());
        line.insert("provenance", event["provenance"].clone());
        for key in ["unsourced", "sources"] {
            if !event[key].is_null() {
                line.insert(key, event[key].clone());
            }
        }
        let text = event["text"].as_str().unwrap().trim_end_matches('.');
        if event["supersedes"].is_null() {
            line.insert("text", text);
        } else {
            assert_eq!(event["supersedes"].as_str(), Some("launch-1"));
            line.insert("text", format!("{text}; replaces [[Launch#^{}]]", ids[0]));
        }
        let mut args = ObjectBuilder::new()
            .field("vault", story["vault"].clone())
            .field("note", note)
            .field("observations", vec![line]);
        args = match before {
            None => args.field("title", story["title"].clone()),
            Some(sum) => args.field("expected_checksum", sum),
        };
        let wrote = call(home, who, "note_append", &args.build());
        before = Some(wrote["checksum"].as_str().unwrap().to_string());
        ids.push(wrote["written"][0]["line_id"].as_str().unwrap().to_string());
        exograph(home, &["sync", "--no-fetch"]);
    }

    let written = std::fs::read_to_string(vault.join(note)).unwrap();
    let lines: Vec<String> = written
        .lines()
        .filter(|l| l.starts_with("- ["))
        .map(settled)
        .collect();
    assert_eq!(lines.len(), 3, "{written}");
    let shown = page();
    let file = shown.split("<pre").nth(1).unwrap();
    let file = &file[file.find('>').unwrap() + 1..file.find("</pre>").unwrap()];
    let printed: Vec<String> = file.lines().map(|l| settled(&words(l))).collect();
    assert_eq!(printed, lines, "site/index.html prints other lines");

    // The slips of paper on the first screen say the same, in the same order.
    let slips: Vec<String> = shown
        .split("<li class=\"slip")
        .skip(1)
        .take(3)
        .map(|s| words(&s[s.find('>').unwrap() + 1..s.find("<p class=\"then\"").unwrap()]))
        .collect();
    let told: Vec<String> = story["events"]
        .as_array()
        .unwrap()
        .iter()
        .map(|e| {
            let who = match e["kind"].as_str().unwrap() {
                "human" => "Alice",
                _ => "Claude Code",
            };
            let (tag, text) = (e["provenance"].as_str(), e["text"].as_str());
            let text = text.unwrap().trim_end_matches('.');
            format!("{who} {} {text}", tag.unwrap())
        })
        .collect();
    assert_eq!(slips, told);

    // "gets all three lines: Friday is current, and Alice decided it."
    let args = ObjectBuilder::new()
        .field("query", "launch")
        .field("verbosity", "detailed")
        .build();
    let found = call(home, CURSOR, "search", &args);
    let hits: BTreeMap<&str, &Value> = found["hits"]
        .as_array()
        .unwrap()
        .iter()
        .filter_map(|h| Some((h["loc"]["line_id"].as_str()?, h)))
        .collect();
    assert_eq!(hits.len(), 3, "{found}");
    assert_eq!(
        hits[ids[0].as_str()]["superseded_by"][0]["line_id"]
            .as_str()
            .unwrap(),
        ids[2].as_str()
    );
    let (guess, friday) = (hits[ids[1].as_str()], hits[ids[2].as_str()]);
    assert_eq!(guess["line"]["provenance"].as_str(), Some("inferred"));
    assert_eq!(guess["by"]["actor"].as_str(), Some("agent:claude-code"));
    assert!(friday["superseded_by"].is_null(), "{friday}");
    assert_eq!(friday["by"]["actor"].as_str(), Some("person:alice"));
    assert_eq!(friday["line"]["provenance"].as_str(), Some("stated"));
}

/// The clients and the install commands on the page are the ones that exist.
#[test]
fn the_page_offers_the_real_install_routes() {
    let html = page();
    let offered: Vec<&str> = html
        .split("init --client ")
        .skip(1)
        .map(|s| &s[..s.find('<').unwrap()])
        .collect();
    let real = exo_cli::Client::ALL;
    assert_eq!(offered, real.map(|c| c.name()));
    for client in real {
        let row = format!(
            "<th scope=\"row\" role=\"rowheader\">{}</th><td role=\"cell\"><code>exograph init --client {}</code></td>",
            client.label(),
            client.name()
        );
        assert!(html.contains(&row), "no row {row}");
    }
    let script =
        "curl -fsSL https://github.com/bigthonk/exograph/releases/latest/download/install.sh | sh";
    assert!(read("install.sh").contains(script));
    assert!(html.contains(&format!("<code>{script}</code>")));
    let brew = "brew install bigthonk/tap/exograph";
    assert!(read("CONTRIBUTING.md").contains(&format!("`{brew}`")));
    assert!(html.contains(&format!("<code>{brew}</code>")));
    // The site advertises the published crate. Until #352 the rewrite is
    // publish = false and its workspace declares no minimum Rust version.
    let published = read("Cargo.toml");
    let field = |prefix: &str| {
        published
            .lines()
            .find_map(|line| line.strip_prefix(prefix)?.strip_suffix('"'))
            .unwrap()
    };
    let name = field("name = \"");
    assert_eq!(name, env!("CARGO_PKG_NAME"));
    assert!(html.contains(&format!("<code>cargo install {name}</code>")));
    let rust = field("rust-version = \"");
    assert!(html.contains(&format!("Rust {rust} or later")));
}

/// The step after `exograph init` gives the README's first prompt, which names Exograph:
/// asked only to "remember", Claude Code used its own built-in memory (README.md, "Your
/// first prompt"). Exograph is then empty, and nothing reports an error. The step's markup
/// is compared whole, so no other instruction fits in beside it and nothing in it can hide
/// a word, and nothing else on the page starts with "Remember". Other wordings, and what
/// the style sheet or the markup around the step could hide, are not looked for.
#[test]
fn the_first_prompt_names_exograph() {
    let readme = read("README.md");
    let (_, rest) = readme.split_once("### Your first prompt\n").unwrap();
    let mut quotation = rest
        .lines()
        .take_while(|l| !l.trim_start().starts_with('#'))
        .skip_while(|l| !l.starts_with('>'));
    let prompt = quotation.next().unwrap().strip_prefix("> ").unwrap();
    assert_eq!(quotation.next(), Some(""), "the prompt is one line");
    assert!(prompt.starts_with("Remember in Exograph: "), "{prompt}");
    // Plain words, so that the page's quotation, which is compared with it, has no markup.
    assert!(!prompt.contains(['<', '&']), "{prompt}");

    let html = page();
    let (_, after_init) = html
        .split_once("<pre class=\"big\"><code>exograph init</code></pre>")
        .unwrap();
    let (step, _) = after_init.split_once("<table").unwrap();
    let folded = step.split_whitespace().collect::<Vec<_>>().join(" ");
    assert_eq!(
        folded,
        format!(
            "<p class=\"lead\">This makes your memory in <code>~/exograph</code> and adds \
             Exograph to the clients below that it finds on your machine. Restart one that \
             <code>init</code> lists as registered, then say: <q>{prompt}</q></p> <p>Say \
             “Exograph”: asked only to “remember”, Claude Code used its own built-in memory \
             when we tried it.</p>"
        )
    );
    let text = words(&html);
    let said: Vec<&str> = text.split("Remember").skip(1).collect();
    assert_eq!(said.len(), 1, "{said:?}");
    assert!(said[0].starts_with(" in Exograph: "), "{}", said[0]);
}

/// Check whole files and section IDs. The stories are linked from the homepage.
/// The standalone demo remains available from the repository.
#[test]
fn every_link_leads_somewhere() {
    let html = page();
    let tags = tags(&html);
    let ids: Vec<&str> = tags.iter().filter_map(|t| attr(t, "id")).collect();
    for (i, id) in ids.iter().enumerate() {
        assert!(!ids[..i].contains(id), "two elements have the id {id}");
    }
    let mut pages = BTreeMap::from(PAGES.map(|(_, link, _)| (link, 0)));
    for tag in &tags {
        for (name, link) in ["href", "src"]
            .iter()
            .filter_map(|a| Some((*a, attr(tag, a)?)))
        {
            if let Some(id) = link.strip_prefix('#') {
                assert!(ids.contains(&id), "no element for {link}");
            } else if link == BASE {
                assert_eq!(attr(tag, "rel"), Some("canonical"));
            } else if let Some(rest) = link.strip_prefix(REPO) {
                // The pages GitHub itself makes are named here; files are looked up.
                match rest.strip_prefix("/blob/main/") {
                    Some(file) => assert!(root().join(file).is_file(), "no file for {link}"),
                    None => assert!(
                        ["", "/issues", "/releases/latest"].contains(&rest),
                        "{link}"
                    ),
                }
            } else if let Some(links) = pages.get_mut(link) {
                // Only the `href` of an anchor takes a visitor there.
                *links += usize::from(tag.starts_with("a ") && name == "href");
            } else {
                assert!(!link.contains(':'), "{link} leaves the site");
                assert!(
                    root().join("site").join(link).exists(),
                    "no file for {link}"
                );
            }
        }
    }
    for (dir, link, what) in PAGES {
        if dir == "demo" {
            assert_eq!(pages[link], 0, "the demo is unlisted on the homepage");
        } else {
            assert!(pages[link] > 0, "no <a href=\"{link}\"> leads to {what}");
        }
        assert!(
            root().join("site").join(dir).join("index.html").is_file(),
            "site/{dir}/index.html is missing"
        );
    }
}

/// What GitHub names the section under a Markdown heading: lower case, spaces to hyphens,
/// other punctuation dropped.
fn slug(heading: &str) -> String {
    heading
        .trim()
        .to_lowercase()
        .chars()
        .filter_map(|c| match c {
            ' ' => Some('-'),
            c if c.is_alphanumeric() || c == '-' || c == '_' => Some(c),
            _ => None,
        })
        .collect()
}

/// The lines of a Markdown file that are not inside a fenced block.
fn prose(markdown: &str) -> Vec<&str> {
    let mut fenced = false;
    markdown
        .lines()
        .filter(|line| {
            let fence = line.trim_start().starts_with("```");
            fenced ^= fence;
            !fenced && !fence
        })
        .collect()
}

/// The sections of a Markdown file, as `slug` names them.
fn sections(markdown: &str) -> Vec<String> {
    prose(markdown)
        .iter()
        .filter(|line| line.starts_with('#'))
        .map(|line| slug(line.trim_start_matches('#')))
        .collect()
}

/// The targets of the links in a Markdown file. Those to its own sections, to files and to
/// sections of other Markdown files lead somewhere; those to other sites are not followed.
fn links_that_lead_somewhere(rel: &str) -> Vec<String> {
    let text = read(rel);
    let dir = root().join(rel).parent().unwrap().to_path_buf();
    let own = sections(&text);
    let mut links = Vec::new();
    for line in prose(&text) {
        let mut rest = line;
        while let Some(at) = rest.find("](") {
            rest = &rest[at + 2..];
            let end = rest
                .find(')')
                .unwrap_or_else(|| panic!("{rel}: a link does not end: {line}"));
            links.push(rest[..end].to_string());
            rest = &rest[end..];
        }
    }
    for link in links.iter().filter(|link| !link.contains("://")) {
        let (file, section) = link.split_once('#').unwrap_or((link, ""));
        let target = dir.join(file);
        assert!(
            file.is_empty() || target.exists(),
            "{rel}: no file for {link}"
        );
        let found = if section.is_empty() {
            true
        } else if file.is_empty() {
            own.iter().any(|s| s == section)
        } else if file.ends_with(".md") {
            let other = std::fs::read_to_string(&target).unwrap();
            sections(&other).iter().any(|s| s == section)
        } else {
            true
        };
        assert!(found, "{rel}: no section for {link}");
    }
    links
}

/// The pages that send a reader to the browser demo.
const GUIDES: [&str; 3] = ["README.md", "docs/GUIDE.md", "demo/README.md"];

/// The site's pages beside the landing page: the folder of each in `site/`, the link the
/// landing page has to it, and what the failures below call it. The link to the stories
/// names the file, so that it also opens from a copy on disk, where a link to a folder
/// shows the folder's listing. The links to the demo are older and name the folder; the
/// original's `tests/site.rs` asks for one of that form.
const PAGES: [(&str, &str, &str); 3] = [
    ("demo", "demo/", "the demo that needs no install"),
    ("scenarios", "scenarios/index.html", "the decision stories"),
    (
        "building",
        "building/index.html",
        "the story of a real correction",
    ),
];

/// The targets of the links in Markdown prose, and the texts of its code spans. A link is
/// `[words](target)` whole: outside a code span, where GitHub shows it as text, with the
/// bracket that opens its words in the same paragraph, and with no `!` before that
/// bracket, which makes a picture. It has words or a picture to select, and no link
/// inside its words: GitHub follows the inner one and shows the outer as text. A code span
/// is what stands between two backticks.
fn links_and_code(prose: &str) -> (BTreeSet<String>, BTreeSet<String>) {
    let (mut links, mut code) = (BTreeSet::new(), BTreeSet::new());
    // Where the words of each link found so far begin.
    let mut found: Vec<usize> = Vec::new();
    // The prose with a lone backtick where each code span stood.
    let mut plain = String::new();
    for (n, part) in prose.split('`').enumerate() {
        if n % 2 == 1 {
            code.insert(part.to_string());
            plain.push('`');
        } else {
            plain.push_str(part);
        }
    }
    let mut from = 0;
    while let Some(at) = plain[from..].find("](") {
        let close = from + at;
        from = close + 2;
        let Some(len) = plain[from..].find(')') else {
            break;
        };
        let paragraph = plain[..close].rfind("\n\n").map_or(0, |blank| blank + 2);
        // The bracket this one closes. The words may hold brackets of their own, as a
        // badge does: a picture inside a link.
        let mut inner = 0;
        let open = plain[paragraph..close]
            .char_indices()
            .rev()
            .find(|&(_, c)| {
                match c {
                    ']' => inner += 1,
                    '[' if inner == 0 => return true,
                    '[' => inner -= 1,
                    _ => {}
                }
                false
            });
        if let Some((open, _)) = open.map(|(at, c)| (paragraph + at, c))
            && !plain[..open].ends_with('!')
            && !found.iter().any(|&inner| inner > open)
        {
            // With nothing to select it leads nowhere, and is still a link inside another.
            found.push(open);
            if !plain[open + 1..close].trim().is_empty() {
                links.insert(plain[from..from + len].to_string());
            }
        }
    }
    (links, code)
}

/// The sentence of `site/README.md` that says the site is not served anywhere. The tests
/// below take the site for deployed when it is gone, and quote it in the failures that
/// turn on that.
const NOT_DEPLOYED: &str = "Nothing here is deployed yet.";

fn nothing_is_deployed() -> bool {
    let about = read("site/README.md");
    let folded = about.split_whitespace().collect::<Vec<_>>().join(" ");
    folded.contains(NOT_DEPLOYED)
}

#[test]
fn the_links_of_the_readme_and_the_guides_lead_somewhere() {
    for rel in GUIDES {
        let links = links_that_lead_somewhere(rel);
        assert!(!links.is_empty(), "{rel}: no links found");
        // The address the site is to have answers nothing until the site is served there.
        let site = BASE.trim_end_matches('/');
        assert!(
            !nothing_is_deployed() || !read(rel).contains(site),
            "{rel} links to {site}, and site/README.md says \"{NOT_DEPLOYED}\""
        );
    }
}

/// Most visitors arrive at the repository's README, not at this site. It offers the pages
/// of `PAGES` only as they can be reached, in its opening lines or in a section that those
/// link to. While `site/README.md` says that nothing is deployed, that is
/// `site/demo/index.html` and so on in a copy of the repository, each as a code span or as
/// the target of a link. Once the site is served, it is a link to the folder of each there,
/// and the README no longer says that a page is not hosted. `links_and_code` says what a
/// link is. What the sentences around a path or a link say, and markup that would hide
/// them, are not looked for.
#[test]
fn the_readme_leads_to_the_demo_and_the_stories_as_they_can_be_reached() {
    let readme = read("README.md");
    let lines = prose(&readme);
    let heads: Vec<usize> = (0..lines.len())
        .filter(|&i| lines[i].starts_with("## "))
        .collect();
    // The opening lines, and each section that a link in them leads to.
    let mut reach: Vec<&str> = lines[..heads[0]].to_vec();
    let (opening, _) = links_and_code(&reach.join("\n"));
    for (n, &at) in heads.iter().enumerate() {
        let end = heads.get(n + 1).copied().unwrap_or(lines.len());
        if opening.contains(&format!("#{}", slug(&lines[at][3..]))) {
            reach.extend(&lines[at..end]);
        }
    }
    let (links, code) = links_and_code(&reach.join("\n"));
    for (dir, _, what) in PAGES {
        let file = format!("site/{dir}/index.html");
        if nothing_is_deployed() {
            assert!(root().join(&file).is_file(), "{file} is missing");
            assert!(
                code.contains(&file) || links.contains(&file),
                "neither the README's opening lines nor a section they link to names \
                 {file}, {what}, as `{file}` or as the target of a link"
            );
        } else {
            assert!(
                links.contains(&format!("{BASE}{dir}/")),
                "site/README.md no longer says \"{NOT_DEPLOYED}\", and neither the README's \
                 opening lines nor a section they link to has a link to {BASE}{dir}/, {what}"
            );
        }
    }
    if !nothing_is_deployed() {
        let folded = readme.split_whitespace().collect::<Vec<_>>().join(" ");
        for stale in ["not hosted anywhere yet", "not hosted either"] {
            assert!(
                !folded.contains(stale),
                "site/README.md no longer says \"{NOT_DEPLOYED}\", and the README says \
                 \"{stale}\""
            );
        }
    }
}

/// What `git show` prints for `args` in this repository. CI has the whole history. In any
/// other copy, one without the object gives `None`, and the test that asks is skipped.
fn from_history(args: &[&str]) -> Option<String> {
    let ran = Command::new("git")
        .arg("-C")
        .arg(root())
        .arg("show")
        .args(args)
        .output();
    match ran {
        Ok(out) if out.status.success() => Some(String::from_utf8(out.stdout).unwrap()),
        failed => {
            assert!(std::env::var_os("CI").is_none(), "{args:?}: {failed:?}");
            eprintln!("skipped: this copy has no {args:?}");
            None
        }
    }
}

fn folded(text: &str) -> String {
    text.split_whitespace().collect::<Vec<_>>().join(" ")
}

/// `site/building/` tells a true story. Its quotations from a file are whole lines of the
/// commit they link to, and each commit in its list of review rounds says that the round
/// had no blocker. This needs the history, which CI has: elsewhere, a source archive or a
/// shallow clone skips it. The quotations from a pull request are in no commit and are not
/// checked, nor is what the page says around the quotations.
#[test]
fn the_real_story_quotes_the_history() {
    let html = read("site/building/index.html");
    let mut pinned = 0;
    let mut from_pull = 0;
    for quote in html.split("<blockquote cite=\"").skip(1) {
        let (cite, rest) = quote.split_once("\">").unwrap();
        let quoted = words(&rest[..rest.find("</blockquote>").unwrap()].replace("</p>", " "));
        let link = cite.strip_prefix(REPO).unwrap();
        let Some(place) = link.strip_prefix("/blob/") else {
            assert_eq!(link, "/pull/497", "a quotation from elsewhere");
            from_pull += 1;
            continue;
        };
        let (commit, file) = place.split_once('/').unwrap();
        // GitHub shows the lines of a Markdown file only as plain text.
        let (file, lines) = file.split_once("?plain=1#L").unwrap();
        let (first, last) = lines.split_once("-L").unwrap();
        let (first, last): (usize, usize) = (first.parse().unwrap(), last.parse().unwrap());
        let Some(text) = from_history(&[&format!("{commit}:{file}")]) else {
            return;
        };
        let lines: Vec<&str> = text.lines().take(last).skip(first - 1).collect();
        assert_eq!(quoted, folded(&lines.join(" ")), "{cite}");
        pinned += 1;
    }
    assert_eq!((pinned, from_pull), (2, 2), "quotations on the page");

    let list = html.split_once("<ul class=\"rounds\">").unwrap().1;
    let list = &list[..list.find("</ul>").unwrap()];
    let rounds: Vec<(String, String)> = list
        .split("<a href=\"")
        .skip(1)
        .map(|item| {
            let (link, rest) = item.split_once("\">").unwrap();
            let name = &rest[..rest.find(" ↗</a>").unwrap()];
            (name.to_string(), link.replace(REPO, ""))
        })
        .collect();
    let spelled = [
        "thirty-sixth",
        "thirty-seventh",
        "thirty-eighth",
        "thirty-ninth",
        "fortieth",
        "forty-first",
        "forty-second",
        "forty-third",
        "forty-fourth",
        "forty-fifth",
        "forty-sixth",
        "forty-seventh",
    ];
    assert_eq!(rounds.len(), spelled.len() + 1);
    for (n, (name, link)) in rounds.iter().enumerate() {
        assert_eq!(*name, format!("Round {}", 36 + n));
        let Some(nth) = spelled.get(n) else {
            assert_eq!(link, "/pull/497", "{name}");
            continue;
        };
        let commit = link.strip_prefix("/commit/").unwrap();
        let Some(message) = from_history(&["-s", "--format=%B", commit]) else {
            return;
        };
        let said = folded(&message);
        let round = format!("From the {nth} Codex review of this branch, ");
        let (_, found) = said
            .split_once(&round)
            .unwrap_or_else(|| panic!("{commit} answers another round than {name}"));
        assert!(
            found.starts_with("which found no blocker")
                || found.starts_with("the first without a blocker"),
            "{name}: {found}"
        );
    }
}

/// The public site never connects to an Exograph on the visitor's machine, asks for nothing
/// and loads nothing from elsewhere: the policy forbids it, and nothing in the page tries.
#[test]
fn the_page_reaches_nothing_but_its_own_files() {
    let html = page();
    let policy = meta(&html, "http-equiv", "Content-Security-Policy");
    let rules: BTreeMap<&str, &str> = policy
        .split(';')
        .filter_map(|r| r.trim().split_once(' '))
        .collect();
    let expected = [
        ("base-uri", "'none'"),
        ("connect-src", "'none'"),
        ("default-src", "'none'"),
        ("form-action", "'none'"),
        ("img-src", "'self'"),
        ("script-src", "'self'"),
        ("style-src", "'self'"),
    ];
    assert_eq!(rules, BTreeMap::from(expected));
    for tag in tags(&html) {
        let name = tag.split_whitespace().next().unwrap_or_default();
        assert!(
            ![
                "form", "input", "iframe", "object", "embed", "base", "style"
            ]
            .contains(&name),
            "<{tag}>"
        );
        let handler = tag
            .split_whitespace()
            .any(|a| a.starts_with("on") && a.contains('=') || a.starts_with("style="));
        assert!(!handler, "the policy blocks what <{tag}> has inline");
    }
    for file in ["site/index.html", "site/copy.js", "site/style.css"] {
        let text = read(file).to_lowercase();
        for word in [
            "localhost",
            &std::net::Ipv4Addr::LOCALHOST.to_string(),
            &format!("[{}]", std::net::Ipv6Addr::LOCALHOST),
            "fetch(",
            "xmlhttprequest",
            "websocket",
            "eventsource",
            "sendbeacon",
            "@import",
            "url(",
        ] {
            assert!(!text.contains(word), "{file} has {word}");
        }
    }
}

/// What the first visit downloads, before compression. A phone on a slow line gets it all
/// in about a second.
#[test]
fn the_page_is_light() {
    let size = |rel: &str| std::fs::metadata(root().join(rel)).unwrap().len();
    let html = page();
    let mut files = BTreeSet::from(["index.html".to_string()]);
    for tag in tags(&html) {
        let link = if tag.starts_with("link ") {
            "href"
        } else {
            "src"
        };
        files.extend(attr(&tag, link).filter(|f| *f != BASE).map(str::to_string));
    }
    assert!(files.len() >= 4, "{files:?}");
    let first_visit: u64 = files.iter().map(|f| size(&format!("site/{f}"))).sum();
    assert!(first_visit <= 40 * 1024, "{first_visit} bytes");
    // Only link previews load the card. Some services refuse one over 300 KB.
    assert!(size("site/social/card.png") <= 300_000);
}

#[test]
fn search_and_social_previews_are_filled_in() {
    let html = page();
    let title = &html[html.find("<title>").unwrap() + 7..html.find("</title>").unwrap()];
    assert!(
        (20..=60).contains(&title.len()),
        "title: {} bytes",
        title.len()
    );
    let description = meta(&html, "name", "description");
    assert!(
        (70..=160).contains(&description.len()),
        "{}",
        description.len()
    );
    assert_eq!(meta(&html, "property", "og:url"), BASE);
    assert_eq!(meta(&html, "name", "twitter:card"), "summary_large_image");
    for name in ["og:title", "og:description", "og:image:alt", "og:type"] {
        assert!(!meta(&html, "property", name).is_empty());
    }

    let image = meta(&html, "property", "og:image");
    let png = std::fs::read(root().join("site").join(image.strip_prefix(BASE).unwrap())).unwrap();
    assert_eq!(&png[..8], b"\x89PNG\r\n\x1a\n");
    let side = |at: usize| u32::from_be_bytes(png[at..at + 4].try_into().unwrap()).to_string();
    assert_eq!(side(16), meta(&html, "property", "og:image:width"));
    assert_eq!(side(20), meta(&html, "property", "og:image:height"));

    let data = html.split("application/ld+json\">").nth(1).unwrap();
    let data: Value = exo_json::parse(&data[..data.find("</script>").unwrap()]).unwrap();
    assert_eq!(data["url"].as_str(), Some(BASE));
    assert_eq!(data["name"].as_str(), Some("Exograph"));
}

/// WCAG 2.2 AA for text, 4.5 to 1, in both themes, for the pairs of colours listed here.
/// Text and grounds take their colours from the tokens, so that the list can cover them.
#[test]
fn text_has_enough_contrast() {
    let css = read("site/style.css");
    let tokens = |block: &str| -> BTreeMap<String, String> {
        block[..block.find('}').unwrap()]
            .lines()
            .filter_map(|l| {
                l.trim()
                    .strip_prefix("--")?
                    .strip_suffix(';')?
                    .split_once(": ")
            })
            .map(|(k, v)| (k.to_string(), v.to_string()))
            .collect()
    };
    let light = tokens(&css);
    let dark_block = css.split("prefers-color-scheme: dark").nth(1).unwrap();
    let mut dark = light.clone();
    dark.extend(tokens(dark_block));
    assert_ne!(light["bg"], dark["bg"]);
    for line in css.lines().map(str::trim) {
        let Some((name, value)) = line.trim_end_matches(';').split_once(": ") else {
            continue;
        };
        if [
            "color",
            "background",
            "stroke",
            "outline-color",
            "border-color",
        ]
        .contains(&name)
        {
            let from_tokens = value.starts_with("var(--");
            assert!(
                from_tokens || ["inherit", "transparent"].contains(&value),
                "{line}"
            );
        } else if !name.starts_with("--") {
            assert!(!value.contains('#') && !value.contains("rgb"), "{line}");
        }
    }

    let luminance = |hex: &str| -> f64 {
        let part = |at: usize| {
            let c = f64::from(u8::from_str_radix(&hex[at..at + 2], 16).unwrap()) / 255.0;
            if c <= 0.04045 {
                c / 12.92
            } else {
                ((c + 0.055) / 1.055).powf(2.4)
            }
        };
        0.2126 * part(1) + 0.7152 * part(3) + 0.0722 * part(5)
    };
    for (theme, t) in [("light", &light), ("dark", &dark)] {
        for (text, ground) in [
            ("ink", "bg"),
            ("ink", "code"),
            ("muted", "bg"),
            ("link", "bg"),
            ("on-field", "field"),
            ("thread", "field"),
            ("on-thread", "thread"),
            ("on-thread", "paper"),
            ("on-paper", "paper"),
            ("paper-muted", "paper"),
            ("on-stated", "stated"),
            ("on-guess", "guess"),
        ] {
            let (a, b) = (luminance(&t[text]), luminance(&t[ground]));
            let ratio = (a.max(b) + 0.05) / (a.min(b) + 0.05);
            assert!(ratio >= 4.5, "{theme}: {text} on {ground} is {ratio:.2}");
        }
    }
}
