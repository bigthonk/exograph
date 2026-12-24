//! Checks of the files a stranger gets when cloning the public repository: the committed
//! Claude Code permissions, `.gitignore` and the workflows (security review, findings
//! SC-1 to SC-6). No network, no git: the files are read as text.

use std::path::Path;

fn read(rel: &str) -> String {
    let path = Path::new(env!("CARGO_MANIFEST_DIR")).join(rel);
    std::fs::read_to_string(&path).unwrap_or_else(|e| panic!("{}: {e}", path.display()))
}

/// The rules of one list (`allow`, `ask` or `deny`) of `.claude/settings.json`, as the
/// pattern inside `Bash(...)`.
fn rules(list: &str) -> Vec<String> {
    let v: serde_json::Value = serde_json::from_str(&read(".claude/settings.json")).unwrap();
    v["permissions"][list]
        .as_array()
        .map(|a| a.iter().filter_map(|r| r.as_str()).collect::<Vec<_>>())
        .unwrap_or_default()
        .into_iter()
        .filter_map(|r| r.strip_prefix("Bash(")?.strip_suffix(')'))
        .map(str::to_owned)
        .collect()
}

/// Claude Code's Bash rule patterns read as plain globs over the command text: `*` is any
/// run of characters, and `cmd *` also matches `cmd` alone. A rule without `*` matches
/// the exact command only.
fn glob(pattern: &str, text: &str) -> bool {
    fn go(p: &[u8], t: &[u8]) -> bool {
        match p.split_first() {
            None => t.is_empty(),
            Some((b'*', rest)) => (0..=t.len()).any(|i| go(rest, &t[i..])),
            Some((c, rest)) => t.first() == Some(c) && go(rest, &t[1..]),
        }
    }
    go(pattern.as_bytes(), text.as_bytes())
        || pattern.strip_suffix(" *").is_some_and(|stem| stem == text)
}

fn matched_by(list: &str, command: &str) -> Option<String> {
    rules(list).into_iter().find(|r| glob(r, command))
}

#[test]
fn glob_reads_patterns_as_claude_code_does() {
    assert!(glob("git push origin *", "git push origin feature"));
    assert!(glob("git push origin *", "git push origin"));
    assert!(glob("git status", "git status"));
    assert!(!glob("git status", "git status --porcelain"));
    assert!(glob("rg *--pre*", "rg --pre ./x.sh foo ."));
}

/// SC-1: the PoC commands ran a script with no prompt under the old allow list.
#[test]
fn committed_allow_list_runs_no_code_and_publishes_nothing() {
    let code_or_writes = [
        "rg --pre ./pre.sh hello .",
        "rg hello .",
        "cargo build --offline --config 'build.rustc-wrapper=\"./wrap.sh\"'",
        "cargo build",
        "cargo check --workspace",
        "cargo test --workspace --locked",
        "cargo clippy --workspace --all-targets --locked -- -D warnings",
        "cargo run -- serve",
        "cargo bench",
        "git log --output=/tmp/x",
        "git diff --output=/tmp/x",
        "git show --output=/tmp/x HEAD",
        "git add -A",
        "git commit -m x",
        "git push origin feature",
        "git push -u origin feature",
    ];
    for command in code_or_writes {
        assert_eq!(
            matched_by("allow", command),
            None,
            "committed .claude/settings.json allows `{command}` without asking"
        );
    }
    // Every allow rule is an exact command: no wildcard a flag can ride on.
    for rule in rules("allow") {
        assert!(!rule.contains('*'), "allow rule `{rule}` has a wildcard");
    }
}

/// SC-1: whatever a local settings file allows, these stay refused for everyone.
#[test]
fn committed_deny_list_refuses_code_running_flags() {
    for command in [
        "rg --pre ./pre.sh hello .",
        "rg -n --pre=./pre.sh hello .",
        "cargo build --offline --config 'build.rustc-wrapper=\"./wrap.sh\"'",
        "cargo test --config x",
        "git log --output=/tmp/x",
        "git diff HEAD --output /tmp/x",
    ] {
        assert!(
            matched_by("deny", command).is_some(),
            "`{command}` is not denied"
        );
    }
}

/// SC-1: the owner's broader rules live in `.claude/settings.local.json`, never committed.
#[test]
fn local_settings_are_ignored() {
    let ignore = read(".gitignore");
    assert!(
        ignore
            .lines()
            .any(|l| l.trim() == ".claude/settings.local.json"),
        ".gitignore does not list .claude/settings.local.json"
    );
}

/// SC-2: `git push origin +main` force-pushed main in the PoC and matched no ask rule.
#[test]
fn every_force_push_or_push_to_main_asks() {
    for command in [
        "git push origin +main",
        "git push origin +feature",
        "git push origin +HEAD:main",
        "git push origin feature:main",
        "git push --force origin feature",
        "git push origin main",
        "git push origin --delete main",
        "git push --mirror",
    ] {
        assert!(
            matched_by("ask", command).is_some(),
            "`{command}` does not ask"
        );
    }
    assert_eq!(matched_by("ask", "git push origin feature"), None);
}

/// SC-4: a checkout that keeps the GITHUB_TOKEN in .git/config hands it to the build.rs
/// and tests of the pull request being checked.
#[test]
fn ci_checkouts_do_not_persist_the_token() {
    for (file, at_least) in [("ci.yml", 2), ("web.yml", 1)] {
        let workflow = read(&format!(".github/workflows/{file}"));
        let lines: Vec<&str> = workflow.lines().collect();
        let mut checkouts = 0;
        for (i, line) in lines.iter().enumerate() {
            if line.contains("uses: actions/checkout@") {
                checkouts += 1;
                let step: Vec<&str> = lines[i + 1..]
                    .iter()
                    .take_while(|l| !l.trim_start().starts_with("- "))
                    .copied()
                    .collect();
                assert!(
                    step.iter()
                        .any(|l| l.trim() == "persist-credentials: false"),
                    "checkout at {file} line {} persists credentials",
                    i + 1
                );
            }
        }
        assert!(
            checkouts >= at_least,
            "found {checkouts} checkouts in {file}"
        );
    }
}

/// SC-5: the demo image built with whatever `rust:1-trixie` was current, not the release
/// CI checks. The Dockerfile is gone (decision of 2026-12-06: the demo runs the binary
/// directly); the release builds take its place and must use CI's pinned release too.
#[test]
fn release_builds_use_the_ci_rust_release() {
    let pinned = |file: &str| -> Vec<String> {
        read(file)
            .lines()
            .filter_map(|l| l.trim().strip_prefix("RUST_RELEASE: "))
            .map(|v| v.trim_matches('"').to_string())
            .collect()
    };
    let ci = pinned(".github/workflows/ci.yml");
    let release = pinned(".github/workflows/release.yml");
    assert!(!ci.is_empty(), "RUST_RELEASE in ci.yml");
    assert!(!release.is_empty(), "RUST_RELEASE in release.yml");
    for v in ci.iter().chain(&release) {
        assert_eq!(
            v, &ci[0],
            "every RUST_RELEASE in ci.yml and release.yml is {}",
            ci[0]
        );
    }
}

/// SC-6: `git add -A` committed local secrets and state the old three-line .gitignore
/// did not name. `git check-ignore` would need git; the patterns are checked as written.
#[test]
fn gitignore_covers_secrets_and_local_state() {
    let ignore = read(".gitignore");
    let lines: Vec<&str> = ignore.lines().map(str::trim).collect();
    for pattern in [
        ".env",
        ".env.*",
        "!example.env",
        ".claude/settings.local.json",
        ".claude/worktrees/",
        "*.key",
        "*.pem",
        "keys.json",
        ".DS_Store",
        "scratch*/",
        "*.log",
    ] {
        assert!(lines.contains(&pattern), ".gitignore lacks `{pattern}`");
    }
}

/// SC-8: what an outsider reads first should not say the repository is private, and test
/// data should not use a plausible address at a real company.
#[test]
fn public_files_read_as_public() {
    let kickoff = read("KICKOFF.md");
    assert!(
        !kickoff.contains("private for now"),
        "KICKOFF.md says private"
    );
    for file in ["src/history/trailers.rs", "docs/ASSUMPTIONS.md"] {
        assert!(
            !read(file).contains("jane@anthropic.com"),
            "{file} uses a real-domain address as test data"
        );
    }
}
