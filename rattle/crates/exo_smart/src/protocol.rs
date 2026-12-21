//! git protocol version 2 (gitprotocol-v2) over smart HTTP: the capability
//! advertisement, `ls-refs` and `fetch`.

use crate::FetchError;
use crate::pktline::{DELIM, FLUSH, MAX_PKT, Pkt, PktReader, pkt_line, text};
use std::io::{Read, Write};

/// Most refs one `ls-refs` may list, and most bytes of a ref name.
pub const MAX_REFS: usize = 1_000_000;
const MAX_REF_NAME: usize = 4096;
/// Most bytes of ref names and targets one `ls-refs` may list.
pub const MAX_REFS_BYTES: usize = 64 << 20;
/// Most capability lines in an advertisement.
const MAX_CAPABILITIES: usize = 1000;
/// Most pkt-lines in a fetch response that carry no pack data (section lines,
/// progress, empty band-1 lines).
const MAX_OTHER_LINES: usize = 1_000_000;

/// Whether `name` may be a ref name or a symref target as listed: 1 to 4096 bytes, no
/// control characters. Part 6 checks names against git's rules before writing them.
fn is_listable_name(name: &str) -> bool {
    !name.is_empty() && name.len() <= MAX_REF_NAME && !name.bytes().any(|c| c < b' ' || c == 0x7f)
}

/// What the server advertised.
#[derive(Debug, Default)]
pub struct Capabilities {
    /// `ls-refs=unborn`: the server can name an unborn HEAD's branch.
    pub unborn: bool,
    /// The server listed `object-format`, so requests name it too.
    pub object_format: bool,
}

/// A ref the server listed.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct RemoteRef {
    pub name: String,
    /// 40 lower-case hex digits, or None for an unborn HEAD.
    pub oid: Option<String>,
    /// The ref this one is a symbolic ref to (`HEAD` to a branch).
    pub symref_target: Option<String>,
    /// For an annotated tag, the object it peels to.
    pub peeled: Option<String>,
}

fn protocol(why: &str) -> FetchError {
    FetchError::Protocol(why.to_string())
}

/// A SHA-1 object id in lower-case hex.
pub fn is_oid(s: &str) -> bool {
    s.len() == 40
        && s.bytes()
            .all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c))
}

/// Reads the advertisement of `GET info/refs?service=git-upload-pack`: the optional
/// `# service=` line and flush (smart HTTP), then `version 2` and the capabilities.
pub fn capabilities<R: Read>(body: R) -> Result<Capabilities, FetchError> {
    let mut r = PktReader::new(body);
    let mut first = r.expect()?;
    if let Pkt::Data(d) = &first {
        if text(d)? == "# service=git-upload-pack" {
            if r.expect()? != Pkt::Flush {
                return Err(protocol("no flush after the service line"));
            }
            first = r.expect()?;
        }
    }
    let version_2 = match &first {
        Pkt::Data(d) => text(d)? == "version 2",
        _ => return Err(protocol("an empty advertisement")),
    };
    if !version_2 {
        return Err(FetchError::Unsupported(
            "the server does not speak git protocol version 2".to_string(),
        ));
    }
    let mut caps = Capabilities::default();
    let mut ls_refs = false;
    let mut fetch = false;
    let mut lines = 0;
    loop {
        let line = match r.expect()? {
            Pkt::Flush => break,
            Pkt::Data(d) => text(&d)?.to_string(),
            _ => return Err(protocol("a delimiter in the advertisement")),
        };
        lines += 1;
        if lines > MAX_CAPABILITIES {
            return Err(FetchError::TooLarge(
                "the advertisement has too many lines".to_string(),
            ));
        }
        let (key, value) = match line.find('=') {
            Some(i) => (&line[..i], Some(&line[i + 1..])),
            None => (line.as_str(), None),
        };
        match key {
            "ls-refs" => {
                ls_refs = true;
                caps.unborn = value.is_some_and(|v| v.split(' ').any(|f| f == "unborn"));
            }
            "fetch" => fetch = true,
            "object-format" => {
                caps.object_format = true;
                if value != Some("sha1") {
                    return Err(FetchError::Unsupported(
                        "the repository names its objects with SHA-256, and this build reads SHA-1 repositories only"
                            .to_string(),
                    ));
                }
            }
            _ => {}
        }
    }
    if !ls_refs || !fetch {
        return Err(FetchError::Unsupported(
            "the server does not offer ls-refs and fetch".to_string(),
        ));
    }
    Ok(caps)
}

/// The start of a command request: `command=`, the agent, the object format if the
/// server lists one, and the delimiter.
fn command(name: &str, caps: &Capabilities) -> Vec<u8> {
    let mut out = pkt_line(&format!("command={name}"));
    out.extend(pkt_line(&format!(
        "agent={}",
        crate::http::USER_AGENT.replace(' ', "-")
    )));
    if caps.object_format {
        out.extend(pkt_line("object-format=sha1"));
    }
    out.extend_from_slice(DELIM);
    out
}

/// The `ls-refs` request for refs under `prefixes` (and `HEAD`), with symrefs and peeled
/// tags.
pub fn ls_refs_request(prefixes: &[&str], caps: &Capabilities) -> Vec<u8> {
    let mut out = command("ls-refs", caps);
    out.extend(pkt_line("symrefs"));
    out.extend(pkt_line("peel"));
    if caps.unborn {
        out.extend(pkt_line("unborn"));
    }
    // With prefixes, the server lists only what they match, so HEAD is asked for too.
    if !prefixes.is_empty() {
        out.extend(pkt_line("ref-prefix HEAD"));
    }
    for p in prefixes {
        out.extend(pkt_line(&format!("ref-prefix {p}")));
    }
    out.extend_from_slice(FLUSH);
    out
}

/// Most bytes in a ref prefix: the length, `ref-prefix ` (11 bytes), the prefix and a
/// newline fill at most one pkt-line.
pub const MAX_PREFIX: usize = MAX_PKT - 4 - 11 - 1;

/// Whether `prefix` can be sent: not empty, at most `MAX_PREFIX` bytes, no space or
/// control character.
pub fn is_prefix(prefix: &str) -> bool {
    if prefix.is_empty() || prefix.len() > MAX_PREFIX {
        return false;
    }
    !prefix.bytes().any(|c| c <= b' ' || c == 0x7f)
}

/// Reads an `ls-refs` response: one line per ref, then a flush.
pub fn ls_refs_response<R: Read>(body: R) -> Result<Vec<RemoteRef>, FetchError> {
    ls_refs_response_within(body, MAX_REFS, MAX_REFS_BYTES)
}

/// `ls_refs_response` with other limits, for tests.
pub(crate) fn ls_refs_response_within<R: Read>(
    body: R,
    max_refs: usize,
    max_bytes: usize,
) -> Result<Vec<RemoteRef>, FetchError> {
    let mut r = PktReader::new(body);
    let mut refs = Vec::new();
    let mut bytes = 0usize;
    loop {
        let data = match r.expect()? {
            Pkt::Flush => return Ok(refs),
            Pkt::Data(d) => d,
            _ => return Err(protocol("a delimiter in ls-refs")),
        };
        if refs.len() == max_refs {
            return Err(FetchError::TooLarge(
                "the server lists too many refs".to_string(),
            ));
        }
        let line = text(&data)?;
        let mut words = line.split(' ');
        let id = words.next().unwrap_or("");
        let name = words.next().unwrap_or("");
        let oid = if id == "unborn" {
            None
        } else if is_oid(id) {
            Some(id.to_string())
        } else {
            return Err(protocol("an ls-refs line without an object id"));
        };
        if !is_listable_name(name) {
            return Err(protocol("an ls-refs line with a bad ref name"));
        }
        bytes += name.len();
        let mut entry = RemoteRef {
            name: name.to_string(),
            oid,
            symref_target: None,
            peeled: None,
        };
        for attr in words {
            if let Some(t) = attr.strip_prefix("symref-target:") {
                if !is_listable_name(t) {
                    return Err(protocol("an ls-refs line with a bad symref target"));
                }
                bytes += t.len();
                entry.symref_target = Some(t.to_string());
            } else if let Some(p) = attr.strip_prefix("peeled:") {
                if !is_oid(p) {
                    return Err(protocol("a peeled id is not an object id"));
                }
                entry.peeled = Some(p.to_string());
            }
        }
        if bytes > max_bytes {
            return Err(FetchError::TooLarge(
                "the server lists too many bytes of ref names".to_string(),
            ));
        }
        refs.push(entry);
    }
}

/// The `fetch` request: the objects `wants` reach and `haves` do not, as one pack with
/// offset deltas and no progress, negotiation done in one round.
pub fn fetch_request(wants: &[String], haves: &[String], caps: &Capabilities) -> Vec<u8> {
    let mut out = command("fetch", caps);
    out.extend(pkt_line("ofs-delta"));
    out.extend(pkt_line("no-progress"));
    for w in wants {
        out.extend(pkt_line(&format!("want {w}")));
    }
    for h in haves {
        out.extend(pkt_line(&format!("have {h}")));
    }
    out.extend(pkt_line("done"));
    out.extend_from_slice(FLUSH);
    out
}

/// Reads a `fetch` response and writes the pack it carries to `sink`, at most `limit`
/// bytes. Sections before the packfile are read past; band 2 (progress) is dropped;
/// band 3 is the server's error. Returns the pack's length.
pub fn fetch_response<R: Read, W: Write>(
    body: R,
    sink: &mut W,
    limit: u64,
) -> Result<u64, FetchError> {
    let mut r = PktReader::new(body);
    let mut other_lines = 0;
    // Sections up to `packfile`, each ended by a delimiter.
    loop {
        other_lines += 1;
        let header = match r.expect()? {
            Pkt::Data(d) => text(&d)?.to_string(),
            _ => return Err(protocol("a fetch response without a packfile")),
        };
        if header == "packfile" {
            break;
        }
        match header.as_str() {
            "acknowledgments" | "shallow-info" | "wanted-refs" | "packfile-uris" => {}
            _ => return Err(protocol("an unknown section in the fetch response")),
        }
        loop {
            other_lines += 1;
            if other_lines > MAX_OTHER_LINES {
                return Err(FetchError::TooLarge(
                    "the fetch response has too many lines before its pack".to_string(),
                ));
            }
            match r.expect()? {
                Pkt::Delim => break,
                Pkt::Data(d) => {
                    text(&d)?;
                }
                Pkt::Flush => return Err(protocol("a fetch response without a packfile")),
                Pkt::ResponseEnd => return Err(protocol("a fetch response without a packfile")),
            }
        }
    }
    let mut written: u64 = 0;
    loop {
        let data = match r.expect()? {
            Pkt::Flush => return Ok(written),
            Pkt::Data(d) => d,
            _ => return Err(protocol("a delimiter in the packfile section")),
        };
        if data.is_empty() {
            return Err(protocol("a packfile line without a band"));
        }
        if data[0] != 1 || data.len() == 1 {
            other_lines += 1;
            if other_lines > MAX_OTHER_LINES {
                return Err(FetchError::TooLarge(
                    "the fetch response has too many lines without pack data".to_string(),
                ));
            }
        }
        match data[0] {
            1 => {
                written = written.saturating_add((data.len() - 1) as u64);
                if written > limit {
                    return Err(FetchError::TooLarge(format!(
                        "the pack is larger than {limit} bytes"
                    )));
                }
                if let Err(e) = sink.write_all(&data[1..]) {
                    return Err(FetchError::Io(e));
                }
            }
            2 => {}
            3 => {
                let message = String::from_utf8_lossy(&data[1..]).trim_end().to_string();
                return Err(FetchError::Remote(message));
            }
            _ => return Err(protocol("an unknown band in the packfile section")),
        }
    }
}
