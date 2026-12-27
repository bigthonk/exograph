//! A local client for one interrupted observation append. Only the private baseline
//! is created. The only tool dispatched is a detailed read.
use std::fs::{self, OpenOptions};
use std::io::{self, Read, Write};
use std::os::unix::fs::{MetadataExt, OpenOptionsExt};
use std::path::{Path, PathBuf};
use std::process::ExitCode;

use exo_cli::status::{Session, status};
use exo_hash::{is_lower_hex, line_id, note_checksum, sha256_hex};
use exo_json::{ObjectBuilder, Value, parse_bytes};

const USAGE: &str = "exograph reconcile-append capture|check FILE [--harness 'NAME VERSION'] --root ROOT --as ID [--for ID]... < request.json
For an agent acting alone, --agent NAME is shorthand for --as agent:NAME.
Use the same note_append arguments both times, including vault, note,
expected_checksum and 1 to 50 observations in order. Choose a new private
file outside the root.
Capture before sending. Check after a lost reply. Never retries.
https://github.com/bigthonk/exograph/blob/main/rattle/rust/crates/exograph/cargo/reconcile.md";
const ACCESS: &str = "root, caller or authorized target unavailable";
const PARTIAL: &str = "complete detailed read unavailable";
const UNKNOWN: &str = "missing or conflicting attribution";
const BASELINE: &str = "private baseline unavailable or mismatched";
const DRAFT: &str = "expected one or more observations on an existing note, explicit vault and checksum, no model or relations";
type Result<T> = std::result::Result<T, &'static str>;

pub fn run() -> ExitCode {
    let args = exo_cli::utf8_args(std::env::args_os().skip(2).collect());
    let help = |flag: &str| matches!(flag, "--help" | "-h");
    if matches!(args.as_deref(), Ok([flag]) if help(flag))
        || matches!(args.as_deref(), Ok([op,flag]) if matches!(op.as_str(), "capture" | "check") && help(flag))
    {
        println!("{USAGE}");
        return ExitCode::SUCCESS;
    }
    let result = args.map_err(|_| USAGE).and_then(|a| reconcile(&a));
    match result {
        Ok(answer) => {
            println!("{answer}");
            ExitCode::SUCCESS
        }
        Err(USAGE) => {
            eprintln!("{USAGE}");
            ExitCode::from(exo_cli::EXIT_USAGE)
        }
        Err(reason) => {
            println!(r#"{{"status":"unresolved"}}"#);
            eprintln!("Review required. {reason}");
            ExitCode::FAILURE
        }
    }
}

fn baseline_path(file: &Path, root: &Path) -> Result<PathBuf> {
    let file = std::env::current_dir().map_err(|_| BASELINE)?.join(file);
    let dir = file
        .parent()
        .ok_or(BASELINE)?
        .canonicalize()
        .map_err(|_| BASELINE)?;
    if dir.starts_with(root) {
        return Err("keep the baseline outside the root");
    }
    Ok(dir.join(file.file_name().ok_or(BASELINE)?))
}

fn load(path: &Path) -> Result<String> {
    let meta = path.symlink_metadata().map_err(|_| BASELINE)?;
    if !meta.is_file() || meta.nlink() != 1 || meta.mode() & 0o077 != 0 || meta.len() > 150 {
        return Err(BASELINE);
    }
    let file = fs::File::open(path).map_err(|_| BASELINE)?;
    let opened = file.metadata().map_err(|_| BASELINE)?;
    if (meta.dev(), meta.ino()) != (opened.dev(), opened.ino()) {
        return Err(BASELINE);
    }
    let mut saved = String::new();
    file.take(151)
        .read_to_string(&mut saved)
        .map_err(|_| BASELINE)?;
    Ok(saved)
}

fn reconcile(args: &[String]) -> Result<Value> {
    let [action, file, flags @ ..] = args else {
        return Err(USAGE);
    };
    let capture = match action.as_str() {
        "capture" => true,
        "check" => false,
        _ => return Err(USAGE),
    };
    let (client, flags) = match flags {
        [flag, harness, rest @ ..] if flag == "--harness" => (Some(harness.as_str()), rest),
        _ => (None, flags),
    };
    // Reuse the local caller flags, without starting a server or an indexer.
    let mut command = vec!["serve".to_owned()];
    command.extend_from_slice(flags);
    let exo_cli::Command::Serve { root, who } =
        exo_cli::parse_args(&command, None).map_err(|_| USAGE)?
    else {
        return Err(USAGE);
    };
    if who.is_empty() {
        return Err(USAGE);
    }
    let request = read_draft()?;
    let batch = observations(&request)?;
    let vault = request["vault"].as_str().ok_or(DRAFT)?;
    let expected = request["expected_checksum"].as_str().ok_or(DRAFT)?;
    let dir = root.canonicalize().map_err(|_| ACCESS)?;
    let path = baseline_path(Path::new(file), &dir)?;
    let root = exo_cli::open_root(&dir).map_err(|_| ACCESS)?;
    let caller = exo_cli::run::caller_of(&who, &root)
        .map_err(|_| ACCESS)?
        .ok_or(ACCESS)?;
    let session = Session {
        role: "reader",
        caller: Some(&caller),
        client,
        config_error: None,
    };
    let identity = status(&root.config, &session, None, true).map_err(|_| ACCESS)?;
    let author = &identity["author"];

    if !author["id"].is_string()
        || !identity["server"]["write_vaults"]
            .as_array()
            .is_some_and(|v| v.contains(&request["vault"]))
    {
        return Err(ACCESS);
    }
    let binding = binding(&root, &identity, &request)?;
    let prior = if capture {
        None
    } else {
        let saved = load(&path)?;
        let (key, history) = saved.split_once(' ').ok_or(BASELINE)?;
        if key != binding {
            return Err(BASELINE);
        }
        Some(history.to_owned())
    };
    let read = ObjectBuilder::new()
        .field("vault", vault)
        .field("note", request["note"].clone())
        .field("verbosity", "detailed")
        .field("max_lines", 2000u32)
        .into_map();
    let answer = exo_tools::Tools::new()
        .run(
            "read",
            &read,
            &read,
            Some(&caller),
            None,
            &dir,
            &root.config,
        )
        .ok_or(PARTIAL)?
        .map_err(|_| "target missing, inaccessible or unreadable")?;
    let loc = &answer["loc"];
    let text = answer["text"].as_str().ok_or(PARTIAL)?;
    let rows = answer["lines"].as_array().ok_or(PARTIAL)?;
    if answer["truncated"].as_bool() != Some(false)
        || !answer["cut"].is_null()
        || !answer["next"].is_null()
        || loc["note"] != request["note"]
        || loc["vault"] != request["vault"]
        || loc["checksum"] != Value::from(note_checksum(text.as_bytes()))
    {
        return Err(PARTIAL);
    }
    let unchanged = loc["checksum"].as_str() == Some(expected);

    let Some(saved) = prior else {
        if !unchanged {
            return Err("stale expected_checksum");
        }
        let mut file = OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .open(path)
            .map_err(|_| BASELINE)?;
        file.write_all(format!("{binding} {}", history(&binding, rows)).as_bytes())
            .and_then(|_| file.sync_all())
            .map_err(|_| BASELINE)?;
        return Ok(ObjectBuilder::new().field("status", "captured").build());
    };
    let count = saved
        .split_once(' ')
        .and_then(|(n, _)| n.parse::<usize>().ok())
        .ok_or(BASELINE)?;
    if saved != history(&binding, rows.get(..count).ok_or(BASELINE)?) {
        return Err(BASELINE);
    }
    if unchanged {
        if count != rows.len() {
            return Err(UNKNOWN);
        }
        return Ok(ObjectBuilder::new().field("status", "unchanged").build());
    }

    find_match(&batch, author, rows, count, text, expected)
}

fn read_draft() -> Result<Value> {
    let mut input = Vec::new();
    let limit = exo_cli::ANSWER_MAX_BYTES as u64;
    io::stdin()
        .take(limit + 1)
        .read_to_end(&mut input)
        .map_err(|_| DRAFT)?;
    if input.len() > exo_cli::ANSWER_MAX_BYTES {
        return Err(DRAFT);
    }
    let catalog = exo_cli::serve::contract_catalog().map_err(|_| DRAFT)?;
    let mut request = catalog
        .validate_arguments("note_append", &parse_bytes(&input).map_err(|_| DRAFT)?)
        .map_err(|_| DRAFT)?;
    request.sort_all_keys();
    Ok(request)
}

// Keep the same local launch and reach required by the recovery workflow.
fn binding(root: &exo_cli::OpenRoot, identity: &Value, request: &Value) -> Result<String> {
    let mut fields = vec![
        identity["server"].clone(),
        identity["author"].clone(),
        request.clone(),
    ];
    let exe = std::env::current_exe().map_err(|_| ACCESS)?;
    for path in [&root.dir, &root.config_path(), &exe] {
        let meta = path.metadata().map_err(|_| ACCESS)?;
        fields.push(path.to_str().ok_or(ACCESS)?.into());
        fields.push(meta.dev().into());
        fields.push(meta.ino().into());
    }
    Ok(sha256_hex(&exo_json::to_vec(&Value::Array(fields))))
}

// note_append adds observations in order. Recompute the digest over
// the old prefix so a missing, reordered or reattributed row fails closed.
fn history(binding: &str, prefix: &[Value]) -> String {
    let mut ids = vec![Value::from(binding)];
    for row in prefix {
        ids.push(row["loc"]["line_id"].clone());
        ids.push(row["write_id"].clone());
    }
    format!(
        "{} {}\n",
        prefix.len(),
        sha256_hex(&exo_json::to_vec(&Value::Array(ids)))
    )
}

struct Observation {
    prefix: String,
    evidence: String,
    date: Option<String>,
}

fn observations(request: &Value) -> Result<Vec<Observation>> {
    let draft = exo_tools::note_append::read_request(request.as_object().ok_or(DRAFT)?)
        .map_err(|_| DRAFT)?;
    if draft.observations.is_empty()
        || draft.title.is_some()
        || draft.type_.is_some()
        || !draft.relations.is_empty()
        || draft.model.is_some()
    {
        return Err(DRAFT);
    }
    // Match a whole rendered observation (contract 4.2), including evidence
    // and dates. Use each candidate's stamp, then check its full author.
    let mut batch = Vec::new();
    for obs in draft.observations {
        let category = match obs.category.as_str() {
            "superseded" => "supersedes",
            other => other,
        };
        let mut prefix = format!("- [{category}] ");
        match (&obs.effective_from, &obs.effective_to) {
            (Some(from), Some(to)) => prefix.push_str(&format!("@effective[{from},{to}) ")),
            (Some(from), None) => prefix.push_str(&format!("@effective:{from} ")),
            (None, Some(_)) => return Err(DRAFT),
            _ => {}
        }
        prefix.push_str(&format!("{} #{}", obs.text.trim(), obs.provenance));
        let mut evidence = String::new();
        for source in &obs.sources {
            evidence.push_str(&format!(" src:[[{}]]", source.title.trim()));
            if let Some(at) = &source.at {
                evidence.push_str(if at.starts_with("p.") { " " } else { " @" });
                evidence.push_str(at);
            }
        }
        if let Some(place) = &obs.unsourced {
            evidence.push_str(&format!(" (unsourced - owner fiat, {})", place.trim()));
        }
        batch.push(Observation {
            prefix,
            evidence,
            date: obs.date,
        });
    }
    Ok(batch)
}

struct Line<'a> {
    number: usize,
    text: &'a str,
    author: &'a Value,
    write: &'a str,
    day: &'a str,
    stamp: String,
    id: String,
}

impl<'a> Line<'a> {
    fn read(row: &'a Value, raw: &[&'a str]) -> Result<Self> {
        let write = row["write_id"].as_str().ok_or(UNKNOWN)?;
        let (session, seq) = write.split_once('.').ok_or(UNKNOWN)?;
        if session.len() != 12
            || !is_lower_hex(session)
            || !seq.parse::<u32>().is_ok_and(|n| n > 0)
            || row["author"]["origin"].as_str() != Some("record")
        {
            return Err(UNKNOWN);
        }
        let number = row["loc"]["lines"][0]
            .as_u64()
            .and_then(|n| usize::try_from(n).ok())
            .ok_or(PARTIAL)?;
        let line = number
            .checked_sub(1)
            .and_then(|i| raw.get(i))
            .ok_or(PARTIAL)?;
        let id = line_id(line);
        if row["loc"]["line_id"].as_str() != Some(&id) {
            return Err(PARTIAL);
        }
        let (_, name) = row["author"]["actor"]
            .as_str()
            .and_then(|a| a.split_once(':'))
            .ok_or(UNKNOWN)?;
        let by = row["author"]["id"].as_str().ok_or(UNKNOWN)?;
        let day = row["written"].as_str().ok_or(UNKNOWN)?;
        Ok(Self {
            number,
            text: line,
            author: &row["author"],
            write,
            day,
            stamp: format!("(by:{name}@{by} {day})"),
            id,
        })
    }

    fn matches(&self, obs: &Observation) -> bool {
        let date = obs.date.as_deref().unwrap_or(self.day);
        self.text == format!("{} {}{} ({date})", obs.prefix, self.stamp, obs.evidence)
    }
}

fn find_match(
    batch: &[Observation],
    author: &Value,
    rows: &[Value],
    count: usize,
    text: &str,
    expected: &str,
) -> Result<Value> {
    let raw: Vec<_> = text.lines().collect();
    let new = rows[count..]
        .iter()
        .map(|row| Line::read(row, &raw))
        .collect::<Result<Vec<_>>>()?;
    let mut found = None;
    for (offset, candidate) in new.windows(batch.len()).enumerate() {
        let first = &candidate[0];
        if !candidate
            .iter()
            .zip(batch)
            .all(|(line, obs)| line.write == first.write && line.matches(obs))
        {
            continue;
        }
        // Count across the whole note, including the saved prefix. A write
        // with extra siblings, or a second candidate, is ambiguous.
        if found.is_some()
            || candidate
                .iter()
                .any(|line| line.author != author || line.day != first.day)
            || rows
                .iter()
                .filter(|r| r["write_id"].as_str() == Some(first.write))
                .count()
                != batch.len()
        {
            return Err(UNKNOWN);
        }
        // A later attempt can use the same text on a different revision.
        if batch.len() > 1 && (offset != 0 || !original_revision(text, &new, expected)) {
            return Err("batch does not follow the captured revision");
        }
        found = Some(candidate);
    }
    let matched = found.ok_or("revision changed without a unique matching append")?;
    let result = ObjectBuilder::new().field("status", "matched");
    let result = if let [line] = matched {
        result
            .field("line", line.number as u64)
            .field("line_id", line.id.as_str())
    } else {
        let written = matched
            .iter()
            .map(|line| {
                ObjectBuilder::new()
                    .field("line", line.number as u64)
                    .field("line_id", line.id.as_str())
                    .build()
            })
            .collect();
        result.field("written", Value::Array(written))
    };
    Ok(result.field("write_id", matched[0].write).build())
}

// A detailed read has no per-write parent checksum. Undo the contiguous
// run of new observations and check the original bytes, so even a relation
// or prose edit before an identical batch cannot pass as the captured call.
fn original_revision(text: &str, new: &[Line<'_>], expected: &str) -> bool {
    if new
        .windows(2)
        .any(|pair| pair[1].number != pair[0].number + 1)
    {
        return false;
    }
    let mut lines = text.split_inclusive('\n');
    let head: String = lines.by_ref().take(new[0].number - 1).collect();
    let tail: String = lines.skip(new.len()).collect();
    // insert_block may create the section, complete a final line and
    // separate the block from its heading or the next section.
    let eol = if text
        .split_once('\n')
        .is_some_and(|(first, _)| first.ends_with('\r'))
    {
        "\r\n"
    } else {
        "\n"
    };
    let heading = format!("## Observations{eol}{eol}");
    for mut before in [Some(head.as_str()), head.strip_suffix(&heading)]
        .into_iter()
        .flatten()
    {
        for _ in 0..=2 {
            for after in [Some(tail.as_str()), tail.strip_prefix(eol)]
                .into_iter()
                .flatten()
            {
                if note_checksum(format!("{before}{after}").as_bytes()) == expected {
                    return true;
                }
            }
            let Some(shorter) = before.strip_suffix(eol) else {
                break;
            };
            before = shorter;
        }
    }
    false
}
