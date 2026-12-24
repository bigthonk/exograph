//! One person on loopback. The server authenticates requests with the token digest.
//! With `--open`, a private redirect page holds the link until shutdown or launch failure.
use super::Inspector;
use crate::serve::{CliHost, Log, Shutdown, StderrLog, contract_catalog, server_info};
use crate::{BrowserOpener, OpenRoot, Platform, Runner, ToolSet, ToolSource};
use exo_access::{Caller, Error, OsRandom, Result};
use exo_http::Server;
use exo_mcp::http::{Hosted, Settings};
use std::net::{Ipv4Addr, SocketAddr};
use std::sync::Arc;

const DEFAULT_PORT: u16 = 4747;

pub(crate) struct Local {
    pub caller: Caller,
    pub digest: [u8; 32],
}

fn bind(port: Option<u16>) -> Result<Server> {
    let addr = SocketAddr::from((Ipv4Addr::LOCALHOST, port.unwrap_or(DEFAULT_PORT)));
    match Server::bind(addr) {
        Ok(server) => Ok(server),
        Err(e) if port.is_none() && e.kind() == std::io::ErrorKind::AddrInUse => {
            StderrLog.line("port 4747 is taken; listening on a free port instead");
            Server::bind(SocketAddr::from((Ipv4Addr::LOCALHOST, 0)))
                .map_err(|e| Error::io(format!("listen on {}", Ipv4Addr::LOCALHOST), e))
        }
        Err(e) => Err(Error::io(format!("listen on {addr}"), e)),
    }
}

pub(crate) fn serve<S: ToolSource, R: Runner, D: Shutdown>(
    root: OpenRoot,
    caller: Caller,
    port: Option<u16>,
    open: bool,
    platform: Platform<S, R, D>,
) -> Result<()> {
    if caller.chain.len() != 1 || !caller.actor().is_person() {
        return Err(Error::invalid(
            "as",
            format!(
                "the web UI acts as one person (--as person:<name>), not as {}; an agent connects through `exograph serve`",
                caller.chain
            ),
        ));
    }
    let Platform {
        tools: source,
        runner,
        mut shutdown,
    } = platform;
    shutdown.listen()?;
    let server = bind(port)?;
    let addr = server.local_addr();
    let host = CliHost::new(
        &root.dir,
        &root.config,
        contract_catalog()?,
        source,
        StderrLog,
    );
    let settings = Settings::contract(server_info(), addr.ip(), &[]);
    let hosted = Arc::new(Hosted::new(host, settings));
    let source = &hosted.host().source;
    let token = format!(
        "exgui_{}",
        exo_write::fsio::random_hex(&mut OsRandom, 32)
            .map_err(|e| Error::internal(e.to_string()))?
    );
    let digest = exo_hash::sha256(token.as_bytes());
    source.start_serving(&root.dir, &root.config, &hosted.host().follow);
    let role = source.open(&root.dir, &root.config).role();
    let actor = caller.actor().to_string();
    let handler = Inspector::new(hosted.clone(), Some(Local { caller, digest }));
    StderrLog.line(&format!(
        "serving {} to {actor} as {role} at http://{addr}/",
        root.dir.display()
    ));
    let link = format!("http://{addr}/#token={token}");
    StderrLog.line(&format!("open this link to use the UI: {link}"));
    let file = if open {
        open_browser(&link, runner.browser_opener(), &std::env::temp_dir())
    } else {
        None
    };
    drop(link);
    drop(token);
    let stopping = hosted.clone();
    let stopper = server.stopper();
    std::thread::spawn(move || {
        if let Some(name) = shutdown.wait() {
            StderrLog.line(&format!("{name}: stopping"));
            stopping.shutdown(&stopper);
        }
    });
    server.serve(exo_http::Config::contract(false), Arc::new(handler));
    if let Some(file) = file {
        let _ = std::fs::remove_file(file);
    }
    crate::events::flush();
    source.stop_serving();
    Ok(())
}

// Rattle's std has no process launcher. Cargo builds can use the platform opener.
// The file name, never the secret, is passed to the process.
#[cfg(feature = "browser")]
fn open_browser(
    link: &str,
    opener: Option<BrowserOpener>,
    dir: &std::path::Path,
) -> Option<std::path::PathBuf> {
    use std::io::Write;
    let Some(opener) = opener else {
        StderrLog.line("this build cannot launch a browser; open the link above");
        return None;
    };
    let name = match exo_write::fsio::random_hex(&mut OsRandom, 8) {
        Ok(name) => name,
        Err(e) => {
            StderrLog.line(&format!(
                "could not open a browser: {e}; open the link above"
            ));
            return None;
        }
    };
    let path = dir.join(format!("exograph-ui-{name}.html"));
    let mut file = match exo_write::fsio::new_private_file(&path) {
        Ok(file) => file,
        Err(e) => {
            StderrLog.line(&format!(
                "could not open a browser: {e}; open the link above"
            ));
            return None;
        }
    };
    let write_page = || -> std::io::Result<()> {
        // The URL consists only of the server's socket address and a hex token.
        writeln!(
            file,
            "<!doctype html><meta charset=\"utf-8\"><meta name=\"referrer\" content=\"no-referrer\"><meta http-equiv=\"refresh\" content=\"0;url={link}\"><title>Exograph</title><a href=\"{link}\">Open Exograph</a>"
        )?;
        drop(file);
        Ok(())
    };
    if let Err(e) = write_page() {
        let _ = std::fs::remove_file(path);
        StderrLog.line(&format!(
            "could not open a browser: {e}; open the link above"
        ));
        return None;
    }
    if opener(&path).is_err() {
        let _ = std::fs::remove_file(path);
        StderrLog.line("could not open a browser; open the link above");
        return None;
    }
    // A successful opener may exit before the browser reads the redirect.
    // Keep the page private and available until the local server stops.
    Some(path)
}

#[cfg(not(feature = "browser"))]
fn open_browser(
    _link: &str,
    _opener: Option<BrowserOpener>,
    _dir: &std::path::Path,
) -> Option<std::path::PathBuf> {
    StderrLog.line("this build cannot launch a browser; open the link above");
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_build_without_an_opener_leaves_no_redirect() {
        let dir = crate::tests::temp_dir("no-opener");
        assert!(open_browser("link", crate::NoRunner.browser_opener(), &dir).is_none());
        // Removing an empty directory would fail if a token page were left behind.
        std::fs::remove_dir(dir).unwrap();
    }

    #[test]
    fn only_an_implicit_port_can_fall_back() {
        let any = bind(Some(0)).unwrap();
        assert!(any.local_addr().ip().is_loopback());
        assert!(bind(Some(any.local_addr().port())).is_err());
        let _held = bind(Some(DEFAULT_PORT));
        assert_ne!(bind(None).unwrap().local_addr().port(), DEFAULT_PORT);
    }
}
