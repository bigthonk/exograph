//! The project website in `site/`, checked as files: what it shows is what the program
//! writes, every link leads somewhere, it can reach nothing but its own files, and it stays
//! light. No network and no browser. `site/demo/` and `site/scenarios/` have their own
//! owners and their own checks. The homepage links the stories and the public Atlas.
//! The standalone demo remains available through the guides.
#![cfg(unix)]

mod common;
use exo_json::{Map, ObjectBuilder, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};
use std::process::Command;

/// Where the site is served. Social cards and the canonical link need a full
/// address, so it is written in the page; `site/README.md` says how to change it.
const BASE: &str = "https://exograph.ai/";
const REPO: &str = "https://github.com/bigthonk/exograph";

fn root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..")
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
    let (_, example) = shown
        .split_once("id=\"markdown\"")
        .expect("Markdown example");
    let file = example
        .split_once("</details>")
        .unwrap()
        .0
        .split_once("<pre")
        .unwrap()
        .1;
    let file = &file[file.find('>').unwrap() + 1..file.find("</pre>").unwrap()];
    let printed: Vec<String> = file.lines().map(|l| settled(&words(l))).collect();
    assert_eq!(printed, lines, "site/index.html prints other lines");

    // The slips of paper in the example say the same, in the same order.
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
    // The legacy crate can replace an existing Codex server entry.
    assert!(!html.contains("cargo install exograph"));
    assert!(html.contains("crates.io package still installs 0.1.0"));
}

/// The install command gets the latest release, so the step after it is `init` as it stands.
/// A check for one version there would stop `init` at the next release.
#[test]
fn init_follows_the_install_command_whatever_the_release_is() {
    let between = |text: &str, from: &str, to: &str| {
        let (_, rest) = text.split_once(from).unwrap_or_else(|| panic!("no {from}"));
        let (part, _) = rest.split_once(to).unwrap_or_else(|| panic!("no {to}"));
        part.to_string()
    };
    let commands = |markdown: &str| {
        let blocks = markdown.split("```sh\n").skip(1);
        blocks
            .map(|b| b.split_once("```").unwrap().0.trim_end().to_string())
            .collect::<Vec<_>>()
    };
    let readme = between(
        &read("README.md"),
        "\n## Install\n",
        "\n## Your first handoff\n",
    );
    let install =
        "curl -fsSL https://github.com/bigthonk/exograph/releases/latest/download/install.sh | sh";
    // The upgrade warning can identify the legacy release. The commands
    // themselves must still be unpinned and in this order.
    assert_eq!(
        commands(&readme).join("\n"),
        format!("{install}\n~/.local/bin/exograph init")
    );
    assert!(readme.contains("0.1.0") && readme.contains("cargo install exograph"));
    let guide = between(
        &read("docs/GUIDE.md"),
        "\n## Set up for one person\n",
        "\n### ",
    );
    assert_eq!(commands(&guide), ["exograph init"]);
    // The guide's setup step should never require a particular version.
    let (before, _) = guide.split_once("exograph init\n```").unwrap();
    let version = before
        .split(|c: char| !(c.is_ascii_digit() || c == '.'))
        .find(|w| w.trim_matches('.').contains('.'));
    assert_eq!(version, None, "docs/GUIDE.md: a version before `init`");
    let step = between(
        &page(),
        "<h3>Connect your assistant</h3>",
        "<pre class=\"big\"><code>exograph init</code></pre>",
    );
    assert_eq!(step.trim(), "", "nothing comes before `init`");
}

/// The first handoff must explicitly name the shared memory service in
/// both places. Otherwise a client can choose its own built-in memory.
#[test]
fn the_first_prompt_names_exograph() {
    let readme = read("README.md");
    let (_, rest) = readme.split_once("## Your first handoff\n").unwrap();
    let prompt = rest
        .lines()
        .skip_while(|line| !line.starts_with("> "))
        .map_while(|line| line.strip_prefix("> "))
        .collect::<Vec<_>>()
        .join(" ");
    assert!(prompt.starts_with("Remember in Exograph: "), "{prompt}");
    assert!(
        prompt.contains("SQLite") && prompt.contains("portable Rust"),
        "{prompt}"
    );
    assert!(!prompt.contains(['<', '&']), "{prompt}");

    let html = page();
    let (_, after_init) = html
        .split_once("<pre class=\"big\"><code>exograph init</code></pre>")
        .unwrap();
    let (step, _) = after_init.split_once("<table").unwrap();
    let folded = step.split_whitespace().collect::<Vec<_>>().join(" ");
    assert!(
        folded.contains(&format!("<blockquote>{prompt}</blockquote>")),
        "The first prompt differs from the README: {folded}"
    );
    assert!(step.contains("Restart") && step.contains("~/exograph"));
    assert_eq!(words(&html).matches("Remember").count(), 1);
}

/// Check the actual public history, not just the presence of the canvas.
/// Each replay point has a corresponding evidence row in the local script.
#[test]
fn the_replay_includes_the_root_cutover() {
    let js = read("site/history.js");
    let (points, evidence) = js
        .trim()
        .strip_prefix("const data=")
        .unwrap()
        .trim_end_matches(';')
        .split_once(";const evidence=")
        .unwrap();
    let points = exo_json::parse(points).unwrap();
    let points = points.as_array().unwrap();
    let evidence = exo_json::parse(evidence).unwrap();
    let evidence = evidence.as_array().unwrap();
    assert_eq!(points.len(), evidence.len());
    let html = page();
    let tags = tags(&html);
    let slider = tags
        .iter()
        .find(|t| attr(t, "id") == Some("slider"))
        .unwrap();
    assert_eq!(
        attr(slider, "max").unwrap().parse::<usize>().unwrap(),
        points.len()
    );
    let cutover = points
        .iter()
        .position(|row| row[0].as_u64() == Some(1555))
        .unwrap();
    assert!(evidence[cutover][2].as_str().unwrap().contains("SQLite"));
    assert!(html.contains("href=\"atlas/index.html#pr-1555\""));
    assert!(html.contains("<canvas id=\"sky\""));
}

/// Check the local files and section IDs, including the Atlas deep link.
/// The standalone demo remains available from the guides.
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
                    Some(file) => {
                        let (file, section) = file.split_once('#').unwrap_or((file, ""));
                        assert!(root().join(file).is_file(), "no file for {link}");
                        assert!(
                            section.is_empty()
                                || sections(&read(file)).iter().any(|s| s == section),
                            "no section for {link}"
                        );
                    }
                    // Every release has the two files; packaging/checksums.sh writes them.
                    None => assert!(
                        [
                            "",
                            "/issues",
                            "/releases/latest",
                            // The migration and backup instructions for 0.1.0 users.
                            "/releases/tag/v0.2.0",
                            "/releases/latest/download/install.sh",
                            "/releases/latest/download/SHA256SUMS",
                        ]
                        .contains(&rest),
                        "{link}"
                    ),
                }
            } else if link == "atlas/index.html#pr-1555" {
                assert!(tag.starts_with("a ") && name == "href");
                assert!(read("site/atlas/atlas.js").contains("#pr-"));
            } else if let Some(links) = pages.get_mut(link) {
                // Only the `href` of an anchor takes a visitor there.
                *links += usize::from(tag.starts_with("a ") && name == "href");
            } else {
                assert!(
                    !link.contains([':', '?'])
                        && !link.starts_with('/')
                        && !link.split('/').any(|part| part == ".."),
                    "{link} leaves the site or uses a query"
                );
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
const GUIDES: [&str; 6] = [
    "README.md",
    "docs/GUIDE.md",
    "demo/README.md",
    "site/README.md",
    "site/demo/README.md",
    "site/scenarios/README.md",
];

/// The site's pages beside the landing page: the folder of each in `site/`, the link the
/// landing page has to it, and what the failures below call it. The link to the stories
/// names the file, so that it also opens from a copy on disk, where a link to a folder
/// shows the folder's listing. The demo remains unlisted on the homepage.
const PAGES: [(&str, &str, &str); 7] = [
    ("atlas", "atlas/index.html", "the public Atlas"),
    ("engineering", "engineering/index.html", "engineering"),
    ("mission", "mission/index.html", "the mission"),
    ("start", "start/index.html", "the quickstart"),
    ("agents", "agents/index.html", "the agent guide"),
    ("demo", "demo/", "the demo that needs no install"),
    ("scenarios", "scenarios/index.html", "the decision stories"),
];

/// The targets of the links in Markdown prose, and the texts of its code spans. A link is
/// `[words](target)` whole: outside a code span, where GitHub shows it as text, with the
/// bracket that opens its words in the same paragraph, and with no `!` before that
/// bracket, which makes a picture. It has words or a picture to select, and no link
/// inside its words: GitHub follows the inner one and shows the outer as text. A code span
/// is delimited by matching runs of backticks.
fn links_and_code(prose: &str) -> (BTreeSet<String>, BTreeSet<String>) {
    let (mut links, mut code) = (BTreeSet::new(), BTreeSet::new());
    // Where the words of each link found so far begin.
    let mut found: Vec<usize> = Vec::new();
    // The prose with a lone backtick where each code span stood.
    let mut plain = String::new();
    let mut rest = prose;
    while let Some(start) = rest.find('`') {
        plain.push_str(&rest[..start]);
        let span = &rest[start..];
        rest = span.trim_start_matches('`');
        let marker = &span[..span.len() - rest.len()];
        let close = rest.match_indices(marker).find(|&(at, _)| {
            !rest[..at].ends_with('`') && !rest[at + marker.len()..].starts_with('`')
        });
        if let Some((at, _)) = close {
            code.insert(rest[..at].to_string());
            plain.push('`');
            rest = &rest[at + marker.len()..];
        } else {
            plain.push_str(marker);
        }
    }
    plain.push_str(rest);
    let replay = format!("{BASE}demo/");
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
            let label = plain[open + 1..close].trim();
            if !label.is_empty() {
                // Check labels even on additional links with titles. Keep the
                // exact destination check for the required links below.
                let target = plain[from..from + len]
                    .split_whitespace()
                    .next()
                    .unwrap_or_default()
                    .trim_matches(['<', '>']);
                if target == replay {
                    let words = label.split_whitespace().collect::<Vec<_>>().join(" ");
                    assert!(
                        words.to_lowercase().contains("simulated replay"),
                        "unlabelled replay: {label}"
                    );
                }
                links.insert(plain[from..from + len].to_string());
            }
        }
    }
    (links, code)
}

#[test]
fn the_links_of_the_readme_and_the_guides_lead_somewhere() {
    for rel in GUIDES {
        assert!(
            !links_that_lead_somewhere(rel).is_empty(),
            "{rel}: no links found"
        );
        let markdown = read(rel);
        let (links, _) = links_and_code(&prose(&markdown).join("\n"));
        let replay = if rel == "README.md" {
            "atlas/"
        } else {
            "demo/"
        };
        assert!(
            links.contains(&format!("{BASE}{replay}")),
            "{rel}: missing replay"
        );
        let text = markdown
            .split_whitespace()
            .collect::<Vec<_>>()
            .join(" ")
            .to_lowercase();
        for stale in [
            "nothing here is deployed yet",
            "not hosted",
            "bigthonk.github.io/exograph",
        ] {
            assert!(
                !text.contains(stale),
                "{rel}: stale site information: {stale}"
            );
        }
    }
}

/// The README introduces Atlas and the quickstart. The storage section links
/// to the self-hosted guide and the animated illustration links to the live Atlas.
#[test]
fn the_readme_links_to_the_live_site_and_self_hosted_quickstart() {
    let readme = read("README.md");
    let lines = prose(&readme);
    let opening = lines
        .iter()
        .take_while(|line| !line.starts_with("## "))
        .copied()
        .collect::<Vec<_>>()
        .join("\n");
    let (links, _) = links_and_code(&opening);
    let (all, _) = links_and_code(&lines.join("\n"));
    for target in [
        &format!("{BASE}atlas/"),
        &format!("{BASE}start/"),
        "docs/WHY.md",
        "#install",
    ] {
        assert!(
            links.contains(target),
            "README opening: missing link to {target}"
        );
    }
    assert!(all.contains("docs/GUIDE.md#self-hosted-quickstart"));
    assert!(all.contains(&format!("{BASE}atlas/#pr-1555")));
    assert!(all.contains(&format!("{REPO}/pull/1555")));
    assert!(root().join("docs/media/atlas.gif").is_file());
    assert!(opening.contains(&format!("](docs/media/atlas.gif)]({BASE}atlas/)")));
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
        ("media-src", "'self'"),
        ("script-src", "'self'"),
        ("style-src", "'self'"),
    ];
    assert_eq!(rules, BTreeMap::from(expected));
    for tag in tags(&html) {
        let name = tag.split_whitespace().next().unwrap_or_default();
        assert!(
            !["form", "iframe", "object", "embed", "base", "style"].contains(&name),
            "<{tag}>"
        );
        if name == "input" {
            assert_eq!(attr(&tag, "type"), Some("range"));
            assert_eq!(attr(&tag, "id"), Some("slider"));
        }
        let handler = tag
            .split_whitespace()
            .any(|a| a.starts_with("on") && a.contains('=') || a.starts_with("style="));
        assert!(!handler, "the policy blocks what <{tag}> has inline");
    }
    for file in [
        "site/index.html",
        "site/copy.js",
        "site/style.css",
        "site/motion.css",
        "site/history.js",
        "site/memory.js",
        "site/favicon.svg",
    ] {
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

/// Count every initial resource before compression. The film loads only on demand.
#[test]
fn the_page_is_light() {
    let size = |rel: &str| std::fs::metadata(root().join(rel)).unwrap().len();
    let html = page();
    let mut files = BTreeSet::from(["index.html".to_string()]);
    let mut films = 0;
    for tag in tags(&html) {
        if tag.starts_with("video ") {
            films += 1;
            assert_eq!(attr(&tag, "preload"), Some("none"));
            assert_eq!(attr(&tag, "src"), Some("Exograph-question.mp4"));
            assert!(!tag.contains("autoplay"));
            assert!(size("site/Exograph-question.mp4") > 0);
            continue;
        }
        let link = if tag.starts_with("link ") {
            "href"
        } else {
            "src"
        };
        files.extend(attr(&tag, link).filter(|f| *f != BASE).map(str::to_string));
    }
    assert_eq!(films, 1);
    assert_eq!(
        files,
        BTreeSet::from(
            [
                "index.html",
                "copy.js",
                "style.css",
                "history.js",
                "memory.js",
                "motion.css",
                "favicon.svg"
            ]
            .map(str::to_owned)
        )
    );
    let first_visit: u64 = files.iter().map(|f| size(&format!("site/{f}"))).sum();
    assert!(first_visit <= 280 * 1024, "{first_visit} bytes");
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
    let tags = tags(&html);
    let canonical: Vec<_> = tags
        .iter()
        .filter(|tag| tag.starts_with("link ") && attr(tag, "rel") == Some("canonical"))
        .map(|tag| attr(tag, "href"))
        .collect();
    assert_eq!(canonical, [Some(BASE)]);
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
