//! Replay a scripted handoff through the same validated calls as `exograph call`.
//! The script supplies the writes. A new session gets just the root and an identity.

use std::path::Path;

use exo_access::{Caller, Error, OsRandom, caller_from_flags};
use exo_config::init::{NewRoot, write_config};
use exo_json::{Map, ObjectBuilder, Value};
use exo_mcp::jsonrpc::RequestId;
use exo_mcp::{CallContext, ToolError, ToolResult};
use exo_write::fsio::{create_private_dir, random_hex};

use crate::serve::contract_catalog;
use crate::{OpenRoot, SessionTools, ToolSet, ToolSource, open_root};

// Rattle can only include files under src/. The integration test checks this
// against demo/memory/replay-v1.json. Discard the test answers before replay.
const FIXTURE: &str = include_str!("replay-v1.json");

fn access(error: Error) -> ToolError {
    crate::tools::tool_error(&error)
}

fn incomplete() -> ToolError {
    ToolError::internal("incomplete launch note in demo")
}

fn text(value: &Value) -> Result<&str, ToolError> {
    value.as_str().ok_or_else(incomplete)
}

struct Session<T: ToolSet> {
    tools: SessionTools<T>,
    caller: Caller,
}

fn session<S: ToolSource>(
    source: &S,
    root: &OpenRoot,
    actor: &str,
    owner: &str,
) -> Result<Session<S::Set>, ToolError> {
    let owner = actor.starts_with("agent:").then_some(owner);
    let caller = caller_from_flags(&root.config.org, actor, owner).map_err(access)?;
    let set = source.open(&root.dir, &root.config);
    let tools = SessionTools::new(
        contract_catalog().map_err(access)?,
        &root.dir,
        root.config.clone(),
        set,
    );
    Ok(Session { tools, caller })
}

impl<T: ToolSet> Session<T> {
    fn call(&mut self, name: &str, args: Map) -> ToolResult {
        let context = CallContext {
            given: &args,
            client: None,
            protocol_version: None,
            request_id: &RequestId::Number(0),
        };
        let mut run = || {
            exo_mcp::session::run_tool(&mut self.tools, name, &args, Some(&self.caller), &context)
        };
        // As in the Inspector, a tool panic ends the session. Return through
        // cleanup on builds that can unwind. Rattle aborts on panic.
        #[cfg(panic = "unwind")]
        {
            std::panic::catch_unwind(std::panic::AssertUnwindSafe(&mut run))
                .unwrap_or_else(|_| Err(ToolError::internal(&format!("tool {name} panicked"))))
        }
        #[cfg(not(panic = "unwind"))]
        run()
    }
}

fn record<S: ToolSource>(
    source: &S,
    dir: &Path,
    script: &Value,
    without_correction: bool,
) -> Result<(), ToolError> {
    let config = NewRoot {
        organisation: "demo".into(),
        person: "alice".into(),
        agents: vec!["scout".into(), "relay".into()],
        repos: vec![],
    };
    write_config(dir, &config.config_text().map_err(access)?).map_err(access)?;
    let root = open_root(dir).map_err(access)?;
    let vault = text(&script["vault"])?;
    let title = text(&script["title"])?;
    let checklist = &script["source"];
    let mut ids = Map::new();
    for event in script["events"].as_array().ok_or_else(incomplete)? {
        let target = event["supersedes"].as_str();
        if without_correction && target.is_some() {
            continue;
        }
        let mut writer = session(
            source,
            &root,
            text(&event["actor"])?,
            text(&script["owner"])?,
        )?;
        let mut args = Map::new();
        args.insert("vault", vault);
        args.insert("note", text(&script["note"])?);
        if ids.is_empty() {
            args.insert("title", title);
        } else {
            let read = writer.call("read", args.clone())?;
            args.insert("expected_checksum", text(&read["loc"]["checksum"])?);
        }
        let mut body = text(&event["text"])?.to_string();
        if let Some(target) = target {
            let id = text(ids.get(target).ok_or_else(incomplete)?)?;
            body.push_str(&format!(" [[{title}#^{id}]]"));
        }
        let mut observation = ObjectBuilder::new()
            .field("text", body)
            .field("category", text(&event["category"])?)
            .field("provenance", text(&event["provenance"])?);
        if let Some(place) = event["unsourced"].as_str() {
            observation = observation.field("unsourced", place);
        } else {
            let read = ObjectBuilder::new()
                .field("vault", vault)
                .field("note", text(&checklist["note"])?);
            writer.call("read", read.into_map())?;
            observation = observation.field("sources", event["sources"].clone());
        }
        args.insert("observations", vec![observation.build()]);
        let appended = writer.call("note_append", args)?;
        if ids.is_empty() {
            // Only immutable sources are seeded directly, after the first
            // append has created the private vault and its Git repository.
            let vault = root.dir.join("vaults").join(vault);
            let path = vault.join(text(&checklist["note"])?);
            let contents = text(&checklist["text"])?;
            std::fs::create_dir_all(vault.join("sources"))
                .and_then(|()| std::fs::write(path, contents))
                .map_err(|e| access(Error::io("seed demo checklist".into(), e)))?;
        }
        ids.insert(
            text(&event["id"])?,
            text(&appended["written"][0]["line_id"])?,
        );
    }
    Ok(())
}

fn alias(index: usize) -> String {
    format!("launch-{}", index + 1)
}

/// Recover the original sentence, dropping only the stamp and the optional
/// resolved pointer. Stable aliases follow file order, independent of the day.
fn event_from_line(note: &str, lines: &[Value], index: usize) -> ToolResult {
    let line = lines.get(index).ok_or_else(incomplete)?;
    let author = &line["author"];
    if author["origin"].as_str() != Some("record") {
        return Err(incomplete());
    }
    let category = text(&line["category"])?;
    let provenance = text(&line["provenance"])?;
    let number = line["loc"]["lines"][0].as_u64().ok_or_else(incomplete)?;
    let at = usize::try_from(number)
        .ok()
        .and_then(|n| n.checked_sub(1))
        .ok_or_else(incomplete)?;
    let (mut body, _) = note
        .lines()
        .nth(at)
        .and_then(|s| s.strip_prefix(&format!("- [{category}] ")))
        .and_then(|s| s.split_once(&format!(" #{provenance} ")))
        .ok_or_else(incomplete)?;
    let mut event = ObjectBuilder::new()
        .field("id", alias(index))
        .field("actor", text(&author["actor"])?)
        .field("kind", text(&author["kind"])?)
        .field("category", category)
        .field("provenance", provenance)
        .field_opt("unsourced", line["unsourced"].as_str());
    match line["pointers"].as_array().ok_or_else(incomplete)? {
        [] => {}
        [p] => {
            if p["resolved"].as_bool() != Some(true) || p["type"].as_str() != Some("supersedes") {
                return Err(incomplete());
            }
            let id = text(&p["line_id"])?;
            let target = lines
                .iter()
                .position(|l| l["loc"]["line_id"].as_str() == Some(id))
                .ok_or_else(incomplete)?;
            let pointer = format!(" [[{}#^{id}]]", text(&p["target"])?);
            body = body.strip_suffix(&pointer).ok_or_else(incomplete)?;
            event = event.field("supersedes", alias(target));
        }
        _ => return Err(incomplete()),
    }
    let mut sources = Vec::new();
    for citation in line["sources"].as_array().ok_or_else(incomplete)? {
        if citation["resolved"].as_bool() != Some(true) {
            return Err(incomplete());
        }
        sources.push(
            ObjectBuilder::new()
                .field("title", text(&citation["target"])?)
                .build(),
        );
    }
    Ok(event
        .field("text", body)
        .field_if(!sources.is_empty(), "sources", sources)
        .build())
}

/// The reader searches afresh, reads the entire note, and follows the citation.
/// Nothing from the writer's read set or line-id table crosses the handoff.
fn recall<S: ToolSource>(source: &S, dir: &Path, reader: &str, owner: &str) -> ToolResult {
    let mut client = session(source, &open_root(dir).map_err(access)?, reader, owner)?;
    let query = ObjectBuilder::new()
        .field("scope", vec!["notes"])
        .field("query", "launch");
    let search = client.call("search", query.into_map())?;
    let loc = &search["hits"][0]["loc"];
    let vault = text(&loc["vault"])?;
    let read = ObjectBuilder::new()
        .field("vault", vault)
        .field("note", text(&loc["note"])?)
        .field("verbosity", "detailed");
    let note = client.call("read", read.into_map())?;
    let path = text(&note["loc"]["note"])?;
    let body = text(&note["text"])?;
    let title = exo_vault::parse_note(path, body.as_bytes(), &[]).title;
    let lines = note["lines"].as_array().ok_or_else(incomplete)?;
    let mut events = Vec::new();
    let mut history = Vec::new();
    let mut current = None;
    let mut reason = None;
    let mut citation = None;
    for (index, line) in lines.iter().enumerate() {
        let event = event_from_line(body, lines, index)?;
        if citation.is_none() {
            citation = line["sources"][0]["target"].as_str();
        }
        if reason.is_none() && event["provenance"].as_str() == Some("inferred") {
            reason = Some(alias(index));
        }
        if line["superseded_by"][0].is_object() {
            history.push(alias(index));
        } else if event["provenance"].as_str() == Some("stated") {
            if current.is_some()
                || event["kind"].as_str() != Some("human")
                || event["actor"].as_str() != Some(owner)
            {
                return Err(incomplete());
            }
            current = Some(alias(index));
        }
        events.push(event);
    }
    let reason = reason.ok_or_else(incomplete)?;
    let citation = citation.ok_or_else(incomplete)?;
    let read = ObjectBuilder::new()
        .field("vault", vault)
        .field("note", citation);
    let evidence = client.call("read", read.into_map())?;
    let checklist = ObjectBuilder::new()
        .field("note", text(&evidence["loc"]["note"])?)
        .field("title", citation)
        .field("text", text(&evidence["text"])?)
        .build();
    let answer = ObjectBuilder::new()
        .field("current", current.ok_or_else(incomplete)?)
        .field("history", history)
        .field("unconfirmed", vec![reason])
        .build();
    Ok(ObjectBuilder::new()
        .field("vault", vault)
        .field("note", path)
        .field("title", title)
        .field("events", events)
        .field("source", checklist)
        .field("answer", answer)
        .build())
}

fn cleanup(dir: &Path, result: ToolResult) -> ToolResult {
    if let Err(error) = std::fs::remove_dir_all(dir) {
        let cleanup = format!("remove demo root {}", dir.display());
        let context = match result {
            Err(original) => format!("{}\nAlso failed to {cleanup}", original.message),
            Ok(_) => cleanup,
        };
        return Err(access(Error::io(context, error)));
    }
    result
}

pub(crate) fn replay<S: ToolSource>(
    source: &S,
    same_client: bool,
    without_correction: bool,
) -> ToolResult {
    let mut script = exo_json::parse(FIXTURE).map_err(|_| incomplete())?;
    script
        .as_object_mut()
        .ok_or_else(incomplete)?
        .remove("expected");
    let reader = text(&script[if same_client { "writer" } else { "reader" }])?;
    let owner = text(&script["owner"])?;
    let suffix = random_hex(&mut OsRandom, 16).map_err(|e| {
        let message = match e {
            exo_write::Error::Internal(message) => message,
            other => other.to_string(),
        };
        ToolError::new("internal", &format!("name demo root: {message}"))
    })?;
    let dir = std::env::temp_dir().join(format!("exograph-demo-{suffix}"));
    create_private_dir(&dir).map_err(|e| access(Error::io("create demo root".into(), e)))?;
    let result = record(source, &dir, &script, without_correction)
        .and_then(|()| recall(source, &dir, reader, owner));
    let mut replay = cleanup(&dir, result)?;
    let output = replay.as_object_mut().ok_or_else(incomplete)?;
    for key in ["version", "client_label", "owner", "writer", "question"] {
        output.insert(key, script[key].clone());
    }
    output.insert("reader", reader);
    Ok(replay)
}

pub(crate) fn story(replay: &Value) -> Result<String, ToolError> {
    let mut story = format!(
        "{} · offline · temporary root removed\n",
        text(&replay["client_label"])?
    );
    let events = replay["events"].as_array().ok_or_else(incomplete)?;
    for event in events {
        story.push_str(&format!(
            "  {} ({})  {}\n",
            text(&event["actor"])?,
            text(&event["provenance"])?,
            text(&event["text"])?
        ));
    }
    story.push_str(&format!(
        "\nFresh session for {} · no transcript\n{}\n",
        text(&replay["reader"])?,
        text(&replay["question"])?
    ));
    let answer = &replay["answer"];
    let find = |id: &Value| {
        events
            .iter()
            .find(|e| &e["id"] == id)
            .ok_or_else(incomplete)
    };
    let decision = find(&answer["current"])?;
    let current = text(&decision["id"])?;
    story.push_str(&format!(
        "Current      {} Stated by Alice [{current}]\n",
        text(&decision["text"])?
    ));
    for id in answer["history"].as_array().ok_or_else(incomplete)? {
        let old = find(id)?;
        story.push_str(&format!(
            "History      {} [{}] Replaced by [{current}]\n",
            text(&old["text"])?,
            text(id)?
        ));
    }
    let reason = find(&answer["unconfirmed"][0])?;
    story.push_str(&format!(
        "Unconfirmed  {} ({}, {}, {})\n",
        text(&reason["text"])?,
        text(&reason["actor"])?,
        text(&reason["provenance"])?,
        text(&reason["id"])?
    ));
    story.push_str(&format!(
        "Source       {}/{}\n",
        text(&replay["vault"])?,
        text(&replay["note"])?
    ));
    let source = &replay["source"];
    let evidence = text(&source["text"])?
        .lines()
        .last()
        .ok_or_else(incomplete)?;
    story.push_str(&format!(
        "Evidence     {} — “{evidence}” Alice gave no reason.\n",
        text(&source["title"])?
    ));
    Ok(story)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::NoTools;
    use exo_config::Config;
    use std::path::PathBuf;
    use std::sync::Mutex;

    #[derive(Default)]
    struct RefuseWrites(Mutex<PathBuf>);

    impl ToolSource for RefuseWrites {
        type Set = NoTools;

        fn open(&self, dir: &Path, _: &Config) -> NoTools {
            *self.0.lock().unwrap() = dir.to_path_buf();
            NoTools
        }
    }

    #[test]
    fn a_refused_write_still_removes_the_root() {
        let tools = RefuseWrites::default();
        let error = replay(&tools, false, false).unwrap_err();
        assert!(error.message.contains("note_append"));
        let dir = tools.0.lock().unwrap();
        assert!(dir.is_absolute());
        assert!(!dir.exists());
    }

    #[test]
    fn a_cleanup_failure_preserves_the_original_error_and_path() {
        let dir = crate::tests::temp_dir("cleanup");
        let missing = dir.join("missing");
        let error = cleanup(&missing, Err(ToolError::internal("append failed"))).unwrap_err();
        assert!(error.message.contains("append failed"));
        assert!(error.message.contains(&missing.display().to_string()));
        std::fs::remove_dir(dir).unwrap();
    }
}
