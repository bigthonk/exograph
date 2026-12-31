//! The reference's unit tests for the functions `policy` ports, with a few more.

use std::net::IpAddr;

use crate::parse::{Framing, Head, Headers, Version};
use crate::policy::{
    AllowedHost, Refusal, Source, bearer, hosts_served, names_allowed_host, refused_host_or_origin,
    source_of, split_authority,
};

fn head(target: &str, headers: &[(&str, &str)]) -> Head {
    let mut all = Headers::new();
    for (name, value) in headers {
        all.push(name, value.as_bytes());
    }
    Head {
        method: "POST".to_string(),
        target: target.to_string(),
        version: Version::Http11,
        headers: all,
        framing: Framing::None,
    }
}

fn ip(text: &str) -> IpAddr {
    text.parse().unwrap()
}

#[test]
fn an_allowed_host_is_a_name_with_or_without_a_port() {
    let parsed = |v: &str| AllowedHost::parse(v).map(|h| (h.host, h.port));
    assert_eq!(
        parsed("Memory.Example.org"),
        Some(("memory.example.org".into(), None))
    );
    assert_eq!(
        parsed(" memory.example.org:8443 "),
        Some(("memory.example.org".into(), Some(8443)))
    );
    assert_eq!(parsed("192.0.2.10"), Some(("192.0.2.10".into(), None)));
    assert_eq!(
        parsed("[2001:db8::1]:80"),
        Some(("2001:db8::1".into(), Some(80)))
    );
    assert_eq!(parsed("a:00080"), Some(("a".into(), Some(80))));
    assert_eq!(parsed("a:65535"), Some(("a".into(), Some(65535))));
    for bad in [
        "",
        "https://memory.example.org",
        "memory.example.org/mcp",
        "user@memory.example.org",
        "*",
        "*.example.org",
        "memory.example.org:port",
        "memory.example.org:",
        "memory.example.org:70000",
        "memory.example.org:65536",
        "memory.example.org:99999999999999999999",
        "memory.example.org:+80",
        "::1",
        "[::1]x",
        "[]:80",
        "[not-v6]",
        "[::1",
        "[::1]:",
        "caf\u{e9}.example",
    ] {
        assert_eq!(AllowedHost::parse(bad), None, "{bad:?}");
    }
    assert_eq!(AllowedHost::parse("[::1]").unwrap().authority(), "[::1]");
    assert_eq!(
        AllowedHost::parse("[::1]:9").unwrap().authority(),
        "[::1]:9"
    );
    assert_eq!(
        AllowedHost::parse("a.example").unwrap().authority(),
        "a.example"
    );
}

#[test]
fn the_hosts_served_are_loopback_the_bound_address_and_the_flags() {
    let names = |hosts: &[AllowedHost]| -> Vec<String> {
        hosts.iter().map(AllowedHost::authority).collect()
    };
    assert_eq!(
        names(&hosts_served(ip("127.0.0.1"), &[])),
        ["localhost", "127.0.0.1", "[::1]"]
    );
    let extra = [AllowedHost::parse("memory.example.org").unwrap()];
    assert_eq!(
        names(&hosts_served(ip("192.0.2.10"), &extra)),
        [
            "localhost",
            "127.0.0.1",
            "[::1]",
            "192.0.2.10",
            "memory.example.org"
        ]
    );
    // The wildcard address is no name a client uses.
    assert_eq!(
        names(&hosts_served(ip("0.0.0.0"), &[])),
        ["localhost", "127.0.0.1", "[::1]"]
    );
    assert_eq!(hosts_served(ip("::"), &[]).len(), 3);
    assert_eq!(hosts_served(ip("::1"), &[]).len(), 3);

    let hosts = hosts_served(
        ip("127.0.0.1"),
        &[AllowedHost::parse("memory.example.org:8443").unwrap()],
    );
    for ok in [
        "localhost",
        "localhost:7000",
        "LOCALHOST:7000",
        "127.0.0.1:7000",
        "[::1]:7000",
        "[::1]",
        "memory.example.org:8443",
    ] {
        assert!(names_allowed_host(ok, &hosts), "{ok}");
    }
    for refused in [
        "rebind.attacker.example",
        "rebind.attacker.example:7000",
        "localhost.attacker.example",
        "127.0.0.1.nip.io:7000",
        "memory.example.org",
        "memory.example.org:443",
        "user@localhost",
        "localhost:x",
        "",
    ] {
        assert!(!names_allowed_host(refused, &hosts), "{refused}");
    }
    assert_eq!(
        split_authority("Host:1"),
        Some(AllowedHost {
            host: "host".into(),
            port: Some(1)
        })
    );
}

#[test]
fn a_foreign_host_or_any_origin_is_refused_before_the_route() {
    let hosts = hosts_served(ip("127.0.0.1"), &[]);
    let refused = |target: &str, headers: &[(&str, &str)]| {
        refused_host_or_origin(&head(target, headers), &hosts)
    };
    for path in ["/mcp", "/credential/exchange", "/nope"] {
        assert_eq!(refused(path, &[("host", "localhost:7000")]), None);
        assert_eq!(
            refused(path, &[("host", "rebind.attacker.example:7000")]),
            Some(Refusal::Host)
        );
        assert_eq!(refused(path, &[]), Some(Refusal::Host));
        assert_eq!(
            refused(
                path,
                &[("host", "localhost:7000"), ("host", "localhost:7000")]
            ),
            Some(Refusal::Host)
        );
        assert_eq!(
            refused(
                path,
                &[
                    ("host", "localhost:7000"),
                    ("origin", "http://localhost:7000")
                ]
            ),
            Some(Refusal::Origin)
        );
        assert_eq!(
            refused(path, &[("host", "localhost:7000"), ("origin", "null")]),
            Some(Refusal::Origin)
        );
        assert_eq!(
            refused(
                path,
                &[
                    ("host", "localhost:7000"),
                    ("origin", "http://rebind.attacker.example")
                ]
            ),
            Some(Refusal::Origin)
        );
    }
    // An absolute-form target must name an allowed host too.
    assert_eq!(
        refused(
            "http://rebind.attacker.example/mcp",
            &[("host", "localhost")]
        ),
        Some(Refusal::Host)
    );
    assert_eq!(
        refused("http://user@localhost/mcp", &[("host", "localhost")]),
        Some(Refusal::Host)
    );
    assert_eq!(
        refused("http://localhost:7000/mcp", &[("host", "localhost:7000")]),
        None
    );
    // A Host that is not text names nothing.
    let mut odd = head("/mcp", &[]);
    odd.headers.push("host", b"localhost\xff");
    assert_eq!(refused_host_or_origin(&odd, &hosts), Some(Refusal::Host));
    assert!(Refusal::Origin.message().contains("Origin"));
    assert!(Refusal::Host.message().ends_with("--allowed-host"));
}

#[test]
fn the_bearer_token_is_the_only_authorization() {
    let token = |values: &[&str]| {
        let headers: Vec<(&str, &str)> = values.iter().map(|v| ("authorization", *v)).collect();
        bearer(&head("/mcp", &headers)).map(str::to_string)
    };
    assert_eq!(token(&["Bearer abc"]), Some("abc".into()));
    assert_eq!(token(&["bearer abc"]), Some("abc".into()));
    assert_eq!(token(&["BEARER   abc  "]), Some("abc".into()));
    assert_eq!(token(&[]), None);
    assert_eq!(token(&["Basic abc"]), None);
    assert_eq!(token(&["Bearer "]), None);
    assert_eq!(token(&["Bearer"]), None);
    assert_eq!(token(&["Bearer a", "Bearer b"]), None);
    assert_eq!(token(&["Bearer\tabc"]), None);
    let mut odd = head("/mcp", &[]);
    odd.headers.push("authorization", b"Bearer ab\xffc");
    assert_eq!(bearer(&odd), None);
}

#[test]
fn a_source_is_an_address_or_a_64() {
    assert_eq!(source_of(ip("198.51.100.9")), Source::V4([198, 51, 100, 9]));
    assert_eq!(source_of(ip("198.51.100.9")).name(), "198.51.100.9");
    assert_eq!(
        source_of(ip("::ffff:198.51.100.9")),
        source_of(ip("198.51.100.9"))
    );
    assert_eq!(
        source_of(ip("2001:db8:0:1:aaaa::1")),
        source_of(ip("2001:db8:0:1:bbbb::2"))
    );
    assert_ne!(
        source_of(ip("2001:db8:0:1::1")),
        source_of(ip("2001:db8:0:2::1"))
    );
    assert_eq!(source_of(ip("2001:db8:0:1::1")).name(), "2001:db8:0:1::/64");
    assert_eq!(source_of(ip("::1")).name(), "0:0:0:0::/64");
}
