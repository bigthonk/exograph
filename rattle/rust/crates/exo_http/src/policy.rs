//! The header checks of contract 7.4 that need no state: the bearer token, the `Host`
//! and `Origin` rule, and the source a connection is counted under. Ported from
//! `src/mcp/http.rs` (`bearer`, `AllowedHost`, `split_authority`, `hosts_served`,
//! `names_allowed_host`, `refused_host_or_origin`, `source_of`). Pure functions; the
//! handler calls them in the contract's order (token first, then host and origin).

use std::net::IpAddr;

use crate::parse::{Head, One, ascii_text};

/// The token of `Authorization: Bearer <token>`. `None` when there is no such header,
/// more than one, or it is not a bearer token.
pub fn bearer(head: &Head) -> Option<&str> {
    let value = match head.headers.one("authorization") {
        One::Single(value) => ascii_text(value)?,
        _ => return None,
    };
    let space = value.find(' ')?;
    let scheme = value.get(..space)?;
    let token = value.get(space.saturating_add(1)..)?.trim();
    if scheme.eq_ignore_ascii_case("bearer") && !token.is_empty() {
        Some(token)
    } else {
        None
    }
}

/// The loopback names every hosted server answers to, whatever its flags.
const LOOPBACK_NAMES: [&str; 3] = ["localhost", "127.0.0.1", "::1"];

/// A name the `Host` of a request may give: a host name or IP address, lower-case, an
/// IPv6 address without its brackets, and the one port it must come with, or `None` for
/// any port or none.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct AllowedHost {
    pub host: String,
    pub port: Option<u16>,
}

impl AllowedHost {
    /// The value of one `--allowed-host`: `name` (any port) or `name:port` (that port
    /// only), where the name is a host name, an IPv4 address or a bracketed IPv6
    /// address. `None` for anything else, such as a path, a scheme, user information or
    /// a wildcard.
    pub fn parse(value: &str) -> Option<AllowedHost> {
        split_authority(value.trim())
    }

    /// `ip`, on any port.
    pub fn ip(ip: IpAddr) -> AllowedHost {
        AllowedHost {
            host: ip.to_string(),
            port: None,
        }
    }

    /// As a `Host` header would write it: an IPv6 address in brackets, then the port.
    pub fn authority(&self) -> String {
        let mut out = String::new();
        if self.host.contains(':') {
            out.push('[');
            out.push_str(&self.host);
            out.push(']');
        } else {
            out.push_str(&self.host);
        }
        if let Some(port) = self.port {
            out.push(':');
            out.push_str(&port.to_string());
        }
        out
    }
}

/// `authority` (`name`, `name:port`, `[ipv6]` or `[ipv6]:port`) as an [`AllowedHost`]:
/// the name lower-cased, an IPv6 address without its brackets. `None` for anything
/// else: an empty name or port, a port that is not a number up to 65535, user
/// information, a path, or any character a host name or IP address does not hold.
pub fn split_authority(authority: &str) -> Option<AllowedHost> {
    let bracketed = authority.starts_with('[');
    let (host, port) = if bracketed {
        let rest = authority.get(1..)?;
        let close = rest.find(']')?;
        let host = rest.get(..close)?;
        let after = rest.get(close.saturating_add(1)..)?;
        if host.is_empty() || !host.contains(':') || !all_bytes(host, is_ipv6_byte) {
            return None;
        }
        if after.is_empty() {
            (host, None)
        } else if after.starts_with(':') {
            (host, Some(after.get(1..)?))
        } else {
            return None;
        }
    } else {
        match authority.find(':') {
            Some(colon) => (
                authority.get(..colon)?,
                Some(authority.get(colon.saturating_add(1)..)?),
            ),
            None => (authority, None),
        }
    };
    if host.is_empty() || !all_bytes(host, is_host_byte) {
        return None;
    }
    if host.contains(':') && !bracketed {
        return None;
    }
    let port = match port {
        None => None,
        Some(digits) => Some(parse_port(digits)?),
    };
    Some(AllowedHost {
        host: host.to_ascii_lowercase(),
        port,
    })
}

fn all_bytes(text: &str, allowed: fn(u8) -> bool) -> bool {
    for &b in text.as_bytes() {
        if !allowed(b) {
            return false;
        }
    }
    true
}

fn is_ipv6_byte(b: u8) -> bool {
    b.is_ascii_hexdigit() || b == b':' || b == b'.'
}

fn is_host_byte(b: u8) -> bool {
    b.is_ascii_alphanumeric() || b == b'-' || b == b'.' || b == b':'
}

/// One or more digits as a port, leading zeros allowed, as `str::parse::<u16>` reads it.
fn parse_port(digits: &str) -> Option<u16> {
    if digits.is_empty() {
        return None;
    }
    let mut n = 0u32;
    for &b in digits.as_bytes() {
        if !b.is_ascii_digit() {
            return None;
        }
        n = n.checked_mul(10)?.checked_add(u32::from(b - b'0'))?;
        if n > 65535 {
            return None;
        }
    }
    Some(n as u16)
}

/// The names a hosted server bound to `local` answers to: the loopback names, the
/// address it is bound to unless that is the wildcard address, and `extra`, the
/// `--allowed-host` values.
pub fn hosts_served(local: IpAddr, extra: &[AllowedHost]) -> Vec<AllowedHost> {
    let mut hosts: Vec<AllowedHost> = Vec::new();
    for name in LOOPBACK_NAMES {
        hosts.push(AllowedHost {
            host: name.to_string(),
            port: None,
        });
    }
    let bound = AllowedHost::ip(local);
    if !local.is_unspecified() && !hosts.contains(&bound) {
        hosts.push(bound);
    }
    for host in extra {
        if !hosts.contains(host) {
            hosts.push(host.clone());
        }
    }
    hosts
}

/// Whether `authority` (a `Host` value, or the authority of an absolute-form target)
/// names one of `hosts`.
pub fn names_allowed_host(authority: &str, hosts: &[AllowedHost]) -> bool {
    let Some(named) = split_authority(authority) else {
        return false;
    };
    for allowed in hosts {
        if allowed.host == named.host {
            match allowed.port {
                None => return true,
                Some(port) => {
                    if named.port == Some(port) {
                        return true;
                    }
                }
            }
        }
    }
    false
}

/// Why a request with a good token is still refused with `403`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Refusal {
    Origin,
    Host,
}

impl Refusal {
    /// The message of the reference's `403` body (contract 3.3, code `refused`).
    pub fn message(self) -> &'static str {
        match self {
            Refusal::Origin => {
                "a request with an Origin header is not served: no browser client is supported"
            }
            Refusal::Host => {
                "the Host of this request is not a name this server answers to; \
                 the operator adds names with --allowed-host"
            }
        }
    }
}

/// The refusal of a request that carries an `Origin` header, or that names a host the
/// server does not answer to; `None` when it may go on to its route. The request must
/// carry exactly one `Host` header, and it and the authority of an absolute-form
/// target, if there is one, must each name one of `hosts`.
pub fn refused_host_or_origin(head: &Head, hosts: &[AllowedHost]) -> Option<Refusal> {
    if head.headers.count("origin") > 0 {
        return Some(Refusal::Origin);
    }
    refused_host(head, hosts)
}

/// The UI serves pages and the API at the same origin. The Host and absolute-form
/// target still have to pass the ordinary hosted transport checks.
pub fn refused_host_or_foreign_origin(head: &Head, hosts: &[AllowedHost]) -> Option<Refusal> {
    if head.headers.count("origin") > 0 {
        let own = match (head.header("host"), head.header("origin")) {
            (Some(host), Some(origin))
                if head.headers.count("origin") == 1 && head.headers.count("host") == 1 =>
            {
                origin
                    .strip_prefix("http://")
                    .or_else(|| origin.strip_prefix("https://"))
                    .is_some_and(|authority| authority.eq_ignore_ascii_case(host))
            }
            _ => false,
        };
        if !own {
            return Some(Refusal::Origin);
        }
    }
    refused_host(head, hosts)
}

fn refused_host(head: &Head, hosts: &[AllowedHost]) -> Option<Refusal> {
    let host_ok = match head.headers.one("host") {
        One::Single(value) => match ascii_text(value) {
            Some(host) => names_allowed_host(host, hosts),
            None => false,
        },
        _ => false,
    };
    let target_ok = match head.authority() {
        Some(authority) => names_allowed_host(authority, hosts),
        None => true,
    };
    if host_ok && target_ok {
        None
    } else {
        Some(Refusal::Host)
    }
}

/// Where a connection comes from, as the limits count it: the peer's address, an
/// IPv4-mapped IPv6 address as IPv4, and any other IPv6 address as its /64.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Source {
    V4([u8; 4]),
    V6([u16; 4]),
}

pub fn source_of(peer: IpAddr) -> Source {
    match peer {
        IpAddr::V4(v4) => Source::V4(v4.octets()),
        IpAddr::V6(v6) => match v6.to_ipv4_mapped() {
            Some(v4) => Source::V4(v4.octets()),
            None => {
                let s = v6.segments();
                Source::V6([s[0], s[1], s[2], s[3]])
            }
        },
    }
}

impl Source {
    /// As the reference names a source: `192.0.2.7`, or `2001:db8:0:1::/64`.
    pub fn name(&self) -> String {
        match self {
            Source::V4(o) => format!("{}.{}.{}.{}", o[0], o[1], o[2], o[3]),
            Source::V6(s) => format!("{:x}:{:x}:{:x}:{:x}::/64", s[0], s[1], s[2], s[3]),
        }
    }
}
