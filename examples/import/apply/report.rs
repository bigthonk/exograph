//! The report, for a person who knows their notes and not Exograph's insides.
//!
//! It names files, line numbers and link targets, and quotes no other text of a note.

use std::collections::BTreeMap;

use exo_write::chars::unsafe_in_a_line;

use super::copy::{Outcome, Work, Written};
use super::plan::Plan;
use super::survey::{Construct, Listed, Survey, Trouble};

pub struct State {
    pub asked_to_copy: bool,
    pub written: Option<Written>,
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

    let nothing = copies + present == 0;
    out.line(if state.written.is_some() {
        "IMPORTED"
    } else if state.asked_to_copy && refused > 0 && !state.skip_refused {
        "NOT IMPORTED: files were refused, so nothing was written."
    } else if state.asked_to_copy {
        "NOT IMPORTED: the plan has no note that can be copied. Nothing was written."
    } else {
        "PREVIEW: nothing was written."
    });
    out.line(&format!("Place in the vault: {}/", shown(&plan.subtree)));
    let copied = if state.written.is_some() {
        "copied"
    } else {
        "to copy"
    };
    out.line(&format!("{:>6} {copied}", copies));
    out.line(&format!("{present:>6} already there with the same content"));
    out.line(&format!("{refused:>6} refused"));
    out.line(&format!("{:>6} left out by the plan", plan.ignored.len()));
    if let Some(written) = &state.written {
        out.line(&format!(
            "{} lists the notes of this import with their checksums{}.",
            shown(&written.manifest),
            if written.new { "" } else { ", as before" }
        ));
    }

    if refused > 0 {
        out.heading("Refused", "No note in the vault is ever replaced.");
        let entries = plan.files.iter().zip(&work.outcomes);
        out.list(entries.filter_map(|(file, outcome)| match outcome {
            Outcome::Refused(why) => Some(format!("{}: {}", shown(&file.source), shown(why))),
            _ => None,
        }));
    }
    exclusions(&mut out, plan);
    links(&mut out, &survey.links);
    constructs(&mut out, plan, &survey.constructs);

    if survey.titles.total > 0 {
        out.heading(
            "Notes that share a title",
            "Ask for these by path; the title alone does not say which is meant.",
        );
        out.listed(&survey.titles);
    }
    if survey.unread.total > 0 {
        out.heading(
            "Not checked for links",
            "These changed or went away while the report was made.",
        );
        out.listed(&survey.unread);
    }

    out.heading("Next", "");
    if state.written.is_some() {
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
    } else if nothing {
        out.line("There is no note to copy.");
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
    let mut by_reason: BTreeMap<&str, Listed> = BTreeMap::new();
    for ignored in &plan.ignored {
        let listed = by_reason.entry(&ignored.reason).or_default();
        listed.push(out.limit, || {
            // Two names that are not UTF-8 can read the same; their bytes do not.
            let hex = ignored.source_hex.as_ref();
            let bytes = hex.map_or(String::new(), |hex| format!(" (bytes {})", shown(hex)));
            shown(&ignored.source) + &bytes
        });
    }
    for (reason, listed) in by_reason {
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
            "unreadable_entry" => "Directories with an entry that could not be read",
            other => other,
        };
        out.line(&format!("{} ({}):", shown(words), listed.total));
        out.listed(&listed);
    }
}

fn links(out: &mut Out, links: &BTreeMap<Trouble, Listed>) {
    if links.is_empty() {
        return;
    }
    out.heading(
        "Links that need care",
        "The text is copied as it is. These links lead to no note, or not where they did.",
    );
    for (trouble, listed) in links {
        let words = match trouble {
            Trouble::Nothing => "Nothing in the collection or the vault has this name",
            Trouble::LeftOut => "The file is not copied",
            Trouble::OtherName => "The note is there, but Exograph finds it only by this path",
            Trouble::Several => "Several notes have this name",
        };
        out.line(&format!("{words} ({}):", listed.total));
        out.listed(listed);
    }
}

fn constructs(out: &mut Out, plan: &Plan, found: &BTreeMap<Construct, Listed>) {
    let mut boards = Listed::default();
    for ignored in &plan.ignored {
        if ignored.source.ends_with(".canvas") || ignored.source.ends_with(".base") {
            boards.push(out.limit, || shown(&ignored.source));
        }
    }
    if found.is_empty() && boards.total == 0 {
        return;
    }
    out.heading(
        "Obsidian features that do not work here",
        "Every note keeps them, byte for byte, as plain text you can search.",
    );
    for (construct, listed) in found {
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
        out.line(&format!("{words} ({}):", listed.total));
        out.listed(listed);
    }
    if boards.total > 0 {
        out.line(&format!(
            "Canvas and Bases files: not copied ({}):",
            boards.total
        ));
        out.listed(&boards);
    }
}

/// Names and links come from files: what could move the cursor or reorder the line is
/// written as an escape.
pub fn shown(text: &str) -> String {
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

    fn listed(&mut self, listed: &Listed) {
        for entry in &listed.first {
            self.line(&format!("  - {entry}"));
        }
        self.more(listed.total - listed.first.len());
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
        self.more(left_out);
    }

    fn more(&mut self, left_out: usize) {
        if left_out > 0 {
            self.line(&format!("  ... and {left_out} more; --full lists them"));
        }
    }
}
