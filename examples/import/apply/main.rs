//! Copies a Markdown collection into `sources/<name>/` of one vault, from the plan that
//! `examples/import/plan` prints. Without `--copy` it only says what a copy would do.
//! README.md beside this file describes the rules and shows a report.

use std::ffi::OsString;
use std::io::{self, Read, Write};
use std::path::{Path, PathBuf};
use std::process::ExitCode;

mod copy;
mod plan;
mod report;
mod survey;

const USAGE: &str = "usage: import-apply PLAN COLLECTION VAULT [--copy] [--skip-refused] [--full]
  PLAN            the JSON of examples/import/plan, or - for standard input
  --copy          write the files; without it this is a preview and nothing is written
  --skip-refused  copy the other files when some are refused; without it none is copied
  --full          list every entry of the report, not the first 20 of each kind";

/// What the command line asks for.
struct Options {
    plan: PathBuf,
    collection: PathBuf,
    vault: PathBuf,
    copy: bool,
    skip_refused: bool,
    full: bool,
}

fn options(args: &[OsString]) -> Result<Options, String> {
    let (mut copy, mut skip_refused, mut full) = (false, false, false);
    let mut paths = Vec::new();
    for arg in args {
        match arg.to_str() {
            Some("--copy") => copy = true,
            Some("--skip-refused") => skip_refused = true,
            Some("--full") => full = true,
            Some(flag) if flag.starts_with("--") => {
                return Err(format!("unknown option {flag}\n{USAGE}"));
            }
            _ => paths.push(PathBuf::from(arg)),
        }
    }
    let [plan, collection, vault] = <[PathBuf; 3]>::try_from(paths).map_err(|_| USAGE)?;
    Ok(Options {
        plan,
        collection,
        vault,
        copy,
        skip_refused,
        full,
    })
}

/// Runs the command and writes its report to `out`. `Ok(false)` when a file was refused.
/// An error is a problem with the input as a whole, or a copy that stopped part way.
pub fn run(args: &[OsString], out: &mut dyn Write) -> Result<bool, String> {
    let options = options(args)?;
    let text = if options.plan == Path::new("-") {
        let mut text = String::new();
        io::stdin()
            .read_to_string(&mut text)
            .map(|_| text)
            .map_err(|e| format!("cannot read the plan: {e}"))?
    } else {
        std::fs::read_to_string(&options.plan).map_err(|e| format!("cannot read the plan: {e}"))?
    };
    let plan = plan::Plan::parse(&text)?;
    let (collection, vault) = copy::directories(&options.collection, &options.vault)?;
    // Held from before the checks until the last write: two copies into one vault would
    // otherwise share temporary files.
    let _lock = options.copy.then(|| copy::lock(&vault)).transpose()?;
    let work = copy::check(&plan, &collection, &vault)?;
    let refused = work.refused() > 0;
    let acceptable = work.outcomes.len() > work.refused();
    let write = options.copy && acceptable && (options.skip_refused || !refused);
    let written = if write {
        copy::copy(&plan, &work, &collection, &vault)?
    } else {
        false
    };
    let limit = if options.full { usize::MAX } else { 20 };
    let survey = survey::survey(&plan, &work, &collection, &vault, limit);
    let state = report::State {
        asked_to_copy: options.copy,
        wrote: write,
        manifest_changed: written,
        skip_refused: options.skip_refused,
        limit,
    };
    out.write_all(report::report(&plan, &work, &survey, &state).as_bytes())
        .map_err(|e| format!("cannot print the report: {e}"))?;
    Ok(!refused)
}

fn main() -> ExitCode {
    let args: Vec<OsString> = std::env::args_os().skip(1).collect();
    match run(&args, &mut io::stdout().lock()) {
        Ok(true) => ExitCode::SUCCESS,
        Ok(false) => ExitCode::from(1),
        Err(e) => {
            eprintln!("import-apply: {e}");
            ExitCode::from(2)
        }
    }
}
