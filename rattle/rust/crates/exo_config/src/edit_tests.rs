//! Tests of `edit`: the reference's unit tests of `src/store/edit.rs`, as far as they
//! need no git. Those that do are in `exo_cli/src/repo_tests.rs`, with git played by a
//! fake, and `exograph/tests/repo_command.rs` runs the program with the system's git.

use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU32, Ordering};

use exo_access::OsRandom;

use crate::config::{Config, RepoConfig};
use crate::edit::*;

const BASE: &str = "# mine\nschema = 2\norganisation = \"acme\" # us\n";

static NEXT_DIR: AtomicU32 = AtomicU32::new(0);

/// A fresh directory under the system's temporary directory, removed when dropped.
struct TempDir(PathBuf);

impl Drop for TempDir {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

/// A root whose `exograph.toml` is `text`, in a directory of its own.
fn root_with(text: &str) -> (TempDir, PathBuf) {
    let n = NEXT_DIR.fetch_add(1, Ordering::Relaxed);
    let dir = std::env::temp_dir().join(format!("exo_config-edit-{}-{n}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    let root = dir.join("root");
    std::fs::create_dir_all(&root).unwrap();
    std::fs::write(root.join("exograph.toml"), text).unwrap();
    (TempDir(dir), root)
}

fn text_of(root: &Path) -> String {
    std::fs::read_to_string(root.join("exograph.toml")).unwrap()
}

fn entry(id: &str, url: &str, refs: &[&str]) -> RepoConfig {
    let mut names = Vec::new();
    for name in refs {
        names.push(name.to_string());
    }
    RepoConfig {
        id: id.to_string(),
        url: url.to_string(),
        refs: names,
    }
}

/// The names in the root, sorted: nothing but the file and the lock may be left.
fn names_in(root: &Path) -> Vec<String> {
    let mut names = Vec::new();
    for entry in std::fs::read_dir(root).unwrap() {
        names.push(entry.unwrap().file_name().to_string_lossy().into_owned());
    }
    names.sort();
    names
}

#[test]
fn an_entry_is_added_and_removed_and_the_rest_stays() {
    let (_tmp, root) = root_with(BASE);
    let first = entry("localhost/srv/code", "/srv/code", &["HEAD"]);
    add(&root, &first, &mut OsRandom).unwrap();
    let text = text_of(&root);
    assert_eq!(
        text,
        format!("{BASE}\n[[repo]]\nurl  = \"/srv/code\"\nrefs = [\"HEAD\"]\n")
    );
    assert_eq!(
        Config::parse(&text).unwrap().repos,
        std::slice::from_ref(&first)
    );
    assert_eq!(names_in(&root), [".lock", "exograph.toml"]);

    // The id is taken.
    let e = add(&root, &first, &mut OsRandom).unwrap_err();
    assert_eq!(e.code(), "refused");
    assert_eq!(
        e.to_string(),
        "repository localhost/srv/code is configured already, from /srv/code with refs HEAD; to \
         change it, edit exograph.toml, and to keep both give this one another id with --id"
    );
    assert_eq!(text_of(&root), text);
    assert_eq!(names_in(&root), [".lock", "exograph.toml"]);

    // Another id and other refs: the id does not follow from the URL, so it is written.
    let second = entry("acme/code", "/srv/code", &["HEAD", "it's"]);
    add(&root, &second, &mut OsRandom).unwrap();
    assert_eq!(
        text_of(&root),
        format!(
            "{text}\n[[repo]]\nurl  = \"/srv/code\"\nid   = \"acme/code\"\nrefs = [\"HEAD\", \"it's\"]\n"
        )
    );
    assert_eq!(
        Config::load(&root).unwrap().repos,
        [first.clone(), second.clone()]
    );

    assert_eq!(remove(&root, &first.id, &mut OsRandom).unwrap(), first);
    assert_eq!(remove(&root, "acme/code", &mut OsRandom).unwrap(), second);
    assert_eq!(text_of(&root).trim_end(), BASE.trim_end());
    let e = remove(&root, "acme/code", &mut OsRandom).unwrap_err();
    assert_eq!(e.code(), "not_found");
    assert_eq!(
        e.to_string(),
        "no such repository: acme/code; exograph.toml has none"
    );
    assert_eq!(names_in(&root), [".lock", "exograph.toml"]);
}

#[test]
fn one_table_is_cut_out_of_a_file_laid_out_by_hand() {
    let text = format!(
        "{BASE}\n# Code.\n[[repo]] # first\nurl = \"/srv/a\"\nrefs = [\n  \"HEAD\",\n  # and\n  \
         \"dev\",\n]\n\n# The second one.\n[[ repo ]]\nurl = \"/srv/b\"\n\n[people.bea]\n"
    );
    let (_tmp, root) = root_with(&text);
    assert_eq!(
        remove(&root, "localhost/srv/a", &mut OsRandom)
            .unwrap()
            .refs,
        ["HEAD", "dev"]
    );
    assert_eq!(
        text_of(&root),
        format!(
            "{BASE}\n# Code.\n\n# The second one.\n[[ repo ]]\nurl = \"/srv/b\"\n\n[people.bea]\n"
        )
    );
    remove(&root, "localhost/srv/b", &mut OsRandom).unwrap();
    assert!(text_of(&root).ends_with("# The second one.\n\n[people.bea]\n"));
}

/// The lines of the owner keep their endings, whatever they are: only whole lines are
/// added or cut.
#[test]
fn the_line_endings_of_the_file_are_kept() {
    let base = "# mine\r\nschema = 2\r\norganisation = \"acme\" # us\r\n";
    let (_tmp, root) = root_with(base);
    let repo = entry("localhost/srv/code", "/srv/code", &["HEAD"]);
    add(&root, &repo, &mut OsRandom).unwrap();
    assert_eq!(
        text_of(&root),
        format!("{base}\n[[repo]]\nurl  = \"/srv/code\"\nrefs = [\"HEAD\"]\n")
    );
    remove(&root, "localhost/srv/code", &mut OsRandom).unwrap();
    assert_eq!(text_of(&root), format!("{base}\n"));

    // A table between lines that end in a carriage return and a line feed.
    let text = format!("{base}\r\n[[repo]]\r\nurl = \"/srv/a\"\r\n\r\n[people.bea]\r\n");
    let (_tmp, root) = root_with(&text);
    remove(&root, "localhost/srv/a", &mut OsRandom).unwrap();
    assert_eq!(text_of(&root), format!("{base}\r\n[people.bea]\r\n"));

    // No line end at the end of the file, and an empty file's worth of tables.
    let (_tmp, root) = root_with("schema = 2\norganisation = \"acme\"");
    add(&root, &repo, &mut OsRandom).unwrap();
    assert_eq!(
        text_of(&root),
        "schema = 2\norganisation = \"acme\"\n\n[[repo]]\nurl  = \"/srv/code\"\nrefs = [\"HEAD\"]\n"
    );
    assert_eq!(with_blank_line(""), "");
    assert_eq!(with_blank_line("a"), "a\n\n");
    assert_eq!(with_blank_line("a\n"), "a\n\n");
    assert_eq!(with_blank_line("a\n\n"), "a\n\n");
    assert_eq!(with_blank_line("a\r\n"), "a\r\n\n");
    assert_eq!(with_blank_line("a\r\n\r\n"), "a\r\n\r\n");
}

/// An id is shortened only when it holds the query of its URL, and one that is printed
/// for two entries removes neither.
#[test]
fn an_id_as_it_is_printed_removes_one_entry_or_none() {
    let blue = "[[repo]]\nurl = \"https://h.test/a?t=blue\"\n";
    let green = "[[repo]]\nurl = \"https://h.test/a?t=green\"\n";
    let literal = "[[repo]]\nurl = \"/srv/a\"\nid = \"h.test/a?...\"\n";
    for other in [green, literal] {
        let text = format!("{BASE}{blue}{other}");
        let (_tmp, root) = root_with(&text);
        let e = remove(&root, "h.test/a?...", &mut OsRandom).unwrap_err();
        assert_eq!(e.code(), "refused");
        assert_eq!(
            e.to_string(),
            "more than one repository is printed as h.test/a?..., so none was removed; edit \
             exograph.toml by hand"
        );
        assert_eq!(text_of(&root), text);
        // The whole id still names one.
        let whole = "h.test/a?t=blue";
        // An id that is taken is refused, also the one written out in the file. No
        // removal is advised, as the one by the printed id was refused above.
        let mut taken = vec![whole];
        if other == literal {
            taken.push("h.test/a?...");
        }
        for id in taken {
            let twice = entry(id, "https://127.0.0.1:1/x", &["HEAD"]);
            let e = add(&root, &twice, &mut OsRandom).unwrap_err();
            assert_eq!(e.code(), "refused", "{e}");
            let said = e.to_string();
            assert!(
                said.starts_with("repository h.test/a?... is configured already, from "),
                "{said}"
            );
            assert!(!said.contains("blue") && !said.contains("remove"), "{said}");
        }
        assert_eq!(text_of(&root), text);
        remove(&root, whole, &mut OsRandom).unwrap();
        // The id that is gone is not printed cut: so it reads like the one that is left.
        let e = remove(&root, whole, &mut OsRandom).unwrap_err();
        assert_eq!(e.code(), "not_found", "{e}");
        assert_eq!(
            e.to_string(),
            "no repository has the id that was given in full (its query is not repeated \
             here); exograph.toml has h.test/a?..."
        );
        let e = remove(&root, "h.test/b", &mut OsRandom).unwrap_err();
        assert_eq!(
            e.to_string(),
            "no such repository: h.test/b; exograph.toml has h.test/a?..."
        );
        assert_eq!(
            text_of(&root).trim_end(),
            format!("{BASE}{other}").trim_end()
        );
        remove(&root, "h.test/a?...", &mut OsRandom).unwrap();
    }
    let own = entry("acme/pay?staging", "https://h.test/acme/pay.git", &["HEAD"]);
    assert_eq!(shown_id(&own), own.id);
    let spaced = " https://h.test/a?t=blue ";
    let text = format!("{BASE}[[repo]]\nurl = \"{spaced}\"\n");
    let entry = Config::parse(&text).unwrap().repos.remove(0);
    assert_eq!(shown_id(&entry), "h.test/a?...");
    assert_eq!(shown_url(&entry.url), "https://h.test/a?...");
    // Only an http(s) URL is trimmed: a path may end in a space, and is printed whole.
    let text = format!("{BASE}[[repo]]\nurl = \"/srv/pay \"\nid = \"acme/pay\"\n");
    let entry = Config::parse(&text).unwrap().repos.remove(0);
    assert_eq!(shown_url(&entry.url), "/srv/pay ");
    assert_eq!(
        shown_url(" ssh://git:s3cret@h.test/a "),
        " ssh://git@h.test/a "
    );
    assert_eq!(shown_url(" HTTPS://t0ken@h.test/a "), "HTTPS://h.test/a");
}

/// Entries that are not `[[repo]]` tables, and a header inside a string: the file is
/// left alone.
#[test]
fn a_file_that_cannot_be_changed_safely_is_left_as_it_is() {
    let inline = format!("{BASE}repo = [{{ url = \"/srv/a\" }}]\n");
    let quoted =
        "schema = 2\norganisation = \"\"\"\\\n[[repo]]\"\"\"\n[[repo]]\nurl = \"/srv/a\"\n";
    for text in [inline.as_str(), quoted] {
        let (_tmp, root) = root_with(text);
        let e = remove(&root, "localhost/srv/a", &mut OsRandom).unwrap_err();
        assert_eq!(e.code(), "refused");
        assert_eq!(
            e.to_string(),
            "exograph.toml is laid out in a way this command cannot change safely, so it was \
             left as it is; edit its [[repo]] tables by hand"
        );
        assert_eq!(text_of(&root), text);
        assert_eq!(names_in(&root), [".lock", "exograph.toml"]);
    }
    let (_tmp, root) = root_with(&inline);
    let repo = entry("127.0.0.1/a/b", "http://127.0.0.1:1/a/b", &["HEAD"]);
    let e = add(&root, &repo, &mut OsRandom).unwrap_err();
    assert!(e.to_string().contains("by hand"), "{e}");
    assert_eq!(text_of(&root), inline);
    assert_eq!(names_in(&root), [".lock", "exograph.toml"]);

    // A file that does not parse is not changed either, and the parser says why.
    let broken = format!("{BASE}[[repo]]\nurl = \n");
    let (_tmp, root) = root_with(&broken);
    let why = Config::parse(&broken).unwrap_err().to_string();
    assert_eq!(
        add(&root, &repo, &mut OsRandom).unwrap_err().to_string(),
        why
    );
    assert_eq!(
        remove(&root, "x", &mut OsRandom).unwrap_err().to_string(),
        why
    );
    assert_eq!(text_of(&root), broken);
    // Nor is there anything to change where there is no file.
    let nowhere = root.join("nowhere");
    assert!(add(&nowhere, &repo, &mut OsRandom).is_err());
    assert!(!nowhere.exists());
}

/// A random source that saves the file when it is asked, as an editor would: without
/// the lock, after the command read the file and before it replaces it.
struct Editor {
    path: PathBuf,
    text: String,
}

impl exo_access::RandomSource for Editor {
    fn fill(&mut self, bytes: &mut [u8]) -> exo_access::Result<()> {
        std::fs::write(&self.path, &self.text).unwrap();
        for byte in bytes.iter_mut() {
            *byte = 7;
        }
        Ok(())
    }
}

/// The reference has the last look and no test of it. Here the name of the temporary
/// file is asked for between the read and the rename, so a test can save in between.
#[test]
fn a_file_saved_while_the_command_runs_is_left_as_it_was_saved() {
    let said = "exograph.toml changed while this command ran, so it was left as it is; run the \
                command again";
    let with_repo = format!("{BASE}\n[[repo]]\nurl = \"/srv/a\"\n");
    let repo = entry("localhost/srv/code", "/srv/code", &["HEAD"]);
    for adds in [true, false] {
        let (_tmp, root) = root_with(&with_repo);
        let saved = format!("{with_repo}# a note\n");
        let mut editor = Editor {
            path: root.join("exograph.toml"),
            text: saved.clone(),
        };
        let e = if adds {
            add(&root, &repo, &mut editor).unwrap_err()
        } else {
            remove(&root, "localhost/srv/a", &mut editor).unwrap_err()
        };
        assert_eq!(e.code(), "refused");
        assert_eq!(e.to_string(), said);
        assert_eq!(text_of(&root), saved);
        assert_eq!(names_in(&root), [".lock", "exograph.toml"]);
    }
    // The same source with the text that was read changes nothing, and the command does.
    let (_tmp, root) = root_with(&with_repo);
    let mut editor = Editor {
        path: root.join("exograph.toml"),
        text: with_repo.clone(),
    };
    remove(&root, "localhost/srv/a", &mut editor).unwrap();
    assert_eq!(text_of(&root), format!("{BASE}\n"));
    assert_eq!(names_in(&root), [".lock", "exograph.toml"]);
}

#[test]
fn a_linked_config_keeps_its_link_and_its_mode() {
    let (tmp, root) = root_with(BASE);
    let real = tmp.0.join("dotfiles.toml");
    let named = root.join("exograph.toml");
    std::fs::rename(&named, &real).unwrap();
    std::fs::set_permissions(&real, std::fs::Permissions::from_mode(0o644)).unwrap();
    std::os::unix::fs::symlink(&real, &named).unwrap();
    let repo = entry("127.0.0.1/a/b", "http://127.0.0.1:1/a/b", &["HEAD"]);
    add(&root, &repo, &mut OsRandom).unwrap();
    let link = std::fs::symlink_metadata(&named).unwrap();
    assert!(link.file_type().is_symlink());
    let mode = std::fs::metadata(&real).unwrap().permissions().mode();
    assert_eq!(mode & 0o777, 0o644);
    assert!(std::fs::read_to_string(&real).unwrap().contains("[[repo]]"));
    // The temporary file was beside the real one, and is gone.
    let mut beside = Vec::new();
    for entry in std::fs::read_dir(&tmp.0).unwrap() {
        beside.push(entry.unwrap().file_name().to_string_lossy().into_owned());
    }
    beside.sort();
    assert_eq!(beside, ["dotfiles.toml", "root"]);

    // A file only its owner may read stays so.
    std::fs::set_permissions(&real, std::fs::Permissions::from_mode(0o600)).unwrap();
    remove(&root, "127.0.0.1/a/b", &mut OsRandom).unwrap();
    let mode = std::fs::metadata(&real).unwrap().permissions().mode();
    assert_eq!(mode & 0o777, 0o600);
    assert!(
        std::fs::symlink_metadata(&named)
            .unwrap()
            .file_type()
            .is_symlink()
    );
}

#[test]
fn a_url_is_printed_and_kept_without_what_may_be_a_secret() {
    for (url, clean) in [
        ("https://t0ken@h/x.git", "https://h/x.git"),
        ("HTTPS://t0ken@h/x.git", "HTTPS://h/x.git"),
        ("https://u:p@h:8443/x", "https://h:8443/x"),
        ("ssh://git:p@h/x", "ssh://git@h/x"),
        ("ssh://git@h/x", "ssh://git@h/x"),
        ("git@h:x/y.git", "git@h:x/y.git"),
        ("https://h/x@y", "https://h/x@y"),
        ("https://h?a@b", "https://h?a@b"),
        ("https://h#a@b", "https://h#a@b"),
        ("https://a@b@h/x", "https://h/x"),
        ("/srv/a@b", "/srv/a@b"),
        ("", ""),
    ] {
        assert_eq!(without_userinfo(url), clean, "{url}");
    }
    assert_eq!(
        shown_url("https://127.0.0.1:1/a/d.git?token=s3cret"),
        "https://127.0.0.1:1/a/d.git?..."
    );
    assert_eq!(shown_url("https://u:p@h/x?y"), "https://h/x?...");
    assert_eq!(shown_url("ssh://git@h/x?y"), "ssh://git@h/x?y");
    assert!(has_password("https://a:b@example.test/x"));
    assert!(has_password("ssh://git:p@h/x"));
    assert!(!has_password("https://a@example.test/x:y"));
    assert!(!has_password("git@h:x/y.git"));
    for url in ["http://h/a", "https://h/a", " HTTPS://h/a ", "Http://h"] {
        assert!(is_http(url), "{url}");
    }
    for url in ["ssh://h/a", "httpx://h/a", "/srv/http://a", "http:/h", ""] {
        assert!(!is_http(url), "{url}");
    }
    let e = refuse_query("https://h/a?token=s3cret").unwrap_err();
    assert_eq!(e.code(), "refused");
    assert!(!e.to_string().contains("s3cret"), "{e}");
    assert!(refuse_query("ssh://git@h/a?b").is_ok());
    assert!(refuse_query("/srv/a?b").is_ok());
    assert_eq!(as_typed("h.test/a?t=blue"), "h.test/a?...");
    assert_eq!(as_typed("h.test/a"), "h.test/a");
}

#[test]
fn a_directory_of_this_machine() {
    for (path, decoded) in [
        ("/srv/a%2Fb", true),
        ("/srv/100%/code", false),
        ("/srv/a%2", false),
        ("/srv/a%zz%41", true),
        ("/srv/%%41", true),
        ("%4", false),
        ("", false),
    ] {
        assert_eq!(git_decodes(path), decoded, "{path}");
    }
    assert_eq!(local_dir("https://h.test/a").unwrap(), None);
    assert_eq!(local_dir("git@h.test:a/b.git").unwrap(), None);
    let e = local_dir("file:///srv/a%2Fb").unwrap_err();
    assert_eq!(e.code(), "invalid_argument");
    let e = local_dir("file://localhost/srv/a%2Fb").unwrap_err();
    assert_eq!(e.code(), "invalid_argument");
    // A directory must be there and be a repository, by either spelling.
    let (tmp, _root) = root_with(BASE);
    let missing = tmp.0.join("missing");
    assert!(local_dir(missing.to_str().unwrap()).is_err());
    assert!(local_dir(&format!("file://{}", missing.display())).is_err());
    let plain = tmp.0.join("plain");
    std::fs::create_dir_all(&plain).unwrap();
    let e = local_dir(plain.to_str().unwrap()).unwrap_err();
    assert_eq!(e.code(), "invalid_argument");
    let bare = tmp.0.join("100%/bare");
    std::fs::create_dir_all(&bare).unwrap();
    std::fs::write(bare.join("HEAD"), "ref: refs/heads/main\n").unwrap();
    let resolved = std::fs::canonicalize(&bare).unwrap();
    for url in [
        bare.to_str().unwrap().to_string(),
        format!("file://{}", bare.display()),
        format!("file://localhost{}", bare.display()),
    ] {
        assert_eq!(local_dir(&url).unwrap(), Some(resolved.clone()), "{url}");
    }
}

#[test]
fn the_table_of_an_entry() {
    let derived = entry("h.test/acme/pay", "https://h.test/acme/pay.git", &["HEAD"]);
    assert_eq!(
        table(&derived),
        "[[repo]]\nurl  = \"https://h.test/acme/pay.git\"\nrefs = [\"HEAD\"]\n"
    );
    let own = entry(
        "acme/pay",
        "https://h.test/acme/pay.git",
        &["HEAD", "release/1.x"],
    );
    assert_eq!(
        table(&own),
        "[[repo]]\nurl  = \"https://h.test/acme/pay.git\"\nid   = \"acme/pay\"\nrefs = [\"HEAD\", \"release/1.x\"]\n"
    );
    // What a string needs is quoted as `init` quotes it, and reads back the same.
    let odd = entry("a/b\"c", "/srv/it's \"here\"", &["we\"ird", "tab\there"]);
    let text = format!("{BASE}{}", table(&odd));
    assert_eq!(Config::parse(&text).unwrap().repos, [odd]);
    assert_eq!(without_table("[[repo]]\nurl = \"/srv/a\"\n", 1), None);
    assert_eq!(without_table("", 0), None);
    assert_eq!(
        without_table("[[repo]]\nurl = \"/srv/a\"\n", 0),
        Some(String::new())
    );
    assert_eq!(
        without_table("a = 1\n[[repo]]\nurl = \"/srv/a\"", 0),
        Some("a = 1\n".to_string())
    );
}
