//! What the inputs of a commit hold: files per language, what was skipped and why,
//! partial and failed extractions. A pure function of the inputs, so two runs that reach
//! the same commit by different ways report the same.

use crate::detect::{Lang, ManifestKind};
use crate::index::Inputs;
use crate::record::{Parse, TextClass};

/// The files of one language. Counts are of files (paths) unless they say contents.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct LangCount {
    /// The parser's name.
    pub lang: String,
    pub files: u64,
    /// Distinct contents.
    pub contents: u64,
    /// Contents extracted without complaint.
    pub ok: u64,
    /// Contents extracted where the scanner saw something wrong.
    pub partial: u64,
    /// Contents with no rows because `exo_syntax` has no scanner for the language.
    pub unsupported: u64,
    /// Contents with no rows: too large, nested too deep, or with very long lines.
    pub failed: u64,
    pub syms: u64,
    pub refs: u64,
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct ManifestCount {
    /// The format's name (`cargo`, `npm`, ...).
    pub kind: String,
    pub files: u64,
    /// True when `exo_syntax` reads the format.
    pub read: bool,
    pub deps: u64,
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Summary {
    pub files: u64,
    /// Distinct contents.
    pub contents: u64,
    /// Files with no parser: text of no known language, and everything skipped.
    pub files_without_language: u64,
    /// One row per language present, in name order.
    pub langs: Vec<LangCount>,
    /// One row per manifest format present, in name order.
    pub manifests: Vec<ManifestCount>,
    /// Contents not read as text, by the reference's reasons.
    pub skipped_oversize: u64,
    pub skipped_binary: u64,
    pub skipped_not_utf8: u64,
    /// Contents the source could not give.
    pub unreadable: u64,
    /// Failed extractions by reason (contents).
    pub failed_too_large: u64,
    pub failed_nesting: u64,
    pub failed_long_lines: u64,
    /// Rows over all distinct contents.
    pub syms: u64,
    pub refs: u64,
    pub deps: u64,
    /// Rows over all files: a content at two paths counts twice, as in the graph.
    pub file_syms: u64,
    pub file_refs: u64,
}

fn lang_slot(langs: &mut Vec<LangCount>, lang: Lang) -> usize {
    let name = lang.name();
    let mut i = 0;
    while i < langs.len() {
        if langs[i].lang == name {
            return i;
        }
        if langs[i].lang.as_str() > name {
            break;
        }
        i += 1;
    }
    let mut fresh = LangCount::default();
    fresh.lang.push_str(name);
    langs.insert(i, fresh);
    i
}

fn manifest_slot(manifests: &mut Vec<ManifestCount>, kind: ManifestKind) -> usize {
    let name = kind.name();
    let mut i = 0;
    while i < manifests.len() {
        if manifests[i].kind == name {
            return i;
        }
        if manifests[i].kind.as_str() > name {
            break;
        }
        i += 1;
    }
    let mut fresh = ManifestCount::default();
    fresh.kind.push_str(name);
    manifests.insert(i, fresh);
    i
}

pub fn summary(inputs: &Inputs) -> Summary {
    let mut out = Summary::default();
    out.files = inputs.files.len() as u64;
    out.contents = inputs.oids.len() as u64;

    let mut i = 0;
    while i < inputs.metas.len() && i < inputs.facts.len() {
        let meta = &inputs.metas[i];
        let facts = &inputs.facts[i];
        let syms = facts.syms.len() as u64;
        let refs = facts.refs.len() as u64;
        out.syms += syms;
        out.refs += refs;
        out.deps += facts.deps.len() as u64;
        match meta.class {
            TextClass::Text => {}
            TextClass::Oversize => out.skipped_oversize += 1,
            TextClass::Binary => out.skipped_binary += 1,
            TextClass::NotUtf8 => out.skipped_not_utf8 += 1,
            TextClass::Unreadable => out.unreadable += 1,
        }
        if let Some(lang) = meta.lang {
            let slot = lang_slot(&mut out.langs, lang);
            let count = &mut out.langs[slot];
            count.contents += 1;
            count.syms += syms;
            count.refs += refs;
            match meta.parse {
                Parse::None => {}
                Parse::Ok => count.ok += 1,
                Parse::Partial => count.partial += 1,
                Parse::Unsupported => count.unsupported += 1,
                Parse::FailedTooLarge => {
                    count.failed += 1;
                    out.failed_too_large += 1;
                }
                Parse::FailedNesting => {
                    count.failed += 1;
                    out.failed_nesting += 1;
                }
                Parse::FailedLongLines => {
                    count.failed += 1;
                    out.failed_long_lines += 1;
                }
                Parse::FailedNotUtf8 => count.failed += 1,
            }
        }
        i += 1;
    }

    for file in &inputs.files {
        let Some(at) = inputs.blob_index(&file.oid) else {
            continue;
        };
        let (Some(meta), Some(facts)) = (inputs.metas.get(at), inputs.facts.get(at)) else {
            continue;
        };
        out.file_syms += facts.syms.len() as u64;
        out.file_refs += facts.refs.len() as u64;
        match meta.lang {
            Some(lang) => {
                let slot = lang_slot(&mut out.langs, lang);
                out.langs[slot].files += 1;
            }
            None => out.files_without_language += 1,
        }
        // A manifest is counted where its own path names one: a content read as a
        // manifest because of its smallest path may sit at other paths too.
        if meta.class == TextClass::Text {
            if let Some(kind) = ManifestKind::of_path(&file.path) {
                let slot = manifest_slot(&mut out.manifests, kind);
                let count = &mut out.manifests[slot];
                count.files += 1;
                if meta.manifest == Some(kind) && meta.manifest_read {
                    count.read = true;
                    count.deps += facts.deps.len() as u64;
                }
            }
        }
    }
    out
}
