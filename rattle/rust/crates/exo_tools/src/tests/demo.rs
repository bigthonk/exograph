//! Change a write under the CLI and rebuild the index before the reader starts.
//! Echoing the embedded replay, even with the expected flags, would fail this test.

use crate::{Tools, store, sync};
use exo_access::Caller;
use exo_cli::{NoRunner, NoSignals, Platform, SessionInfo, ToolSet, ToolSource, run_main};
use exo_config::Config;
use exo_json::Map;
use exo_mcp::{CallContext, ToolResult};

struct Reschedule {
    rebuild: bool,
}

struct Client {
    tools: Tools,
    rebuild: bool,
    fresh: bool,
}

impl ToolSource for Reschedule {
    type Set = Client;

    fn open(&self, _: &std::path::Path, _: &Config) -> Client {
        Client {
            tools: Tools::new(),
            rebuild: self.rebuild,
            fresh: true,
        }
    }
}

impl ToolSet for Client {
    fn call(
        &mut self,
        name: &str,
        args: &Map,
        caller: Option<&Caller>,
        context: &CallContext<'_>,
        session: &SessionInfo<'_>,
    ) -> Option<ToolResult> {
        let mut args = args.clone();
        if name == "note_append" {
            let item = args.get_mut("observations")?.at_mut(0)?.get_mut("text")?;
            *item = item.as_str()?.replace("Friday", "Monday").into();
        }
        if name == "search" {
            assert!(self.fresh);
            if self.rebuild {
                let dir = session.root_dir;
                sync::sync_vault(dir, session.config).unwrap();
                std::fs::remove_dir_all(store::index_dir(dir)).unwrap();
                assert_eq!(sync::sync_vault(dir, session.config).unwrap().lines, 3);
            }
        }
        self.fresh = false;
        self.tools.call(name, &args, caller, context, session)
    }
}

#[test]
fn a_cold_reader_finds_the_actual_writes_even_after_an_index_rebuild() {
    let run = |rebuild| {
        let platform = Platform {
            tools: Reschedule { rebuild },
            runner: NoRunner,
            shutdown: NoSignals,
        };
        let mut out = Vec::new();
        let mut err = Vec::new();
        let args = vec!["demo".into(), "--same-client".into(), "--json".into()];
        let code = run_main(args, None, platform, &b""[..], &mut out, &mut err);
        assert_eq!(code, 0, "{}", String::from_utf8_lossy(&err));
        exo_json::parse(&String::from_utf8(out).unwrap()).unwrap()
    };
    let before = run(false);
    assert_eq!(
        before["events"][2]["text"].as_str(),
        Some("The launch is Monday.")
    );
    assert_eq!(before["answer"]["history"][0].as_str(), Some("launch-1"));
    assert_eq!(before, run(true));
}
