//! The report, for a person who knows their notes and not Exograph's insides.
//!
//! It names files, line numbers and link targets, and quotes no other text of a note.

use std::collections::BTreeMap;

use exograph::util::unsafe_in_a_line;

use super::copy::{MANIFEST, Outcome, Work};
use super::plan::Plan;
use super::survey::{Construct, Link, Place, Survey, Trouble};

pub struct State {
    pub asked_to_copy: bool,
    pub wrote: bool,
    pub manifest_changed: bool,
    pub skip_refused: bool,
    /// The most entries of one kind that are listed.
    pub limit: usize,
}

pub fn report(plan: &Plan, work: &Work, survey: &Survey, state: &State) -> String {
    let copies = work.count(&Outcome::Copy);
    let present = work.count(&Outcome::Present);
    let refused = work.refused();
    let mut out = Out {
        text: String::new(),
        limit: state.limit,
    };

    out.line(if state.wrote {
        "IMPORTED"
    } else if state.asked_to_copy {
        "NOT IMPORTED: files were refused, so nothing was written."
    } else {
        "PREVIEW: nothing was written."
    });
    out.line(&format!("Place in the vault: {}/", shown(&plan.subtree)));
    let copied = if state.wrote { "copied" } else { "to copy" };
    out.line(&format!("{:>6} {copied}", copies));
    out.line(&format!("{present:>6} already there with the same content"));
    out.line(&format!("{refused:>6} refused"));
    out.line(&format!("{:>6} left out by the plan", plan.ignored.len()));
    if state.wrote {
        out.line(&format!(
            "The manifest {}/{MANIFEST} {}.",
            shown(&plan.subtree),
            if state.manifest_changed {
                "lists every imported file with its checksum"
            } else {
                "already listed all of them and was not touched"
            }
        ));
    }

    if refused > 0 {
        out.heading("Refused", "No file in the vault is ever replaced.");
        let entries = plan.files.iter().zip(&work.outcomes);
        out.list(entries.filter_map(|(file, outcome)| match outcome {
            Outcome::Refused(why) => Some(format!("{}: {}", shown(&file.source), shown(why))),
            _ => None,
        }));
    }
    exclusions(&mut out, plan);
    links(&mut out, &survey.links);
    constructs(&mut out, plan, &survey.constructs);

    if !plan.ambiguous_titles.is_empty() {
        out.heading(
            "Notes that share a title",
            "Ask for these by path; the title alone does not say which is meant.",
        );
        out.list(plan.ambiguous_titles.iter().map(|paths| list_of(paths)));
    }
    if !survey.unread.is_empty() {
        out.heading(
            "Not checked for links",
            "These changed or went away while the report was made.",
        );
        out.list(survey.unread.iter().map(|source| shown(source)));
    }

    out.heading("Next", "");
    if state.wrote {
        out.line(
            "The original files were only read. Exograph indexes the copies on its next pass.",
        );
        out.line("They are not committed: commit them in the vault's git repository when you are happy with them.");
        out.line(
            "Links inside sources are searchable text; they are not in Exograph's graph of links.",
        );
    } else if refused > 0 && !state.skip_refused {
        out.line(
            "Settle the refused files and plan again, or add --skip-refused to copy the others.",
        );
    } else {
        out.line("Run the same command with --copy to write the files.");
    }
    out.text
}

/// What the plan left out, by reason.
fn exclusions(out: &mut Out, plan: &Plan) {
    if plan.ignored.is_empty() {
        return;
    }
    out.heading(
        "Left out",
        "Exograph would not read these, so they are not copied.",
    );
    let mut by_reason: BTreeMap<&str, Vec<&str>> = BTreeMap::new();
    for ignored in &plan.ignored {
        let sources = by_reason.entry(&ignored.reason).or_default();
        sources.push(&ignored.source);
    }
    for (reason, sources) in by_reason {
        let words = match reason {
            "not_markdown" => "The name does not end in .md (in lower case)",
            "hidden_directory" => {
                "Directories whose name starts with a dot, with all that is in them"
            }
            "symlink" => "Symbolic links, which are not followed",
            "oversize" => "Over 8 MiB",
            "not_regular" => "Not an ordinary file",
            "non_utf8_name" => "The name is not UTF-8",
            "unreadable" => "Could not be read",
            other => other,
        };
        out.line(&format!("{} ({}):", shown(words), sources.len()));
        out.list(sources.into_iter().map(shown));
    }
}

fn links(out: &mut Out, links: &[Link]) {
    if links.is_empty() {
        return;
    }
    out.heading(
        "Links that need care",
        "The text is copied as it is. These links lead to no note, or not where they did.",
    );
    type Kind = fn(&Trouble) -> bool;
    let kinds: [(&str, Kind); 4] = [
        (
            "Nothing in the collection or the vault has this name",
            |t| matches!(t, Trouble::Nothing),
        ),
        ("The file is not copied", |t| {
            matches!(t, Trouble::LeftOut(_))
        }),
        (
            "The note is copied, but its name for Exograph is another",
            |t| matches!(t, Trouble::OtherName(_)),
        ),
        ("Several notes have this name; the first is taken", |t| {
            matches!(t, Trouble::Several(_))
        }),
    ];
    for (words, is_kind) in kinds {
        let these: Vec<&Link> = links.iter().filter(|l| is_kind(&l.trouble)).collect();
        if these.is_empty() {
            continue;
        }
        out.line(&format!("{words} ({}):", these.len()));
        out.list(these.into_iter().map(|link| {
            let rest = match &link.trouble {
                Trouble::Nothing => String::new(),
                Trouble::LeftOut(path) | Trouble::OtherName(path) => format!(" -> {}", shown(path)),
                Trouble::Several(paths) => format!(" -> {}", list_of(paths)),
            };
            format!("{} {}{rest}", at(&link.place), shown(&link.text))
        }));
    }
}

fn constructs(out: &mut Out, plan: &Plan, found: &BTreeMap<Construct, Vec<Place>>) {
    let boards: Vec<&str> = plan
        .ignored
        .iter()
        .map(|i| i.source.as_str())
        .filter(|source| source.ends_with(".canvas") || source.ends_with(".base"))
        .collect();
    if found.is_empty() && boards.is_empty() {
        return;
    }
    out.heading(
        "Obsidian features that do not work here",
        "Every note keeps them, byte for byte, as plain text you can search.",
    );
    for (construct, places) in found {
        let words = match construct {
            Construct::Embed => {
                "Embeds ![[...]]: the embedded note or picture is not shown in place"
            }
            Construct::BlockLink => "Links to a block [[note#^id]]: only the note is found",
            Construct::HeadingLink => "Links to a heading [[note#heading]]: only the note is found",
            Construct::Alias => "Aliases: a note is not found by its aliases",
            Construct::Comment => {
                "Comments %%...%%: hidden in Obsidian's reading view, but NOT hidden here; whoever can read the vault can find them"
            }
            Construct::Query => {
                "Dataview, Tasks, Bases and search queries: not run; the results are not in the note"
            }
            Construct::Template => "Templater commands <% %>: not run",
            Construct::Field => "Dataview fields key:: value: no meaning beyond their text",
            Construct::Callout => "Callouts > [!note]: an ordinary quotation",
        };
        out.line(&format!("{words} ({}):", places.len()));
        out.list(places.iter().map(at));
    }
    if !boards.is_empty() {
        out.line(&format!(
            "Canvas and Bases files: not copied ({}):",
            boards.len()
        ));
        out.list(boards.into_iter().map(shown));
    }
}

fn at(place: &Place) -> String {
    format!("{}:{}", shown(&place.source), place.line)
}

fn list_of(paths: &[String]) -> String {
    let paths: Vec<String> = paths.iter().map(|path| shown(path)).collect();
    paths.join(", ")
}

/// Names and links come from files: what could move the cursor or reorder the line is
/// written as an escape.
fn shown(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    for c in text.chars() {
        if unsafe_in_a_line(c) {
            out.extend(c.escape_default());
        } else {
            out.push(c);
        }
    }
    out
}

struct Out {
    text: String,
    limit: usize,
}

impl Out {
    fn line(&mut self, line: &str) {
        self.text.push_str(line);
        self.text.push('\n');
    }

    fn heading(&mut self, title: &str, words: &str) {
        self.line(&format!("\n== {title} =="));
        if !words.is_empty() {
            self.line(words);
        }
    }

    fn list(&mut self, entries: impl Iterator<Item = String>) {
        let mut left_out = 0;
        for (i, entry) in entries.enumerate() {
            if i < self.limit {
                self.line(&format!("  - {entry}"));
            } else {
                left_out += 1;
            }
        }
        if left_out > 0 {
            self.line(&format!("  ... and {left_out} more; --full lists them"));
        }
    }
}
