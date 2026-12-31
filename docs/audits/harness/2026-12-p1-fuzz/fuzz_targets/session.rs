// Real portable tool dispatch and schema defaults on a disposable root.
use exo_access::Caller;
use exo_cli::SessionTools;
use exo_config::Config;
use exo_mcp::{CallContext, Catalog, RequestId, ToolError};
use exo_tools::Tools;
use serde_json::Value;
use std::path::Path;

pub struct Session {
    caller: Option<Caller>,
    tools: SessionTools<Tools>,
}

impl Session {
    pub fn new(root: &Path, actor: Option<&str>) -> Self {
        let config = Config::load(root).unwrap();
        let caller = actor.map(|id| {
            let principal = id.starts_with("agent:").then_some("person:alex");
            exo_access::caller_from_flags(&config.org, id, principal).unwrap()
        });
        let catalog = std::sync::Arc::new(Catalog::contract().unwrap());
        Self {
            caller,
            tools: SessionTools::new(catalog, root, config, Tools::new()),
        }
    }

    pub fn call(&mut self, name: &str, args: &Value) -> Result<Value, ToolError> {
        let Ok(exo_json::Value::Object(given)) = exo_json::parse(&args.to_string()) else {
            return Err(ToolError::invalid("arguments", "expected a JSON object"));
        };
        let context = CallContext {
            given: &given,
            client: None,
            protocol_version: None,
            request_id: &RequestId::Number(0),
        };
        let result = exo_mcp::session::run_tool(
            &mut self.tools,
            name,
            &given,
            self.caller.as_ref(),
            &context,
        )?;
        Ok(serde_json::from_str(&exo_json::to_string(&result)).unwrap())
    }
}

pub fn write(base: &Path, rel: &str, text: &str) {
    let path = base.join(rel);
    std::fs::create_dir_all(path.parent().unwrap()).unwrap();
    std::fs::write(path, text).unwrap();
}
