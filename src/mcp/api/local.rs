//! `exograph ui`: the web UI for one person on their own machine.
//!
//! ```text
//! exograph ui [--root <dir>] [--as person:<name>] [--port <port>] [--open]
//! ├── binds 127.0.0.1 only: there is no flag to serve another address
//! ├── makes a token at start, from the operating system's random source, kept in
//! │   memory only; prints the link that carries it (http://127.0.0.1:<port>/#token=...)
//! ├── the UI's pages        no token (they hold no data); Host and Origin checked
//! ├── /api/*                Authorization: Bearer <that token>, else 401; then the
//! │                         Host and Origin rule; then the call, as the person
//! └── the indexer thread, as `exograph serve` runs it
//! ```
//!
//! The caller is the person the server was started as, identity `local` (contract
//! 7.4): the same caller `exograph serve --as person:<name>` gives a stdio client. The
//! token keeps out other users of the machine and other pages of the browser, who can
//! reach a loopback port but cannot read this process's output; the person's own
//! programs could read the root anyway. The link puts the token after `#`, which a
//! browser never sends to a server or in a `Referer`; the UI moves it into the tab's
//! session storage and takes it out of the address bar.
//!
//! As over stdio, the server never commits to a vault's git (contract 7.7): that is
//! hosted mode's. `exograph.toml` is read again for every API request, so a person who
//! is no longer in it is refused at the next one.

use std::net::{Ipv4Addr, SocketAddr};
use std::path::{Path, PathBuf};
use std::sync::Arc;

use http::{Request, Response, StatusCode};
use hyper::body::Incoming;
use subtle::ConstantTimeEq as _;

use super::super::commits::Pending;
use super::super::http::{
    AllowedHost, Body, ConnectionLimits, Handle, RequestAccess, accept_loop, bearer, hosts_served,
    json_response, refused_host_or_foreign_origin, text, unauthorized,
};
use super::super::server::{
    CALLS_GRACE, CallSlots, Stop, close_running, log, mcp_tools, start_background,
};
use super::super::{Ctx, without_root_paths};
use super::{Api, ApiCaller, Mode, is_api, is_page, log_ui_build, page};
use crate::access::{Caller, reach};
use crate::error::{Error, Result};
use crate::store::{Config, Root};
use crate::util::{random_hex, sha256};

/// The port `exograph ui` listens on when `--port` is not given. When it is taken, the
/// system picks a free one, and the link printed says which.
pub const DEFAULT_UI_PORT: u16 = 4747;
/// The prefix of a token `exograph ui` makes; 64 hex digits (32 random bytes) follow.
pub const UI_TOKEN_PREFIX: &str = "exgui_";

/// How `exograph ui` was asked to run.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct UiOptions {
    /// `--port`: `Some(0)` lets the system pick one. `None`: [`DEFAULT_UI_PORT`], or a
    /// free port when that is taken.
    pub port: Option<u16>,
    /// `--open`: open the link in the default browser.
    pub open: bool,
}

/// The state every connection of `exograph ui` shares.
struct Local {
    api: Api,
    root_dir: PathBuf,
    caller: Caller,
    /// The SHA-256 of the token: requests are compared with it in constant time.
    token_sha256: [u8; 32],
    hosts: Vec<AllowedHost>,
    /// Writes take its lock one at a time, as hosted writes do; nothing commits.
    pending: Arc<Pending>,
}

impl Local {
    async fn route(&self, request: Request<Incoming>) -> Response<Body> {
        let path = request.uri().path();
        if is_page(path) {
            return page(&request, &self.hosts);
        }
        if !is_api(path) {
            // No MCP endpoint and no credentials here: those are `serve`'s.
            return text(StatusCode::NOT_FOUND, "not found\n");
        }
        let good = bearer(&request)
            .is_some_and(|token| bool::from(sha256(token.as_bytes()).ct_eq(&self.token_sha256)));
        if !good {
            return unauthorized();
        }
        if let Some(refused) = refused_host_or_foreign_origin(&request, &self.hosts) {
            return refused;
        }
        let root_dir = self.root_dir.clone();
        let config = tokio::task::spawn_blocking(move || Config::load(&root_dir))
            .await
            .unwrap_or_else(|join| Err(Error::internal(format!("reading the config: {join}"))));
        let config = match config {
            Ok(config) => config,
            Err(e) => {
                log(format!("cannot read exograph.toml, refusing requests: {e}"));
                return json_response(
                    StatusCode::SERVICE_UNAVAILABLE,
                    &Error::internal("the server's config cannot be read").to_json(),
                );
            }
        };
        if let Err(e) = reach(&config, &self.caller.chain) {
            let refused = Error::refused(format!(
                "{} may no longer act under exograph.toml: {e}",
                self.caller.actor()
            ));
            return json_response(
                StatusCode::FORBIDDEN,
                &without_root_paths(&self.api.root, refused).to_json(),
            );
        }
        let caller = ApiCaller {
            session: "local".to_string(),
            access: RequestAccess::new(self.caller.clone(), Arc::new(config), self.pending.clone()),
            mode: Mode::Local,
            recheck: super::events::Recheck::Local {
                root_dir: self.root_dir.clone(),
                caller: self.caller.clone(),
            },
        };
        self.api.handle(request, caller).await
    }
}

/// Checks that `caller` is one person acting alone, as `exograph ui` must be: the UI
/// writes with human provenance, and only a person's own session may claim it.
pub fn check_ui_caller(caller: &Caller) -> Result<()> {
    if caller.chain.identities().len() == 1 && caller.actor().is_person() {
        Ok(())
    } else {
        Err(Error::invalid(
            "as",
            format!(
                "the web UI acts as one person (--as person:<name>), not as {}; an agent \
                 connects through `exograph serve`",
                caller.chain
            ),
        ))
    }
}

/// Serves the web UI on loopback for `caller` until SIGTERM or SIGINT, then waits for
/// its calls as `exograph serve` does and exits.
pub fn serve_ui(root: Root, caller: Caller, options: &UiOptions) -> Result<()> {
    check_ui_caller(&caller)?;
    let tools = Arc::new(mcp_tools()?);
    let token = format!(
        "{UI_TOKEN_PREFIX}{}",
        random_hex(32).map_err(|e| Error::io("make the UI's token", e))?
    );
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .map_err(|e| Error::io("start the async runtime", e))?;
    let mut stop = {
        let _inside = runtime.enter();
        Stop::listen()?
    };
    let listener = runtime.block_on(bind(options.port))?;
    let local = listener
        .local_addr()
        .map_err(|e| Error::io("read the listening address", e))?;
    let ctx = Ctx::open_as(root.clone(), None, true)?;
    let background = start_background(root.clone(), ctx)?;
    let role = crate::mcp::server::lock(&background.shared).role.as_str();
    log_ui_build();
    let base_url = format!("http://{local}/");
    let link = format!("{base_url}#token={token}");
    log(format!(
        "serving {} to {} as {role} at {base_url}",
        root.dir().display(),
        caller.actor()
    ));
    log(format!("open this link to use the UI: {link}"));
    let opened = options.open.then(|| open_in_browser(&link));

    let server = Arc::new(Local {
        api: Api::new(
            root.clone(),
            background.shared.clone(),
            background.signal.clone(),
            background.calls.clone(),
            Arc::new(CallSlots::default()),
            tools,
        ),
        root_dir: root.dir().to_path_buf(),
        caller,
        token_sha256: sha256(token.as_bytes()),
        hosts: hosts_served(local.ip(), &[]),
        pending: Arc::new(Pending::default()),
    });
    let stopped = background.calls.clone();
    let handle: Handle = Arc::new(move |request, _peer| {
        let server = server.clone();
        let stopped = stopped.clone();
        Box::pin(async move {
            if stopped.closing() {
                return text(StatusCode::SERVICE_UNAVAILABLE, "the server is stopping");
            }
            server.route(request).await
        })
    });
    runtime.block_on(stop.run_until(accept_loop(
        listener,
        ConnectionLimits::serving(false),
        handle,
    )));
    if let Some(Some(file)) = opened {
        let _ = std::fs::remove_file(file);
    }
    close_running(&runtime, &root, &background.calls, CALLS_GRACE);
    background.stop();
    runtime.shutdown_background();
    Ok(())
}

/// Listens on 127.0.0.1 at `port`; without one at [`DEFAULT_UI_PORT`], or at a port the
/// system picks when that one is taken.
async fn bind(port: Option<u16>) -> Result<tokio::net::TcpListener> {
    let at = |port: u16| SocketAddr::from((Ipv4Addr::LOCALHOST, port));
    match port {
        Some(port) => tokio::net::TcpListener::bind(at(port))
            .await
            .map_err(|e| Error::io(format!("listen on {}", at(port)), e)),
        None => match tokio::net::TcpListener::bind(at(DEFAULT_UI_PORT)).await {
            Ok(listener) => Ok(listener),
            Err(e) if e.kind() == std::io::ErrorKind::AddrInUse => {
                log(format!(
                    "port {DEFAULT_UI_PORT} is taken; listening on a free port instead"
                ));
                tokio::net::TcpListener::bind(at(0))
                    .await
                    .map_err(|e| Error::io("listen on 127.0.0.1", e))
            }
            Err(e) => Err(Error::io(format!("listen on {}", at(DEFAULT_UI_PORT)), e)),
        },
    }
}

/// Opens `link` in the default browser, and says so; the file it opened through, to
/// remove when the server stops. The link is not put on a command line, where other
/// users of the machine could read it (`ps`): it goes into a page only its owner may
/// read, which sends the browser on to it, and that page is what is opened.
fn open_in_browser(link: &str) -> Option<PathBuf> {
    let file = match write_redirect(&std::env::temp_dir(), link) {
        Ok(file) => file,
        Err(e) => {
            log(format!(
                "could not open a browser: {e}; open the link above"
            ));
            return None;
        }
    };
    let launched = opener(&file)
        .stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::null())
        .spawn();
    if launched.is_err() {
        log("could not open a browser; open the link above");
    }
    Some(file)
}

/// The command that opens `file` in the default browser on this system.
fn opener(file: &Path) -> std::process::Command {
    let mut command = if cfg!(target_os = "macos") {
        std::process::Command::new("open")
    } else if cfg!(windows) {
        let mut command = std::process::Command::new("cmd");
        command.args(["/C", "start", ""]);
        command
    } else {
        std::process::Command::new("xdg-open")
    };
    command.arg(file);
    command
}

/// Writes a page under `dir` that sends a browser on to `link`, readable by its owner
/// only (0600 on Unix), under a name no one can guess or have made first.
fn write_redirect(dir: &Path, link: &str) -> std::io::Result<PathBuf> {
    use std::io::Write as _;
    let file = dir.join(format!("exograph-ui-{}.html", random_hex(8)?));
    let escaped = link
        .replace('&', "&amp;")
        .replace('"', "&quot;")
        .replace('<', "&lt;")
        .replace('>', "&gt;");
    let page = format!(
        "<!doctype html>\n<meta charset=\"utf-8\">\n<meta name=\"referrer\" content=\"no-referrer\">\n\
         <meta http-equiv=\"refresh\" content=\"0;url={escaped}\">\n<title>Exograph</title>\n\
         <p><a href=\"{escaped}\">Open Exograph</a></p>\n"
    );
    let mut out = crate::util::new_private_file(&file)?;
    out.write_all(page.as_bytes())?;
    Ok(file)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::access::Chain;

    #[test]
    fn the_ui_acts_as_one_person_only() {
        let as_ = |chain: &str| Caller::local(Chain::parse(chain).unwrap());
        assert!(check_ui_caller(&as_("person:alice")).is_ok());
        for refused in [
            "agent:juno",
            "person:alice > agent:alice-assistant",
            "person:bob > agent:ledger-bot",
        ] {
            let error = check_ui_caller(&as_(refused)).unwrap_err();
            assert_eq!(error.code(), "invalid_argument", "{refused}");
        }
    }

    #[test]
    fn the_redirect_page_is_private_and_escapes_the_link() {
        let dir = tempfile::tempdir().unwrap();
        let link = "http://127.0.0.1:4747/#token=exgui_ab\"<script>";
        let file = write_redirect(dir.path(), link).unwrap();
        let page = std::fs::read_to_string(&file).unwrap();
        assert!(page.contains("url=http://127.0.0.1:4747/#token=exgui_ab&quot;&lt;script&gt;"));
        assert!(!page.contains("<script>"));
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt as _;
            let mode = std::fs::metadata(&file).unwrap().permissions().mode();
            assert_eq!(mode & 0o777, 0o600);
        }
        // Another one never reuses the name.
        assert_ne!(write_redirect(dir.path(), link).unwrap(), file);
    }

    #[test]
    fn without_a_port_the_default_is_tried_and_a_taken_one_falls_back() {
        let runtime = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .unwrap();
        runtime.block_on(async {
            let any = bind(Some(0)).await.unwrap();
            let port = any.local_addr().unwrap().port();
            assert!(any.local_addr().unwrap().ip().is_loopback());
            // A port asked for by name that is taken is an error, not another port.
            assert!(bind(Some(port)).await.is_err());
            // Without --port, a taken default gives some other loopback port.
            let held = std::net::TcpListener::bind((Ipv4Addr::LOCALHOST, DEFAULT_UI_PORT));
            let fallback = bind(None).await.unwrap();
            assert!(fallback.local_addr().unwrap().ip().is_loopback());
            if held.is_ok() {
                assert_ne!(fallback.local_addr().unwrap().port(), DEFAULT_UI_PORT);
            }
        });
    }
}
