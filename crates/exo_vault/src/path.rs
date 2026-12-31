//! Which paths inside a vault are a note's (contract section 0 and 7.8 row 107).
//!
//! One rule, asked by the walk that finds the notes (`exo_write::fsio`) and by the
//! lookup of the note a call names (`exo_notes::names`): a file the walk takes under a
//! path that the lookup refuses would be found by `search` and opened by nothing.

/// The name of a file or a folder that a vault path can hold: not empty, and without
/// `/`, which ends a name, without `\`, which other systems and tools read as one, and
/// without NUL.
fn is_name(name: &str) -> bool {
    if name.is_empty() {
        return false;
    }
    for b in name.as_bytes() {
        if *b == b'/' || *b == b'\\' || *b == 0 {
            return false;
        }
    }
    true
}

/// True for the name of a folder whose notes are read: a name that does not start with
/// a dot.
pub fn is_folder_name(name: &str) -> bool {
    is_name(name) && !name.starts_with('.')
}

/// True for the name of a note's file: a name that ends in `.md`. One that starts with
/// a dot is a note.
pub fn is_file_name(name: &str) -> bool {
    is_name(name) && name.ends_with(".md")
}

/// True for the path of a note: `/`-separated, relative to the vault, every folder of
/// it an [`is_folder_name`] and the file an [`is_file_name`]. White space and control
/// characters are part of a name like any other character.
pub fn is_note_path(path: &str) -> bool {
    let mut file = path;
    while let Some((folder, rest)) = file.split_once('/') {
        if !is_folder_name(folder) {
            return false;
        }
        file = rest;
    }
    is_file_name(file)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn note_paths() {
        for ok in [
            "a.md",
            "a/b.md",
            "a/.b.md",
            ".md",
            "..md",
            "a/.md",
            "sources/x y.md",
            "ä/ö.md",
            " a.md",
            " /a.md",
            "a .md",
            "-a.md",
            "a\tb.md",
            "a\nb.md",
            "\u{202E}a.md",
            "CON.md",
            "a:b.md",
            "a.md/b.md",
            "a../b.md",
        ] {
            assert!(is_note_path(ok), "{ok:?}");
        }
        for no in [
            "",
            "a",
            "a.txt",
            "a.MD",
            "a.md ",
            "/a.md",
            "a//b.md",
            "./a.md",
            "../a.md",
            "a/../b.md",
            "a/./b.md",
            ".git/a.md",
            "a/.cache/b.md",
            "a\\b.md",
            "a\\b/c.md",
            "\\a.md",
            "a\0.md",
            "a\0/b.md",
            "a/",
            "a.md/",
            "/",
        ] {
            assert!(!is_note_path(no), "{no:?}");
        }
    }

    #[test]
    fn names_are_one_segment() {
        for name in [
            "a", "a.md", ".a", ".md", ".", "..", "", "a/b", "a/b.md", "a\\b.md", "a\0", " ",
            "...md",
        ] {
            let one = !name.contains('/');
            assert_eq!(is_file_name(name), one && is_note_path(name), "{name:?}");
            assert_eq!(
                is_folder_name(name),
                one && is_note_path(&format!("{name}/n.md")),
                "{name:?}"
            );
        }
    }
}
