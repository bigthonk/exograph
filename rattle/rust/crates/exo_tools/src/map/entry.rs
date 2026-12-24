//! `entry_points`: where a program under a node starts.

use std::collections::BTreeSet;

use exo_code::Inputs;
use exo_git::Oid;
use exo_json::Value;
use exo_search::RepoSource;

use super::in_dir;
use crate::out;
use crate::store::read_blob;

/// A `package.json` larger than this names no entry points here.
const MAX_PACKAGE_JSON_BYTES: u64 = 16 * 1024 * 1024;

fn basename(path: &str) -> &str {
    match path.rsplit_once('/') {
        Some((_, name)) => name,
        None => path,
    }
}

fn dirname(path: &str) -> &str {
    match path.rsplit_once('/') {
        Some((dir, _)) => dir,
        None => "",
    }
}

/// `rel` read from `dir`: `None` when `..` leaves the tree.
fn join_path(dir: &str, rel: &str) -> Option<String> {
    let mut parts: Vec<&str> = Vec::new();
    for s in dir.split('/') {
        if !s.is_empty() {
            parts.push(s);
        }
    }
    for part in rel.split('/') {
        match part {
            "" | "." => {}
            ".." => {
                if parts.pop().is_none() {
                    return None;
                }
            }
            _ => parts.push(part),
        }
    }
    Some(parts.join("/"))
}

/// The files a `package.json` names as `main` or `bin`.
fn package_json_entries(bytes: &[u8]) -> Vec<String> {
    let mut found = Vec::new();
    let doc = match exo_json::parse_bytes(bytes) {
        Ok(doc) => doc,
        Err(_) => return found,
    };
    if !doc.is_object() {
        return found;
    }
    if let Some(main) = doc.get("main") {
        if let Some(main) = main.as_str() {
            found.push(main.to_string());
        }
    }
    if let Some(bin) = doc.get("bin") {
        match bin {
            Value::String(bin) => found.push(bin.clone()),
            Value::Object(bins) => {
                for (_, target) in bins.iter() {
                    if let Some(target) = target.as_str() {
                        found.push(target.to_string());
                    }
                }
            }
            _ => {}
        }
    }
    found
}

fn has_file(inputs: &Inputs, path: &str) -> bool {
    inputs
        .files
        .binary_search_by(|f| f.path.as_str().cmp(path))
        .is_ok()
}

/// Whether a symbol named `main` or `Main` is where a program starts, by the language.
fn is_entry(lang: &str, kind: &str, qname: &str, signature: Option<&str>) -> bool {
    let is_static = match signature {
        Some(s) => s.contains("static"),
        None => false,
    };
    match lang {
        "java" => kind == "method" && qname.ends_with(".main") && is_static,
        "c_sharp" => kind == "method" && qname.ends_with(".Main") && is_static,
        _ => kind == "function" && qname == "main",
    }
}

/// The entry points under `dir`: `main` functions, `__main__.py` files and what a
/// `package.json` names as `main` or `bin`, in path order.
pub fn entry_points(
    inputs: &Inputs,
    git: &mut RepoSource,
    repo: &str,
    commit: &Oid,
    dir: Option<&str>,
) -> Vec<Value> {
    // (path, first line, last line, qualified name); a file has lines 0.
    let mut found: BTreeSet<(String, u32, u32, String)> = BTreeSet::new();
    for file in &inputs.files {
        let name = basename(&file.path);
        let at = match inputs.blob_index(&file.oid) {
            Some(at) => at,
            None => continue,
        };
        if in_dir(&file.path, dir) {
            let lang = match inputs.metas.get(at) {
                Some(meta) => match meta.lang {
                    Some(lang) => Some(lang.name()),
                    None => None,
                },
                None => None,
            };
            if let (Some(lang), Some(facts)) = (lang, inputs.facts.get(at)) {
                for sym in &facts.syms {
                    if sym.name != "main" && sym.name != "Main" {
                        continue;
                    }
                    if is_entry(lang, &sym.kind, &sym.qname, sym.signature.as_deref()) {
                        found.insert((
                            file.path.clone(),
                            sym.start_line,
                            sym.end_line,
                            sym.qname.clone(),
                        ));
                    }
                }
            }
            if name == "__main__.py" {
                found.insert((file.path.clone(), 0, 0, String::new()));
            }
        }
        if name == "package.json" {
            let bytes = match read_blob(git, &file.oid, MAX_PACKAGE_JSON_BYTES) {
                Ok(Some(bytes)) => bytes,
                _ => continue,
            };
            for target in package_json_entries(&bytes) {
                let target = match join_path(dirname(&file.path), &target) {
                    Some(target) => target,
                    None => continue,
                };
                if in_dir(&target, dir) && has_file(inputs, &target) {
                    found.insert((target, 0, 0, String::new()));
                }
            }
        }
    }
    let mut out = Vec::with_capacity(found.len());
    for (path, first, last, qname) in &found {
        if *first == 0 {
            out.push(out::code_loc(repo, path, commit, None, None));
        } else {
            out.push(out::code_loc(
                repo,
                path,
                commit,
                Some([*first, *last]),
                Some(qname),
            ));
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_package_json_names_main_and_bin() {
        assert_eq!(
            package_json_entries(br#"{"main":"./lib/a.js","bin":{"x":"bin/x.js","y":3}}"#),
            ["./lib/a.js", "bin/x.js"]
        );
        assert_eq!(package_json_entries(br#"{"bin":"cli.js"}"#), ["cli.js"]);
        assert!(package_json_entries(b"[1]").is_empty() && package_json_entries(b"{").is_empty());
        assert_eq!(
            join_path("pkg/a", "./lib/../x.js"),
            Some("pkg/a/x.js".to_string())
        );
        assert_eq!(join_path("", "../x.js"), None);
        assert_eq!(
            (dirname("a/b/c"), basename("a/b/c"), dirname("c")),
            ("a/b", "c", "")
        );
    }

    #[test]
    fn main_is_an_entry_by_its_language() {
        assert!(is_entry("rust", "function", "main", None));
        assert!(!is_entry("rust", "function", "tests.main", None));
        assert!(is_entry(
            "java",
            "method",
            "App.main",
            Some("public static void main(String[] a)")
        ));
        assert!(!is_entry("java", "method", "App.main", Some("void main()")));
        assert!(is_entry(
            "c_sharp",
            "method",
            "P.Main",
            Some("static void Main()")
        ));
        assert!(!is_entry("c_sharp", "function", "main", None));
    }
}
