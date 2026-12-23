//! The `[[repo]]` list a running server follows: the reference's `Root::refresh_repos`
//! (`src/store/mod.rs`), issue #329.
//!
//! A server reads `exograph.toml` again before each tool call and at every tick of its
//! indexer thread, and puts a changed `[[repo]]` list in force without a restart. Only
//! that list follows. The poller's pace and the index's limits belong to the running
//! process and stay as they were when the server started, and so does the identity of
//! a stdio session. A session of an HTTP server has the rest of its config from the
//! file as it was when the session was opened (`CliHost::open` in `serve`), not from
//! the start of the server.
//!
//! One [`Follow`] serves one process: its sessions and its indexer thread share it, so
//! what one has taken the others take, even when the file is bad by the time they look.
//! Each of them keeps a list of its own and asks [`Follow::refresh`] to bring it up to
//! date, which says how that list changed.
//!
//! The text is compared, not the modification time: the file is small, and an edit can
//! keep both its size and its time. An editor may empty a file before it writes it, and
//! half a config can parse with repositories missing, so a changed text counts only
//! when a second read, [`CONFIG_SETTLE`] later, finds the same. A file that cannot be
//! read or does not parse changes nothing: the last good list stays in force, and
//! [`Looked::refused`] says why until the file is good again.

use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::time::Duration;

use exo_access::Result;
use exo_config::{Config, RepoConfig};

use crate::serve::lock;
use crate::tools::{root_texts, without_root};

/// How long [`Follow::refresh`] waits before it reads a changed file once more, to see
/// that nobody is in the middle of writing it.
pub const CONFIG_SETTLE: Duration = Duration::from_millis(50);

/// The most characters of a config error that `status` shows.
pub const CONFIG_ERROR_MAX_CHARS: usize = 500;

/// How one holder's `[[repo]]` list changed in one [`Follow::refresh`].
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct RepoChanges {
    /// Ids listed now that were not before, and ids whose URL or refs changed.
    pub changed: Vec<String>,
    /// Ids no longer listed.
    pub removed: Vec<String>,
}

impl RepoChanges {
    pub fn is_empty(&self) -> bool {
        self.changed.is_empty() && self.removed.is_empty()
    }
}

/// What one [`Follow::refresh`] found.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Looked {
    /// How the list that was handed in changed.
    pub changes: RepoChanges,
    /// Why the `exograph.toml` on disk is not in force, on one line; `None` when it is.
    pub refused: Option<String>,
    /// Whether the list in force is that of the file on disk. False while the file is
    /// bad or being changed: another process may have seen a newer list then, and
    /// index by it.
    pub current: bool,
}

/// An `exograph.toml` that was read after the server started and is not used.
#[derive(Debug)]
struct Refused {
    /// What the file held; `None` when it could not be read.
    text: Option<String>,
    /// What is wrong with it, on one line.
    why: String,
}

/// The `[[repo]]` list in force for one process.
#[derive(Debug)]
struct Followed {
    /// The text of the last `exograph.toml` that was good. At the start it is the
    /// file's, when that still parses to the list the server was handed; `None` when
    /// it does not or cannot be read, until a look finds a good one.
    text: Option<String>,
    /// Its `[[repo]]` tables.
    repos: Vec<RepoConfig>,
    /// The file on disk, when it is not that one and cannot be used.
    refused: Option<Refused>,
    /// Whether the last look found the file to be that one: neither refused nor in the
    /// middle of a change.
    current: bool,
}

/// Where the text of the config comes from: the file, or what a test says it holds.
pub trait ConfigText {
    fn read(&mut self) -> Result<String>;
}

/// `<root>/exograph.toml`.
struct OnDisk<'a> {
    root_dir: &'a Path,
}

impl ConfigText for OnDisk<'_> {
    fn read(&mut self) -> Result<String> {
        Config::read(self.root_dir)
    }
}

impl Followed {
    fn accept(&mut self) {
        self.refused = None;
        self.current = true;
    }

    /// Reads the file again; `settle` is the pause before the second read of a text
    /// that changed.
    fn look<F: ConfigText>(&mut self, file: &mut F, roots: &[String], settle: Duration) {
        let mut read = file.read();
        if let Ok(text) = &read {
            if self.text.as_deref() == Some(text.as_str()) {
                // The file in force: as it was, or put back after a bad edit.
                self.accept();
                return;
            }
            if self.text.is_none() {
                // No text was known when the server started (`Follow::new`). A file
                // that says what the server started with is the one it started with,
                // as far as the repositories go.
                if let Ok(config) = Config::parse(text) {
                    if config.repos == self.repos {
                        self.text = Some(text.clone());
                        self.accept();
                        return;
                    }
                }
            }
            self.current = false;
            if let Some(refused) = &self.refused {
                if refused.text.as_deref() == Some(text.as_str()) {
                    return;
                }
            }
            std::thread::sleep(settle);
            let again = file.read();
            if let Ok(now) = &again {
                if now != text {
                    // Still being written: looked at later. Unless it is the file in
                    // force again.
                    if self.text.as_deref() == Some(now.as_str()) {
                        self.accept();
                    }
                    return;
                }
            }
            read = again;
        }
        let (text, parsed) = match read {
            Ok(text) => {
                let parsed = Config::parse(&text);
                (Some(text), parsed)
            }
            Err(e) => (None, Err(e)),
        };
        match (parsed, text) {
            (Ok(config), Some(text)) => {
                self.text = Some(text);
                self.repos = config.repos;
                self.accept();
            }
            (Ok(_), None) => {}
            (Err(e), text) => {
                let why = one_line(&without_root(&e.to_string(), roots));
                self.refused = Some(Refused { text, why });
                self.current = false;
            }
        }
    }
}

/// The `[[repo]]` list of one server process, as its sessions and its indexer thread
/// follow it.
#[derive(Debug)]
pub struct Follow {
    root_dir: PathBuf,
    /// The texts the root is known by, which a reason does not show.
    roots: Vec<String>,
    state: Mutex<Followed>,
}

impl Follow {
    /// The list of a server that starts on `root_dir` with `config`, which was read
    /// from its `exograph.toml` a moment ago.
    ///
    /// A server is handed the parsed file and not its text, so the file is read once
    /// more here for the text the server starts from: that of the file as it is now,
    /// when it lists the repositories of `config`. When it does not, or cannot be read,
    /// no text is known, and the first look goes by the repositories.
    pub fn new(root_dir: &Path, config: &Config) -> Follow {
        let text = match Config::read(root_dir) {
            Ok(text) => match Config::parse(&text) {
                Ok(now) if now.repos == config.repos => Some(text),
                _ => None,
            },
            Err(_) => None,
        };
        Follow {
            root_dir: root_dir.to_path_buf(),
            roots: root_texts(root_dir),
            state: Mutex::new(Followed {
                text,
                repos: config.repos.clone(),
                refused: None,
                current: true,
            }),
        }
    }

    /// Reads `exograph.toml` again and, when it changed and parses, puts its `[[repo]]`
    /// list in force for this process; then brings `repos`, the caller's own list, up
    /// to date, and says how it changed. Blocks for [`CONFIG_SETTLE`] when the file
    /// changed.
    pub fn refresh(&self, repos: &mut Vec<RepoConfig>) -> Looked {
        let mut file = OnDisk {
            root_dir: &self.root_dir,
        };
        self.refresh_from(&mut file, repos, CONFIG_SETTLE)
    }

    /// [`Follow::refresh`], with `file` for the reads and `settle` for the pause before
    /// the second read of a text that changed.
    pub fn refresh_from<F: ConfigText>(
        &self,
        file: &mut F,
        repos: &mut Vec<RepoConfig>,
        settle: Duration,
    ) -> Looked {
        let mut state = lock(&self.state);
        state.look(file, &self.roots, settle);
        let refused = match &state.refused {
            Some(refused) => Some(refused.why.clone()),
            None => None,
        };
        let mut looked = Looked {
            changes: RepoChanges::default(),
            refused,
            current: state.current,
        };
        if state.repos == *repos {
            return looked;
        }
        let before = core::mem::replace(repos, state.repos.clone());
        for repo in repos.iter() {
            if !before.contains(repo) {
                looked.changes.changed.push(repo.id.clone());
            }
        }
        for old in &before {
            let mut listed = false;
            for repo in repos.iter() {
                if repo.id == old.id {
                    listed = true;
                }
            }
            if !listed {
                looked.changes.removed.push(old.id.clone());
            }
        }
        looked
    }
}

/// True for a line of a TOML error that quotes the file: `  |`, `3 | secret = 1`.
fn quotes_the_file(line: &str) -> bool {
    let rest = line
        .trim_start()
        .trim_start_matches(|c: char| c.is_ascii_digit());
    rest.trim_start().starts_with('|')
}

/// A config error on one line, for `status`: without the lines of the file that the
/// TOML parser quotes, and at most [`CONFIG_ERROR_MAX_CHARS`] characters.
pub fn one_line(message: &str) -> String {
    let mut joined = String::new();
    for line in message.lines() {
        if quotes_the_file(line) {
            continue;
        }
        let said = line.trim();
        if said.is_empty() {
            continue;
        }
        if !joined.is_empty() {
            joined.push_str(": ");
        }
        joined.push_str(said);
    }
    let mut out = String::new();
    for c in joined.chars().take(CONFIG_ERROR_MAX_CHARS) {
        // A name in the file can hold any character, written as an escape.
        if c.is_control() || c == '\u{2028}' || c == '\u{2029}' {
            out.push(' ');
        } else {
            out.push(c);
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use exo_access::Error;

    const MINIMAL: &str = "schema = 2\norganisation = \"acme\"\n";

    fn repo_table(id: &str, refs: &str) -> String {
        format!("[[repo]]\nurl = \"/srv/{id}\"\nid = \"{id}\"\nrefs = {refs}\n")
    }

    /// A root with `text` as its config, and the server's list of it.
    fn root_with(what: &str, text: &str) -> (PathBuf, Follow, Vec<RepoConfig>) {
        let dir = crate::tests::temp_dir(what);
        std::fs::write(dir.join(exo_config::FILE_NAME), text).unwrap();
        let config = Config::load(&dir).unwrap();
        let follow = Follow::new(&dir, &config);
        (dir, follow, config.repos)
    }

    fn ids(repos: &[RepoConfig]) -> Vec<&str> {
        repos.iter().map(|repo| repo.id.as_str()).collect()
    }

    /// The reference's `refresh_repos_follows_the_repositories_and_nothing_else`. Only
    /// the list can follow here: it is all `refresh` is handed.
    #[test]
    fn refresh_follows_the_repositories() {
        let a = repo_table("a", "[\"HEAD\"]");
        let b = repo_table("b", "[\"HEAD\"]");
        let (dir, follow, mut repos) = root_with("follow", &format!("{MINIMAL}{a}{b}"));
        let path = dir.join(exo_config::FILE_NAME);
        let write = |text: String| std::fs::write(&path, text).unwrap();
        let unchanged = Looked {
            changes: RepoChanges::default(),
            refused: None,
            current: true,
        };
        assert_eq!(follow.refresh(&mut repos), unchanged, "nothing changed");

        // `a` tracks another ref, `b` is gone, `c` is new, and the pace changes too.
        let a2 = repo_table("a", "[\"HEAD\", \"dev\"]");
        let c = repo_table("c", "[\"HEAD\"]");
        let edited = format!("{MINIMAL}[fetch]\npoll_seconds = 7\n{a2}{c}[people.bea]\n");
        write(edited.clone());
        let mut other = repos.clone();
        let changes = RepoChanges {
            changed: vec!["a".into(), "c".into()],
            removed: vec!["b".into()],
        };
        let expected = Looked {
            changes: changes.clone(),
            refused: None,
            current: true,
        };
        assert_eq!(follow.refresh(&mut repos), expected);
        assert_eq!(ids(&repos), ["a", "c"]);
        assert_eq!(repos[0].refs, ["HEAD", "dev"]);
        assert_eq!(follow.refresh(&mut repos), unchanged, "said once");

        // A bad file changes nothing. A holder that never saw the good one before it
        // takes over the same list, and hears the same about the bad one.
        write(format!("{edited}{c}"));
        let looked = follow.refresh(&mut repos);
        assert!(looked.changes.is_empty() && !looked.current, "{looked:?}");
        let why = looked.refused.unwrap();
        assert!(why.contains("configured twice"), "{why}");
        let looked = follow.refresh(&mut other);
        assert_eq!(
            looked,
            Looked {
                changes,
                refused: Some(why),
                current: false
            }
        );
        assert_eq!(other, repos);

        // So with one that is not there. Its place on the machine is not told.
        std::fs::remove_file(&path).unwrap();
        let looked = follow.refresh(&mut repos);
        assert!(looked.changes.is_empty() && !looked.current, "{looked:?}");
        let why = looked.refused.unwrap();
        assert!(why.starts_with("read <root>/exograph.toml: "), "{why}");

        // The file in force is put back.
        write(edited);
        assert_eq!(follow.refresh(&mut repos), unchanged);
        assert_eq!(ids(&repos), ["a", "c"]);
        let _ = std::fs::remove_dir_all(&dir);
    }

    /// The pause before the second read of a file that changed is taken by the
    /// server's own `refresh`, and is the reference's 50 ms. So a file of which an
    /// editor has written a valid beginning when the first read comes, and the rest
    /// within the pause, is not taken for the new list.
    #[test]
    fn refresh_waits_for_a_changed_file_to_settle() {
        assert_eq!(CONFIG_SETTLE, Duration::from_millis(50));
        let a = repo_table("a", "[\"HEAD\"]");
        let b = repo_table("b", "[\"HEAD\"]");
        let c = repo_table("c", "[\"HEAD\"]");
        let whole = format!("{MINIMAL}{a}{b}");
        let (dir, follow, mut repos) = root_with("follow-settle", &whole);
        let path = dir.join(exo_config::FILE_NAME);

        // A file that changed and stays so is taken, after the pause.
        for (text, list) in [
            (format!("{whole}{c}"), vec!["a", "b", "c"]),
            (whole.clone(), vec!["a", "b"]),
        ] {
            std::fs::write(&path, text).unwrap();
            let started = std::time::Instant::now();
            let looked = follow.refresh(&mut repos);
            let took = started.elapsed();
            assert!(took >= CONFIG_SETTLE, "{took:?}");
            assert!(looked.current && !looked.changes.is_empty(), "{looked:?}");
            assert_eq!(ids(&repos), list);
        }

        // The editor: only `a` at first, and the whole file 5 ms later, put in place
        // by a rename, so that a read finds the one or the other. A machine that
        // holds the editor up for longer than the pause is tried again, ten times at
        // most; a try in which it held this thread up until the editor was done says
        // nothing and is not counted.
        let draft = dir.join("exograph.toml.editor");
        let (mut kept, mut tries) = (false, 0);
        for _ in 0..200 {
            if tries == 10 {
                break;
            }
            std::fs::write(&path, format!("{MINIMAL}{a}")).unwrap();
            let editor = {
                let (path, draft, whole) = (path.clone(), draft.clone(), whole.clone());
                std::thread::spawn(move || {
                    std::fs::write(&draft, whole).unwrap();
                    std::thread::sleep(Duration::from_millis(5));
                    std::fs::rename(&draft, &path).unwrap();
                })
            };
            let started = std::time::Instant::now();
            let looked = follow.refresh(&mut repos);
            let took = started.elapsed();
            editor.join().unwrap();
            let unchanged = looked.current && looked.changes.is_empty() && looked.refused.is_none();
            if took < CONFIG_SETTLE {
                // No pause, so the first read found the file in force: the editor
                // was done before the look began, and the try says nothing. (A look
                // that takes the beginning with no pause fails here.)
                assert!(unchanged, "{looked:?} after {took:?}");
                assert_eq!(ids(&repos), ["a", "b"]);
                continue;
            }
            tries += 1;
            if unchanged {
                assert_eq!(ids(&repos), ["a", "b"]);
                kept = true;
                break;
            }
            // The beginning was taken, or the look could not tell; the next look
            // takes the whole file.
            follow.refresh(&mut repos);
            assert_eq!(ids(&repos), ["a", "b"]);
        }
        assert!(
            kept,
            "a file that was being written was taken for the list in each of {tries} tries"
        );
        let _ = std::fs::remove_dir_all(&dir);
    }

    /// A server knows the text it started from: `Follow::new` reads the file for it.
    /// So an edit that is taken back to that text before the second read is the file
    /// in force again, at the first look as at any later one, and ends a refusal.
    /// (The reference's `refresh_repos`, which is handed the text.)
    #[test]
    fn a_server_knows_the_text_it_started_from() {
        struct Reads(Vec<Result<String>>);
        impl ConfigText for Reads {
            fn read(&mut self) -> Result<String> {
                self.0.pop().expect("no more reads")
            }
        }
        let a = repo_table("a", "[\"HEAD\"]");
        let b = repo_table("b", "[\"HEAD\"]");
        let started = format!("{MINIMAL}{a}");
        let edited = format!("{MINIMAL}{a}{b}");
        let (dir, follow, mut repos) = root_with("follow-text", &started);
        let in_force = Looked {
            changes: RepoChanges::default(),
            refused: None,
            current: true,
        };
        // The reads of one look, the last one first.
        let look = |reads: Vec<&str>, repos: &mut Vec<RepoConfig>| {
            let mut file = Reads(reads.iter().map(|text| Ok(text.to_string())).collect());
            let looked = follow.refresh_from(&mut file, repos, Duration::ZERO);
            assert!(file.0.is_empty(), "every read was made");
            looked
        };
        // The first look: an edit at the first read, the starting text at the second.
        assert_eq!(look(vec![&started, &edited], &mut repos), in_force);
        assert_eq!(ids(&repos), ["a"]);
        // The starting text itself is read once.
        assert_eq!(look(vec![&started], &mut repos), in_force);

        // A file that is no config is refused; the edit that is taken back ends that.
        let bad = format!("{started}[[repo\n");
        let refused = look(vec![&bad, &bad], &mut repos);
        assert!(refused.refused.is_some() && !refused.current, "{refused:?}");
        assert_eq!(look(vec![&started, &edited], &mut repos), in_force);

        // A server that starts to follow when the file lists other repositories than
        // it was handed knows no text, and takes that file as a change, at two reads.
        std::fs::write(dir.join(exo_config::FILE_NAME), &edited).unwrap();
        let handed = Config::parse(&started).unwrap();
        let follow = Follow::new(&dir, &handed);
        let mut repos = handed.repos.clone();
        let mut file = Reads(vec![Ok(edited.clone()), Ok(edited.clone())]);
        let looked = follow.refresh_from(&mut file, &mut repos, Duration::ZERO);
        assert!(file.0.is_empty());
        assert_eq!(looked.changes.changed, ["b"]);
        assert_eq!(ids(&repos), ["a", "b"]);
        // And one that cannot read the file knows none either: the next test.
        let _ = std::fs::remove_dir_all(&dir);
    }

    /// A server that could not read the file again when it started to follow (it is
    /// handed the parsed file, not its text) goes by the repositories at its first
    /// look: a file that lists the same ones is the one it started with, without the
    /// second read; one that lists others is a change like any other.
    #[test]
    fn the_first_look_knows_the_file_the_server_started_with() {
        struct Reads(Vec<Result<String>>);
        impl ConfigText for Reads {
            fn read(&mut self) -> Result<String> {
                self.0.pop().expect("no more reads")
            }
        }
        let a = repo_table("a", "[\"HEAD\"]");
        let started = Config::parse(&format!("{MINIMAL}{a}")).unwrap();
        // A root that is not there, in a directory of this test's own.
        let dir = crate::tests::temp_dir("follow-no-root");
        let absent = dir.join("not-there");
        let follow = Follow::new(&absent, &started);
        let mut repos = started.repos.clone();
        // Another pace, the same repositories: one read.
        let mut file = Reads(vec![Ok(format!("{MINIMAL}[fetch]\npoll_seconds = 7\n{a}"))]);
        let looked = follow.refresh_from(&mut file, &mut repos, Duration::ZERO);
        assert_eq!(
            looked,
            Looked {
                changes: RepoChanges::default(),
                refused: None,
                current: true
            }
        );
        assert!(file.0.is_empty());

        let follow = Follow::new(&absent, &started);
        let mut file = Reads(vec![Ok(MINIMAL.to_string()), Ok(MINIMAL.to_string())]);
        let looked = follow.refresh_from(&mut file, &mut repos, Duration::ZERO);
        assert_eq!(
            looked.changes,
            RepoChanges {
                changed: Vec::new(),
                removed: vec!["a".into()]
            }
        );
        assert!(file.0.is_empty() && repos.is_empty());
        assert!(!absent.exists());
        let _ = std::fs::remove_dir_all(&dir);
    }

    /// What the second read of a changed file finds decides.
    #[test]
    fn a_changed_file_counts_when_a_second_read_finds_the_same() {
        struct Reads(Vec<Result<String>>);
        impl ConfigText for Reads {
            fn read(&mut self) -> Result<String> {
                self.0.pop().expect("at most two reads")
            }
        }
        let new = format!("{MINIMAL}{}", repo_table("a", "[\"HEAD\"]"));
        let look = |second: Result<String>| {
            let mut followed = Followed {
                text: Some(MINIMAL.to_string()),
                repos: Vec::new(),
                refused: Some(Refused {
                    text: None,
                    why: "an earlier one".to_string(),
                }),
                current: true,
            };
            let mut reads = Reads(vec![second, Ok(new.clone())]);
            followed.look(&mut reads, &[], Duration::ZERO);
            assert!(reads.0.is_empty(), "both reads were made");
            let current = followed.current;
            (
                followed.repos.len(),
                followed.refused.map(|r| r.why),
                current,
            )
        };
        assert_eq!(look(Ok(new.clone())), (1, None, true));
        let still = Some("an earlier one".to_string());
        assert_eq!(
            look(Ok(format!("{new}# more"))),
            (0, still, false),
            "looked at later"
        );
        assert_eq!(look(Ok(MINIMAL.to_string())), (0, None, true), "put back");
        let (repos, why, current) = look(Err(Error::internal("the file went away".to_string())));
        assert_eq!((repos, current), (0, false));
        assert!(why.is_some_and(|why| why.contains("the file went away")));
    }

    #[test]
    fn a_config_error_is_told_on_one_line_without_the_file_s_text() {
        let e = Config::parse("schema = 2\norganisation = \"a|b\"\nsecret = = 1\n").unwrap_err();
        assert!(e.to_string().contains("secret"), "{e}");
        let line = one_line(&e.to_string());
        assert!(
            line.starts_with("config: exograph.toml: TOML parse error at line 3, column"),
            "{line}"
        );
        assert!(!line.contains('\n') && !line.contains("secret"), "{line}");
        assert_eq!(one_line(&"x".repeat(900)).len(), 500);
        let text =
            "schema = 2\norganisation = \"a\"\n[people.\"bad\\r\\u001b\\u2028\\u2029name\"]\n";
        let line = one_line(&Config::parse(text).unwrap_err().to_string());
        assert!(line.contains("[people.bad    name]"), "{line:?}");
    }
}
