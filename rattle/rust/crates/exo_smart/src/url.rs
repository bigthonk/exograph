//! Repository URLs: `https://` (and `http://`), with an optional user and password.

use crate::FetchError;

/// A parsed repository URL.
#[derive(Clone, PartialEq, Eq)]
pub struct Url {
    /// `https` (true) or `http` (false).
    pub secure: bool,
    /// The host as written: a DNS name, an IPv4 address, or an IPv6 address without
    /// brackets.
    pub host: String,
    pub port: u16,
    /// The path, starting with `/` and without a trailing `/`.
    pub path: String,
    /// The user and password of the URL, percent-decoded, for HTTP Basic authentication.
    pub user: Option<String>,
    pub password: Option<String>,
}

/// Never prints the password.
impl std::fmt::Debug for Url {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{}", self.display())
    }
}

fn unsupported(url: &str) -> FetchError {
    FetchError::Unsupported(format!(
        "{}: this build fetches over https:// and http:// only",
        redact(url)
    ))
}

/// `url` without its credentials, for messages. With a scheme, the user and password are
/// replaced by `***` (a token may be given as the user alone, as GitHub allows); without
/// one (git's `user@host:path`), the user is an ssh login and only a password is
/// replaced. Everything up to the last `@` after the scheme is taken for the user and
/// password, wherever a `/` falls, so that a password with a `/` in it (which no URL
/// parser would take for one) is still hidden; a path with an `@` in it may lose a part,
/// which only costs a message some detail.
pub fn redact(url: &str) -> String {
    let scheme_end = match url.find("://") {
        Some(i) => i + 3,
        None => 0,
    };
    let rest = &url[scheme_end..];
    match rest.rfind('@') {
        Some(at) => {
            let userinfo = &rest[..at];
            let user = if scheme_end > 0 {
                "***".to_string()
            } else {
                match userinfo.find(':') {
                    Some(colon) => format!("{}:***", &userinfo[..colon]),
                    None => userinfo.to_string(),
                }
            };
            format!("{}{}{}", &url[..scheme_end], user, &rest[at..])
        }
        None => url.to_string(),
    }
}

fn percent_decode(s: &str) -> Result<String, FetchError> {
    let b = s.as_bytes();
    let mut out = Vec::with_capacity(b.len());
    let mut i = 0;
    while i < b.len() {
        if b[i] == b'%' {
            if i + 2 >= b.len() {
                return Err(FetchError::Url("a % escape is cut short".into()));
            }
            let hi = (b[i + 1] as char).to_digit(16);
            let lo = (b[i + 2] as char).to_digit(16);
            match (hi, lo) {
                (Some(h), Some(l)) => out.push((h * 16 + l) as u8),
                _ => return Err(FetchError::Url("a % escape is not hex".into())),
            }
            i += 3;
        } else {
            out.push(b[i]);
            i += 1;
        }
    }
    match String::from_utf8(out) {
        Ok(s) => Ok(s),
        Err(_) => Err(FetchError::Url("a % escape is not UTF-8".into())),
    }
}

/// A port: 1 to 65535 in decimal digits.
fn parse_port(p: &str) -> Option<u16> {
    if p.is_empty() || !p.bytes().all(|c| c.is_ascii_digit()) {
        return None;
    }
    match p.parse::<u16>() {
        Ok(0) => None,
        Ok(n) => Some(n),
        Err(_) => None,
    }
}

/// Parses a repository URL. Other schemes (ssh, git, file, a bare path) are refused with
/// a message that says what this build supports.
pub fn parse_url(text: &str) -> Result<Url, FetchError> {
    // Compared as bytes: the text may hold any character, and the bytes before the
    // cut are ASCII when they match, so the cut is at a character boundary.
    let bytes = text.as_bytes();
    let (secure, rest) = if bytes.len() > 8 && bytes[..8].eq_ignore_ascii_case(b"https://") {
        (true, &text[8..])
    } else if bytes.len() > 7 && bytes[..7].eq_ignore_ascii_case(b"http://") {
        (false, &text[7..])
    } else {
        return Err(unsupported(text));
    };
    if rest.bytes().any(|c| c <= b' ' || c == 0x7f || c == b'\\') {
        return Err(FetchError::Url(format!(
            "{}: spaces or control characters",
            redact(text)
        )));
    }
    if rest.contains('?') || rest.contains('#') {
        return Err(FetchError::Url(format!(
            "{}: a query or fragment",
            redact(text)
        )));
    }
    let authority_end = rest.find('/').unwrap_or(rest.len());
    let authority = &rest[..authority_end];
    let mut path = rest[authority_end..].to_string();
    while path.ends_with('/') {
        path.pop();
    }
    if path.is_empty() {
        return Err(FetchError::Url(format!(
            "{}: no repository path",
            redact(text)
        )));
    }
    let (userinfo, hostport) = match authority.rfind('@') {
        Some(at) => (Some(&authority[..at]), &authority[at + 1..]),
        None => (None, authority),
    };
    let (user, password) = match userinfo {
        Some(u) => match u.find(':') {
            Some(colon) => (
                Some(percent_decode(&u[..colon])?),
                Some(percent_decode(&u[colon + 1..])?),
            ),
            None => (Some(percent_decode(u)?), None),
        },
        None => (None, None),
    };
    let default_port = if secure { 443 } else { 80 };
    let (host, port_text) = if let Some(inner) = hostport.strip_prefix('[') {
        match inner.find(']') {
            Some(close) => {
                let after = &inner[close + 1..];
                let port = match after.strip_prefix(':') {
                    Some(p) => Some(p),
                    None => {
                        if !after.is_empty() {
                            return Err(FetchError::Url(format!("{}: bad host", redact(text))));
                        }
                        None
                    }
                };
                (&inner[..close], port)
            }
            None => return Err(FetchError::Url(format!("{}: bad host", redact(text)))),
        }
    } else {
        match hostport.rfind(':') {
            Some(colon) => (&hostport[..colon], Some(&hostport[colon + 1..])),
            None => (hostport, None),
        }
    };
    if host.is_empty() || host.contains(':') && !hostport.starts_with('[') {
        return Err(FetchError::Url(format!("{}: bad host", redact(text))));
    }
    let port = match port_text {
        None => default_port,
        Some(p) => {
            parse_port(p).ok_or_else(|| FetchError::Url(format!("{}: bad port", redact(text))))?
        }
    };
    if exo_tls::exo_trust::parse_host(host).is_none() {
        return Err(FetchError::Url(format!("{}: bad host", redact(text))));
    }
    Ok(Url {
        secure,
        // DNS names are compared without case; one spelling is kept.
        host: host.to_ascii_lowercase(),
        port,
        path,
        user,
        password,
    })
}

impl Url {
    /// The URL without its credentials, for messages: a user, with or without a password,
    /// is printed as `***` (a token may be given as the user alone).
    pub fn display(&self) -> String {
        let scheme = if self.secure { "https" } else { "http" };
        let host = if self.host.contains(':') {
            format!("[{}]", self.host)
        } else {
            self.host.clone()
        };
        let default_port = if self.secure { 443 } else { 80 };
        let port = if self.port == default_port {
            String::new()
        } else {
            format!(":{}", self.port)
        };
        let user = match &self.user {
            Some(_) => "***@",
            None => "",
        };
        format!("{scheme}://{user}{host}{port}{}", self.path)
    }

    /// The Host header's value.
    pub fn host_header(&self) -> String {
        let host = if self.host.contains(':') {
            format!("[{}]", self.host)
        } else {
            self.host.clone()
        };
        let default_port = if self.secure { 443 } else { 80 };
        if self.port == default_port {
            host
        } else {
            format!("{host}:{}", self.port)
        }
    }
}
