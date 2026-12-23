//! Tests of `exograph repo`: the reference's unit tests of `add_repo` and `source`
//! (`src/store/edit.rs`), with git and the remotes played by fakes, so that Rattle
//! runs them too. `exograph/tests/repo_command.rs` runs the program with the system's
//! git.

use std::path::{Path, PathBuf};
use std::sync::Mutex;

use exo_config::{Config, RepoConfig};

use crate::args::{Command, parse_args};
use crate::clients::{NO_RUNNER, NoRunner, RunOutput, Runner};
use crate::init::{OpenRoot, open_root};
use crate::repo::{ADDED, Added, NO_REMOTES, add_repo, remove_repo, repo_json};
use crate::run::{EXIT_FAILED, EXIT_OK, EXIT_USAGE, Failure, Platform, run_main};
use crate::serve::NoSignals;
use crate::tests::{new_root, temp_dir};
use crate::tools::{NoTools, RemoteRefs, ToolSource};

// ---------------------------------------------------------------------------
// The fakes
// ---------------------------------------------------------------------------

/// git, as far as `repo add` asks it: which directories are repositories, what the
/// checkout's configuration lists, where a fetch would be sent, and the branch.
#[derive(Default)]
struct FakeGit {
    repositories: Vec<PathBuf>,
    /// What `git config --list -z` prints: `key\nvalue\0` for each entry.
    config: Vec<u8>,
    /// `url.<to>.insteadOf = <from>` of the checkout, as (from, to).
    rewrites_here: Vec<(String, String)>,
    /// The same of the user's own configuration.
    rewrites_user: Vec<(String, String)>,
    branch: String,
    /// What `git ls-remote --get-url` fails with, when it is to fail.
    get_url_fails: Option<String>,
    /// Every command, as `<dir or -> <args joined by spaces>`.
    ran: Vec<String>,
}

impl FakeGit {
    fn with_repository(dir: &Path) -> FakeGit {
        FakeGit {
            repositories: vec![dir.to_path_buf()],
            branch: "main".to_string(),
            ..FakeGit::default()
        }
    }

    fn origin(mut self, url: &str) -> FakeGit {
        self.config
            .extend_from_slice(format!("remote.origin.url\n{url}\0").as_bytes());
        self
    }

    fn on(mut self, branch: &str) -> FakeGit {
        self.branch = branch.to_string();
        self
    }
}

fn rewritten(url: &str, rules: &[(String, String)]) -> Option<String> {
    for (from, to) in rules {
        if let Some(rest) = url.strip_prefix(from.as_str()) {
            return Some(format!("{to}{rest}"));
        }
    }
    None
}

impl Runner for FakeGit {
    fn run(&mut self, _program: &Path, _args: &[std::ffi::OsString]) -> Result<RunOutput, String> {
        Err(NO_RUNNER.to_string())
    }

    fn git(&mut self, dir: Option<&Path>, args: &[&str]) -> Result<Vec<u8>, String> {
        let place = match dir {
            Some(dir) => dir.display().to_string(),
            None => "-".to_string(),
        };
        self.ran.push(format!("{place} {}", args.join(" ")));
        match args {
            ["rev-parse", "--git-dir"] => {
                let known = match dir {
                    Some(dir) => self.repositories.iter().any(|known| known == dir),
                    None => false,
                };
                if known {
                    Ok(b".git\n".to_vec())
                } else {
                    Err("git rev-parse failed (exit status: 128): fatal: not a git repository (or any of the parent directories): .git".to_string())
                }
            }
            ["config", "--list", "-z"] => Ok(self.config.clone()),
            ["ls-remote", "--get-url", "--", origin] => {
                if let Some(why) = &self.get_url_fails {
                    return Err(why.clone());
                }
                let here = if dir.is_some() {
                    rewritten(origin, &self.rewrites_here)
                } else {
                    None
                };
                let sent = match here {
                    Some(sent) => sent,
                    None => match rewritten(origin, &self.rewrites_user) {
                        Some(sent) => sent,
                        None => origin.to_string(),
                    },
                };
                Ok(format!("{sent}\n").into_bytes())
            }
            ["branch", "--show-current"] => Ok(format!("{}\n", self.branch).into_bytes()),
            _ => Err(format!("git {} was not expected", args.join(" "))),
        }
    }
}

/// The remotes that answer, each with its refs in full and the branch its `HEAD`
/// names. Any other URL does not answer.
#[derive(Default)]
struct FakeRemotes {
    remotes: Vec<(String, Vec<String>, Option<String>)>,
    /// What was asked: the URL and the names.
    asked: Mutex<Vec<(String, Vec<String>)>>,
}

impl FakeRemotes {
    fn with(url: &str, refs: &[&str], default: Option<&str>) -> FakeRemotes {
        let mut full = Vec::new();
        for name in refs {
            full.push(name.to_string());
        }
        FakeRemotes {
            remotes: vec![(url.to_string(), full, default.map(str::to_string))],
            asked: Mutex::new(Vec::new()),
        }
    }

    fn asked(&self) -> Vec<(String, Vec<String>)> {
        self.asked.lock().unwrap().clone()
    }
}

/// What this program's own remote says of one that does not answer, with the system's
/// git (`exograph/tests/repo_command.rs` has it from the program).
const NO_ANSWER: &str = "git: git ls-remote failed (exit status: 128): Git reported an error (check the repository, network and mirror)";

impl ToolSource for FakeRemotes {
    type Set = NoTools;

    fn open(&self, _root_dir: &Path, _config: &Config) -> NoTools {
        NoTools
    }

    fn remote_refs(&self, url: &str, names: &[&str]) -> Option<Result<RemoteRefs, String>> {
        let mut wanted = Vec::new();
        for name in names {
            wanted.push(name.to_string());
        }
        self.asked.lock().unwrap().push((url.to_string(), wanted));
        for (known, refs, default) in &self.remotes {
            if known == url {
                let mut has = Vec::new();
                for name in names {
                    let mut found = false;
                    for full in refs {
                        if full == name
                            || full.strip_prefix("refs/heads/") == Some(name)
                            || full.strip_prefix("refs/tags/") == Some(name)
                        {
                            found = true;
                        }
                    }
                    has.push(found);
                }
                return Some(Ok(RemoteRefs {
                    has,
                    default_branch: default.clone(),
                }));
            }
        }
        Some(Err(NO_ANSWER.to_string()))
    }
}

/// A root made by `init`, a directory beside it to work in, and in that a directory
/// `code` that looks like a checkout (`repo_url` wants a `.git`).
struct Place {
    root: OpenRoot,
    cwd: PathBuf,
    code: PathBuf,
}

fn place() -> Place {
    let root_dir = new_root(&[]);
    let cwd = temp_dir("repo");
    let code = cwd.join("code");
    std::fs::create_dir_all(code.join(".git")).unwrap();
    Place {
        root: open_root(&root_dir).unwrap(),
        cwd,
        code,
    }
}

impl Place {
    fn text(&self) -> String {
        std::fs::read_to_string(self.root.config_path()).unwrap()
    }

    fn repos(&self) -> Vec<RepoConfig> {
        Config::load(&self.root.dir).unwrap().repos
    }

    fn add<S: ToolSource, R: Runner>(
        &self,
        value: &str,
        refs: &[&str],
        id: Option<&str>,
        tools: &S,
        git: &mut R,
    ) -> Result<Added, Failure> {
        let mut named = Vec::new();
        for name in refs {
            named.push(name.to_string());
        }
        add_repo(&self.root, value, &named, id, &self.cwd, tools, git)
    }
}

/// The code and the message of a command that failed.
fn failed<T: std::fmt::Debug>(result: Result<T, Failure>) -> (String, String) {
    match result {
        Err(Failure::Command(e)) => (e.code, e.message),
        other => panic!("{other:?}"),
    }
}

fn text(path: &Path) -> &str {
    path.to_str().unwrap()
}

// ---------------------------------------------------------------------------
// The arguments
// ---------------------------------------------------------------------------

fn parse(args: &[&str], default_root: Option<&str>) -> Result<Command, String> {
    let mut owned = Vec::new();
    for arg in args {
        owned.push(arg.to_string());
    }
    parse_args(&owned, default_root.map(PathBuf::from))
}

#[test]
fn the_arguments_parse_as_the_reference_parses_them() {
    assert_eq!(
        parse(
            &[
                "repo",
                "add",
                ".",
                "--ref",
                "HEAD",
                "--ref=dev",
                "--id",
                "a/b",
                "--root",
                "/r"
            ],
            None
        ),
        Ok(Command::RepoAdd {
            root: "/r".into(),
            source: ".".into(),
            refs: vec!["HEAD".into(), "dev".into()],
            id: Some("a/b".into()),
        })
    );
    assert_eq!(
        parse(
            &["repo", "add", "--id=a/b", "https://h.test/x?y"],
            Some("/d")
        ),
        Ok(Command::RepoAdd {
            root: "/d".into(),
            source: "https://h.test/x?y".into(),
            refs: vec![],
            id: Some("a/b".into())
        })
    );
    assert_eq!(
        parse(&["repo", "remove", "a/b"], Some("/d")),
        Ok(Command::RepoRemove {
            root: "/d".into(),
            id: "a/b".into()
        })
    );
    // After `--`, what starts with a dash is the id.
    assert_eq!(
        parse(&["repo", "remove", "--", "-a/b"], Some("/d")),
        Ok(Command::RepoRemove {
            root: "/d".into(),
            id: "-a/b".into()
        })
    );
    assert_eq!(
        parse(&["repo", "list"], Some("/d")),
        Ok(Command::RepoList { root: "/d".into() })
    );
    assert_eq!(parse(&["repo", "--help"], None), Ok(Command::Help));
    assert_eq!(parse(&["repo", "-h"], None), Ok(Command::Help));
    assert_eq!(parse(&["repo", "add", "-h"], None), Ok(Command::Help));
    for bad in [
        &["repo"][..],
        &["repo", "rename"],
        &["repo", "add", "--root", "/r"],
        &["repo", "add", "a", "b", "--root", "/r"],
        &["repo", "remove", "--root", "/r"],
        &["repo", "remove", "a", "--ref", "x", "--root", "/r"],
        &["repo", "list", "a", "--root", "/r"],
        &["sync", "--ref", "x", "--root", "/r"],
        &["repo", "list", "--id", "x", "--root", "/r"],
        &["init", "--id", "x", "--root", "/r"],
        &["repo", "add", "a"],
    ] {
        assert!(parse(bad, None).is_err(), "{bad:?}");
    }
    assert_eq!(
        parse(&["repo", "list"], None),
        Err("`repo list` needs --root <dir>: no home directory was found, and EXOGRAPH_ROOT is not set".to_string())
    );
}

// ---------------------------------------------------------------------------
// add_repo
// ---------------------------------------------------------------------------

#[test]
fn a_local_repository_is_added_and_removed_and_the_rest_stays() {
    let place = place();
    let before = place.text();
    let code = text(&place.code).to_string();
    let mut git = FakeGit::with_repository(&place.code);
    // The local repository answers for itself: it has a HEAD and a branch.
    let remotes = FakeRemotes::with(&code, &["HEAD", "refs/heads/main"], Some("refs/heads/main"));
    let added = place.add("code", &[], None, &remotes, &mut git).unwrap();
    assert_eq!(added.repo.url, code);
    assert_eq!(added.repo.refs, ["HEAD"]);
    assert_eq!(
        added.notes,
        [format!(
            "tracking the local repository itself, {code}, because it has no remote called origin; commits are indexed without a push"
        )]
    );
    let after = place.text();
    assert_eq!(
        after,
        format!("{before}\n[[repo]]\nurl  = \"{code}\"\nrefs = [\"HEAD\"]\n")
    );
    assert_eq!(place.repos(), std::slice::from_ref(&added.repo));
    // git was asked whether it is a repository, and for its configuration.
    assert_eq!(
        git.ran,
        [
            format!("{code} rev-parse --git-dir"),
            format!("{code} config --list -z")
        ]
    );
    assert_eq!(remotes.asked(), [(code.clone(), vec!["HEAD".to_string()])]);

    // The id is taken, whatever the path is written like; the root was opened before.
    let (code_, said) = failed(place.add("./code/", &[], None, &remotes, &mut git));
    assert_eq!(code_, "refused");
    assert!(said.contains("--id"), "{said}");
    assert_eq!(place.text(), after);

    // Another id and other refs. One of them does not exist, and that is said.
    let second = place
        .add(
            "code",
            &["HEAD", "nope"],
            Some("acme/code"),
            &remotes,
            &mut git,
        )
        .unwrap();
    assert_eq!(second.repo.refs, ["HEAD", "nope"]);
    assert_eq!(
        second.notes.last().unwrap(),
        &format!("{code} has no ref nope now")
    );
    assert_eq!(second.notes.len(), 2);
    assert_eq!(place.repos().len(), 2);

    assert_eq!(
        remove_repo(&place.root, &added.repo.id).unwrap(),
        added.repo
    );
    assert_eq!(remove_repo(&place.root, "acme/code").unwrap(), second.repo);
    assert_eq!(place.text().trim_end(), before.trim_end());
    let (code_, said) = failed(remove_repo(&place.root, "acme/code"));
    assert_eq!(code_, "not_found");
    assert_eq!(
        said,
        "no such repository: acme/code; exograph.toml has none"
    );
}

#[test]
fn the_origin_of_a_checkout_is_tracked_only_when_it_answers() {
    let place = place();
    let code = text(&place.code).to_string();
    for (origin, why) in [
        (
            "../elsewhere",
            "because its origin is a local directory too;",
        ),
        (
            "file:///srv/elsewhere.git",
            "because its origin is a local directory too;",
        ),
        // Nothing answers there.
        (
            "http://user:s3cret@127.0.0.1:1/a/b.git",
            "because its origin http://127.0.0.1:1/a/b.git does not answer (git: git ls-remote failed (exit status: 128): Git reported an error (check the repository, network and mirror));",
        ),
    ] {
        let mut git = FakeGit::with_repository(&place.code).origin(origin);
        let remotes = FakeRemotes::default();
        let added = place
            .add("code", &[], Some("a/b"), &remotes, &mut git)
            .unwrap();
        assert_eq!(added.repo.url, code);
        assert_eq!(added.repo.refs, ["HEAD"]);
        assert_eq!(
            added.notes[0],
            format!(
                "tracking the local repository itself, {code}, {why} commits are indexed without a push"
            )
        );
        assert!(
            !format!("{:?}", added.notes).contains("s3cret"),
            "{:?}",
            added.notes
        );
        assert!(!place.text().contains("s3cret"));
        remove_repo(&place.root, "a/b").unwrap();
    }
    // An origin with a query is refused, as a URL with one is.
    let mut git = FakeGit::with_repository(&place.code).origin("https://h.test/a.git?token=s3cret");
    let (code_, said) =
        failed(place.add("code", &[], Some("a/b"), &FakeRemotes::default(), &mut git));
    assert_eq!(code_, "refused");
    assert!(
        said.starts_with("the URL has a query") && !said.contains("s3cret"),
        "{said}"
    );
    // An origin that is set to nothing is none.
    let mut git = FakeGit::with_repository(&place.code)
        .origin("  ")
        .origin("https://h.test/second.git");
    let added = place
        .add("code", &[], Some("a/b"), &FakeRemotes::default(), &mut git)
        .unwrap();
    assert!(
        added.notes[0].contains("because it has no remote called origin;"),
        "{:?}",
        added.notes
    );
}

#[test]
fn a_checkout_is_tracked_at_its_origin_with_the_branch_it_is_on() {
    let place = place();
    let code = text(&place.code).to_string();
    let origin = "https://h.test/acme/pay.git";
    let refs = [
        "HEAD",
        "refs/heads/main",
        "refs/heads/feature",
        "refs/tags/local",
    ];
    let remotes = FakeRemotes::with(origin, &refs, Some("refs/heads/main"));
    let tracking = format!(
        "tracking {origin}, the origin of {code}: what is pushed there is indexed. To index the local repository instead, unpushed commits included, add file://{code}"
    );
    // The password is not written down, nor is the user name.
    let written = "https://someone:t0ken@h.test/acme/pay.git";
    for (branch, refs, notes) in [
        ("main", vec!["HEAD"], vec![tracking.clone()]),
        // No branch is checked out.
        ("", vec!["HEAD"], vec![tracking.clone()]),
        (
            "local",
            vec!["HEAD"],
            vec![
                tracking.clone(),
                "the branch you are on, local, is not on the origin, so it is not indexed"
                    .to_string(),
            ],
        ),
        (
            "feature",
            vec!["HEAD", "feature"],
            vec![
                tracking.clone(),
                "tracking the branch you are on, feature, beside the default branch".to_string(),
            ],
        ),
    ] {
        let mut git = FakeGit::with_repository(&place.code)
            .origin(written)
            .on(branch);
        let before = remotes.asked().len();
        let added = place.add("code", &[], None, &remotes, &mut git).unwrap();
        assert_eq!(added.repo.id, "h.test/acme/pay", "{branch}");
        assert_eq!(added.repo.url, origin, "{branch}");
        assert_eq!(added.repo.refs, refs, "{branch}");
        assert_eq!(added.notes, notes, "{branch}");
        assert!(!place.text().contains("t0ken") && !place.text().contains("someone"));
        // The origin answered for the default refs, so it is not asked again.
        let asked = remotes.asked();
        assert_eq!(asked.len(), before + 1, "{branch}");
        let mut names = vec!["HEAD".to_string()];
        if !branch.is_empty() {
            names.push(format!("refs/heads/{branch}"));
        }
        assert_eq!(asked[before], (origin.to_string(), names), "{branch}");
        // Where git would send the fetch was asked in the checkout and outside it.
        assert_eq!(
            git.ran,
            [
                format!("{code} rev-parse --git-dir"),
                format!("{code} config --list -z"),
                format!("{code} ls-remote --get-url -- {written}"),
                format!("- ls-remote --get-url -- {written}"),
                format!("{code} branch --show-current"),
            ],
            "{branch}"
        );
        remove_repo(&place.root, "h.test/acme/pay").unwrap();
    }

    // Refs that are named are the ones spoken of, and the origin is asked about them.
    let mut git = FakeGit::with_repository(&place.code)
        .origin(origin)
        .on("feature");
    let before = remotes.asked().len();
    let added = place
        .add("code", &["feature", "v9"], None, &remotes, &mut git)
        .unwrap();
    assert_eq!(added.repo.refs, ["feature", "v9"]);
    assert_eq!(
        added.notes,
        [tracking.clone(), format!("{origin} has no ref v9 now")]
    );
    let asked = remotes.asked();
    assert_eq!(asked.len(), before + 2);
    assert_eq!(
        asked[before + 1],
        (
            origin.to_string(),
            vec!["feature".to_string(), "v9".to_string()]
        )
    );
    remove_repo(&place.root, "h.test/acme/pay").unwrap();

    // An origin without a HEAD that says where it is has answered all the same, and
    // then nothing has answered for the default refs: it is asked about HEAD.
    let unborn = FakeRemotes::with(origin, &[], None);
    let mut git = FakeGit::with_repository(&place.code).origin(origin);
    let added = place.add("code", &[], None, &unborn, &mut git).unwrap();
    assert_eq!(
        added.notes,
        [
            tracking,
            "the branch you are on, main, is not on the origin, so it is not indexed".to_string(),
            format!("{origin} has no ref HEAD now"),
        ]
    );
    assert_eq!(unborn.asked().len(), 2);
}

/// git fetches from the first URL of a remote, and its configuration may send the
/// fetch elsewhere.
#[test]
fn the_origin_is_the_one_git_fetches_from() {
    let place = place();
    let first = "http://127.0.0.1:1/first/x.git";
    let mut git = FakeGit::with_repository(&place.code)
        .origin(first)
        .origin("http://127.0.0.1:1/second/x.git");
    let added = place
        .add("code", &[], Some("a/1"), &FakeRemotes::default(), &mut git)
        .unwrap();
    assert!(
        added.notes[0].contains("its origin http://127.0.0.1:1/first/x.git does not answer"),
        "{:?}",
        added.notes
    );

    // The checkout's own rewriting is followed.
    let mut git = FakeGit::with_repository(&place.code).origin(first);
    git.rewrites_here.push((
        "http://127.0.0.1:1/first/".to_string(),
        "http://127.0.0.1:1/fork/".to_string(),
    ));
    let added = place
        .add("code", &[], Some("a/2"), &FakeRemotes::default(), &mut git)
        .unwrap();
    assert!(
        added.notes[0].contains("its origin http://127.0.0.1:1/fork/x.git does not answer"),
        "{:?}",
        added.notes
    );

    // The user's own is not: it does for the indexer what it does here, so the URL
    // is kept as written.
    let mut git = FakeGit::with_repository(&place.code).origin(first);
    git.rewrites_user.push((
        "http://127.0.0.1:1/first/".to_string(),
        "http://127.0.0.1:1/mirror/".to_string(),
    ));
    let added = place
        .add("code", &[], Some("a/3"), &FakeRemotes::default(), &mut git)
        .unwrap();
    assert!(
        added.notes[0].contains("its origin http://127.0.0.1:1/first/x.git does not answer"),
        "{:?}",
        added.notes
    );

    // Unless the URL would pass for a path without it. The user's configuration is
    // then not asked about it at all.
    let mut git = FakeGit::with_repository(&place.code).origin("acme/x.git");
    git.rewrites_user
        .push(("acme/".to_string(), "http://127.0.0.1:1/acme/".to_string()));
    let added = place
        .add("code", &[], Some("a/4"), &FakeRemotes::default(), &mut git)
        .unwrap();
    assert!(
        added.notes[0].contains("its origin http://127.0.0.1:1/acme/x.git does not answer"),
        "{:?}",
        added.notes
    );
    assert!(
        !git.ran.iter().any(|ran| ran.starts_with("- ")),
        "{:?}",
        git.ran
    );
}

/// git is given the origin as the checkout has it, before a password or a query in it
/// is refused or taken away. When that command fails, what is printed is `git: ` and
/// the runner's own words (`Runner::git` names a command by its first argument only),
/// and this command adds nothing of the origin to them.
#[test]
fn a_git_that_fails_on_the_origin_is_not_told_with_the_origin() {
    let place = place();
    let before = place.text();
    let why =
        "git ls-remote failed (exit status: 128): fatal: bad config line 1 in file .git/config";
    for origin in [
        "https://someone:t0ken@example.test/acme/pay.git",
        "https://example.test/acme/pay.git?token=s3cret",
    ] {
        let mut git = FakeGit::with_repository(&place.code).origin(origin);
        git.get_url_fails = Some(why.to_string());
        let remotes = FakeRemotes::with("https://example.test/acme/pay.git", &[], None);
        let (code, message) = failed(place.add("code", &[], None, &remotes, &mut git));
        assert_eq!(
            (code.as_str(), message),
            ("internal", format!("git: {why}"))
        );
        assert_eq!(place.text(), before);
        assert!(remotes.asked().is_empty());
        // It failed at the first question about the origin.
        let last = git.ran.last().unwrap();
        assert!(
            last.ends_with(&format!(" ls-remote --get-url -- {origin}")),
            "{last}"
        );
    }
}

#[test]
fn a_url_is_added_as_given_unless_it_holds_a_password() {
    let place = place();
    let mut git = FakeGit::default();
    let remotes = FakeRemotes::default();
    let url = "http://127.0.0.1:1/a/b.git";
    let added = place.add(url, &[], None, &remotes, &mut git).unwrap();
    assert_eq!(
        (added.repo.id.as_str(), added.repo.url.as_str()),
        ("127.0.0.1/a/b", url)
    );
    assert_eq!(
        added.notes,
        [format!(
            "{url} does not answer now, so nothing is indexed until it does: {NO_ANSWER}"
        )]
    );
    let token = "http://t0ken@127.0.0.1:1/a/c.git";
    let added = place.add(token, &[], None, &remotes, &mut git).unwrap();
    assert_eq!(added.repo.url, "http://127.0.0.1:1/a/c.git");
    assert_eq!(
        added.notes[0],
        "left the user name out of the URL, as it may be a token: http://127.0.0.1:1/a/c.git; git's credential helper supplies it"
    );
    assert!(!place.text().contains("t0ken"));
    let query = "https://127.0.0.1:1/a/d.git?token=s3cret";
    let (code, said) = failed(place.add(query, &[], None, &remotes, &mut git));
    assert!(code == "refused" && !said.contains("s3cret"), "{said}");
    let (code, said) =
        failed(place.add("https://a:b@example.test/x", &[], None, &remotes, &mut git));
    assert_eq!(code, "refused");
    assert_eq!(
        said,
        "the URL holds a password, which exograph.toml would keep in plain text; give the URL without it and let git's credential helper supply it"
    );
    // ssh needs its user name, and nothing answers for it here.
    let added = place
        .add("ssh://git@h.test/a/e.git", &[], None, &remotes, &mut git)
        .unwrap();
    assert_eq!(added.repo.url, "ssh://git@h.test/a/e.git");
    // git was not asked about anything: none of these is a directory of this machine.
    assert!(git.ran.is_empty(), "{:?}", git.ran);
    assert_eq!(place.repos().len(), 3);

    // A remote that answers and has the default branch: nothing to say.
    let answers = FakeRemotes::with(
        "https://h.test/a/f.git",
        &["HEAD", "refs/heads/main"],
        Some("refs/heads/main"),
    );
    let added = place
        .add("https://h.test/a/f.git", &[], None, &answers, &mut git)
        .unwrap();
    assert_eq!(added.notes, Vec::<String>::new());
    assert_eq!(
        answers.asked(),
        [(
            "https://h.test/a/f.git".to_string(),
            vec!["HEAD".to_string()]
        )]
    );
}

/// What is said is about the refs that were chosen.
#[test]
fn named_refs_are_the_ones_spoken_of() {
    let place = place();
    let bare = place.cwd.join("100%/bare.git");
    std::fs::create_dir_all(&bare).unwrap();
    std::fs::write(bare.join("HEAD"), "ref: refs/heads/main\n").unwrap();
    let url = format!("file://{}", bare.display());
    let mut git = FakeGit::with_repository(&bare);
    let remotes = FakeRemotes::with(
        &url,
        &["HEAD", "refs/heads/main", "refs/heads/release"],
        Some("refs/heads/main"),
    );
    let added = place
        .add(&url, &["release"], Some("a/b"), &remotes, &mut git)
        .unwrap();
    assert_eq!(added.repo.refs, ["release"]);
    assert_eq!(added.repo.url, url);
    assert_eq!(added.notes, Vec::<String>::new());
    remove_repo(&place.root, "a/b").unwrap();
    place
        .add(&url, &["release"], Some("a/b"), &remotes, &mut git)
        .unwrap();

    let (code, said) = failed(place.add(&url, &["dev", "dev"], Some("a/c"), &remotes, &mut git));
    assert_eq!(
        (code.as_str(), said.as_str()),
        ("invalid_argument", "ref: dev is given twice")
    );
    let (_, said) = failed(place.add(&url, &["a", "b", "a"], Some("a/c"), &remotes, &mut git));
    assert_eq!(said, "ref: a is given twice");
    // An id that cannot be one, and a URL that gives none.
    let (_, said) = failed(place.add(&url, &[], Some("../x"), &remotes, &mut git));
    assert_eq!(
        said,
        "config: repository id \"../x\" is not usable: it has an empty, '.' or '..' segment"
    );
    let (_, said) = failed(place.add("https://h.test/", &[], None, &remotes, &mut git));
    assert_eq!(
        said,
        "config: cannot derive a repository id from its url: it has no path"
    );
}

#[test]
fn a_vault_is_not_code() {
    let place = place();
    let before = place.text();
    let vault = place.root.dir.join("vaults/org");
    std::fs::create_dir_all(vault.join(".git")).unwrap();
    let mut git = FakeGit::with_repository(&vault);
    let remotes = FakeRemotes::default();
    for value in [
        text(&vault).to_string(),
        format!("file://{}", vault.display()),
    ] {
        let (code, said) = failed(place.add(&value, &[], None, &remotes, &mut git));
        assert_eq!(code, "refused", "{value}");
        assert_eq!(
            said,
            format!(
                "{} is inside the root itself, which is not code to index",
                vault.display()
            )
        );
    }
    // Nor is it by a name that only git resolves, or a directory that is not there yet.
    let encoded = format!("file://{}", vault.display()).replace("/org", "%2Forg");
    let missing = format!("file://{}/no", vault.display());
    let plain = format!("file://{}", place.cwd.display());
    // A directory with an empty `.git` is one git does not take for a repository.
    let hollow = place.cwd.join("hollow");
    std::fs::create_dir_all(hollow.join(".git")).unwrap();
    let hollow_url = format!("file://{}", hollow.display());
    for value in [
        encoded,
        missing,
        plain,
        hollow_url,
        text(&hollow).to_string(),
    ] {
        assert!(
            place.add(&value, &[], None, &remotes, &mut git).is_err(),
            "{value}"
        );
    }
    let (code, said) = failed(place.add(text(&hollow), &[], None, &remotes, &mut git));
    assert_eq!(code, "internal");
    assert_eq!(
        said,
        "git: git rev-parse failed (exit status: 128): fatal: not a git repository (or any of the parent directories): .git"
    );
    assert_eq!(place.text(), before);
}

/// A build that starts no program and asks no remote still adds a URL, and says what
/// it could not look at.
#[test]
fn a_build_without_git_adds_a_url_and_refuses_a_directory() {
    let place = place();
    let added = place
        .add("https://h.test/a/b.git", &[], None, &NoTools, &mut NoRunner)
        .unwrap();
    assert_eq!(
        added.notes,
        [format!(
            "https://h.test/a/b.git does not answer now, so nothing is indexed until it does: {NO_REMOTES}"
        )]
    );
    let (code, said) = failed(place.add("code", &[], None, &NoTools, &mut NoRunner));
    assert_eq!(
        (code.as_str(), said),
        ("internal", format!("git: {NO_RUNNER}"))
    );
    assert_eq!(place.repos().len(), 1);
}

// ---------------------------------------------------------------------------
// The commands
// ---------------------------------------------------------------------------

struct Ran {
    code: u8,
    out: String,
    err: String,
}

fn run<S: ToolSource, R: Runner>(args: &[&str], tools: S, runner: R) -> Ran {
    let mut owned = Vec::new();
    for arg in args {
        owned.push(std::ffi::OsString::from(arg));
    }
    let mut out = Vec::new();
    let mut err = Vec::new();
    let platform = Platform {
        tools,
        runner,
        shutdown: NoSignals,
    };
    let code = run_main(owned, None, platform, &b""[..], &mut out, &mut err);
    Ran {
        code,
        out: String::from_utf8(out).unwrap(),
        err: String::from_utf8(err).unwrap(),
    }
}

#[test]
fn the_commands_print_the_entry_and_what_to_know() {
    let place = place();
    let root = text(&place.root.dir).to_string();
    let listed = run(&["repo", "list", "--root", &root], NoTools, NoRunner);
    assert_eq!(
        (listed.code, listed.out.as_str(), listed.err.as_str()),
        (EXIT_OK, "{\n  \"repos\": []\n}\n", "")
    );

    let url = "https://h.test/acme/pay.git";
    let remotes = || FakeRemotes::with(url, &["HEAD", "refs/heads/main"], Some("refs/heads/main"));
    let added = run(
        &[
            "repo", "add", "--root", &root, url, "--ref", "main", "--ref=v9",
        ],
        remotes(),
        FakeGit::default(),
    );
    let entry = "{\n  \"id\": \"h.test/acme/pay\",\n  \"refs\": [\n    \"main\",\n    \"v9\"\n  ],\n  \"url\": \"https://h.test/acme/pay.git\"\n}\n";
    assert_eq!(added.code, EXIT_OK, "{}", added.err);
    assert_eq!(added.out, entry);
    assert_eq!(
        added.err,
        format!("exograph: {url} has no ref v9 now\nexograph: {ADDED}\n")
    );
    assert!(place.text().ends_with(
        "\n[[repo]]\nurl  = \"https://h.test/acme/pay.git\"\nrefs = [\"main\", \"v9\"]\n"
    ));

    let again = run(
        &["repo", "add", "--root", &root, url],
        remotes(),
        FakeGit::default(),
    );
    assert_eq!((again.code, again.out.as_str()), (EXIT_FAILED, ""));
    assert_eq!(
        again.err,
        "exograph: repository h.test/acme/pay is configured already, from https://h.test/acme/pay.git with refs main, v9; to change it, edit exograph.toml, and to keep both give this one another id with --id\n"
    );

    let listed = run(&["repo", "list", "--root", &root], NoTools, NoRunner);
    assert_eq!(listed.code, EXIT_OK);
    let indented = entry.trim_end().replace('\n', "\n    ");
    assert_eq!(
        listed.out,
        format!("{{\n  \"repos\": [\n    {indented}\n  ]\n}}\n")
    );

    let removed = run(
        &["repo", "remove", "--root", &root, "h.test/acme/pay"],
        NoTools,
        NoRunner,
    );
    assert_eq!(
        (removed.code, removed.out.as_str(), removed.err.as_str()),
        (EXIT_OK, entry, "")
    );
    let gone = run(
        &["repo", "remove", "--root", &root, "h.test/acme/pay"],
        NoTools,
        NoRunner,
    );
    assert_eq!(gone.code, EXIT_FAILED);
    assert_eq!(
        gone.err,
        "exograph: no such repository: h.test/acme/pay; exograph.toml has none\n"
    );

    // A directory that is no root.
    let nowhere = place.cwd.join("nowhere");
    for args in [
        &["repo", "list"][..],
        &["repo", "add", url],
        &["repo", "remove", "a/b"],
    ] {
        let mut args = args.to_vec();
        args.push("--root");
        args.push(text(&nowhere));
        let ran = run(&args, NoTools, NoRunner);
        assert_eq!(ran.code, EXIT_FAILED, "{args:?}");
        assert!(ran.err.contains("has no exograph.toml"), "{}", ran.err);
    }
    // And a command line that cannot be read.
    for (args, said) in [
        (&["repo"][..], "`repo` needs add, remove or list"),
        (&["repo", "rename"], "unknown repo command \"rename\""),
        (
            &["repo", "add", "--root", "/r"],
            "`repo add` needs a clone URL or a path, such as `.`",
        ),
        (
            &["repo", "add", "a", "b", "--root", "/r"],
            "unexpected argument \"b\"",
        ),
        (
            &["repo", "remove", "--root", "/r"],
            "`repo remove` needs the repository's id",
        ),
        (
            &["repo", "remove", "a", "--ref", "x", "--root", "/r"],
            "--ref does not apply to `repo-remove`",
        ),
        (
            &["repo", "list", "a", "--root", "/r"],
            "unexpected argument \"a\"",
        ),
        (
            &["repo", "list", "--id", "a", "--root", "/r"],
            "--id does not apply to `repo-list`",
        ),
        (
            &["sync", "--ref", "x", "--root", "/r"],
            "--ref does not apply to `sync`",
        ),
        (
            &["repo", "add", "-x", "--root", "/r"],
            "unknown option \"-x\"",
        ),
        (&["repo", "add", "--ref"], "--ref needs a value"),
    ] {
        let ran = run(args, NoTools, NoRunner);
        assert_eq!(ran.code, EXIT_USAGE, "{args:?}");
        assert!(
            ran.err.starts_with(&format!("exograph: {said}\n\n")),
            "{args:?}: {}",
            ran.err
        );
    }
    let help = run(&["repo", "--help"], NoTools, NoRunner);
    assert_eq!((help.code, help.out.as_str()), (EXIT_OK, crate::USAGE));
    assert!(crate::USAGE.contains(
        "\n  exograph repo add [--root <dir>] <url or path> [--ref <ref>]... [--id <id>]\n"
    ));
    assert!(crate::USAGE.contains("\n  exograph repo remove [--root <dir>] <id>\n"));
    assert!(crate::USAGE.contains("\n  exograph repo list [--root <dir>]\n"));
}

/// What may be a token in an entry written by hand is not in anything `repo` prints,
/// and the entry can be removed by the id as it is printed.
#[test]
fn a_query_in_a_configured_url_is_not_printed() {
    let place = place();
    let root = text(&place.root.dir).to_string();
    let path = place.root.config_path();
    let mut written = place.text();
    written.push_str("\n[[repo]]\nurl = \"https://example.test/a.git?token=s3cret\"\n");
    std::fs::write(&path, &written).unwrap();
    let said = |args: &[&str], code: u8| {
        let mut args = args.to_vec();
        args.push("--root");
        args.push(&root);
        let ran = run(&args, NoTools, NoRunner);
        let said = format!("{}{}", ran.out, ran.err);
        assert_eq!(ran.code, code, "{args:?}: {said}");
        assert!(!said.contains("s3cret"), "{args:?}: {said}");
        said
    };
    let listed = said(&["repo", "list"], EXIT_OK);
    assert_eq!(
        listed,
        "{\n  \"repos\": [\n    {\n      \"id\": \"example.test/a.git?...\",\n      \"refs\": [\n        \"HEAD\"\n      ],\n      \"url\": \"https://example.test/a.git?...\"\n    }\n  ]\n}\n"
    );
    let missing = said(&["repo", "remove", "no/such"], EXIT_FAILED);
    assert_eq!(
        missing,
        "exograph: no such repository: no/such; exograph.toml has example.test/a.git?...\n"
    );
    // The same id again is refused without its query, whoever gives it.
    let twice = said(
        &[
            "repo",
            "add",
            "https://h.test/x",
            "--id",
            "example.test/a.git?token=s3cret",
        ],
        EXIT_FAILED,
    );
    assert_eq!(
        twice,
        "exograph: repository example.test/a.git?... is configured already, from https://example.test/a.git?... with refs HEAD; to change it, edit exograph.toml, and to keep both give this one another id with --id\n"
    );
    let entry = repo_json(&place.repos()[0]);
    assert_eq!(entry["id"].as_str(), Some("example.test/a.git?..."));
    said(&["repo", "remove", "example.test/a.git?..."], EXIT_OK);
    assert!(!place.text().contains("s3cret"));
    assert_eq!(place.repos(), []);
}
