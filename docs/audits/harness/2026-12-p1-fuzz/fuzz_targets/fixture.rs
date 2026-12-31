// A fixed four-commit history. All arguments are fixture constants or temporary paths.
use super::{PRICE_RS, QUOTE_TS, REPO, TAX_PY, session::write};
use std::path::Path;
use std::process::Command;

pub fn history(root: &Path, upstream: &Path) -> String {
    std::fs::create_dir_all(upstream).unwrap();
    let git = |step: u32, args: &[&str]| {
        let stamp = format!("{} +0000", 1_780_000_000 + 3600 * step);
        let output = Command::new("git")
            .env_clear()
            .env("PATH", std::env::var_os("PATH").unwrap())
            .env("GIT_CONFIG_NOSYSTEM", "1")
            .env("GIT_CONFIG_GLOBAL", "/dev/null")
            .env(
                "GIT_AUTHOR_NAME",
                if step == 1 {
                    "Grace Fixture"
                } else {
                    "Ada Fixture"
                },
            )
            .env(
                "GIT_AUTHOR_EMAIL",
                if step == 1 {
                    "grace@example.test"
                } else {
                    "ada@example.test"
                },
            )
            .env("GIT_COMMITTER_NAME", "Ada Fixture")
            .env("GIT_COMMITTER_EMAIL", "ada@example.test")
            .env("GIT_AUTHOR_DATE", &stamp)
            .env("GIT_COMMITTER_DATE", &stamp)
            .current_dir(upstream)
            .args(args)
            .output()
            .unwrap();
        assert!(
            output.status.success(),
            "{:?}",
            String::from_utf8_lossy(&output.stderr)
        );
        String::from_utf8(output.stdout).unwrap().trim().to_owned()
    };
    let commit = |step, message: &str| {
        git(step, &["add", "--all"]);
        git(step, &["commit", "-qm", message]);
    };
    git(
        0,
        &[
            "init",
            "-q",
            "--initial-branch=main",
            "--object-format=sha1",
        ],
    );
    write(upstream, "src/price.rs", PRICE_RS);
    write(upstream, "README.md", "# Payments\n\nThe price service.\n");
    commit(
        0,
        "Add the price function\n\nThe pricing client returns the base price.",
    );
    let first = git(0, &["rev-parse", "HEAD"]);
    git(0, &["branch", "release"]);
    write(upstream, "web/quote.ts", QUOTE_TS);
    commit(1, "Show the quote");
    write(upstream, "py/tax.py", TAX_PY);
    write(
        upstream,
        "docs/rounding.md",
        "# Rounding\n\nAmounts are rounded down.\n",
    );
    commit(
        2,
        "Add tax\n\nCo-authored-by: Claude <noreply@example.test>",
    );
    git(3, &["tag", "-a", "-m", "first release", "v1.0"]);
    git(
        4,
        &[
            "notes",
            "--ref",
            "refs/notes/ai",
            "add",
            "-m",
            "agent: claude-code\nmodel: anthropic/claude\n",
            "HEAD",
        ],
    );
    write(upstream, "src/price.rs", &PRICE_RS.replace("* 2", "* 3"));
    commit(5, "Triple the quote");
    let mirror = exo_tools::store::mirror_path(root, REPO);
    git(
        5,
        &[
            "clone",
            "--mirror",
            "--no-local",
            ".",
            mirror.to_str().unwrap(),
        ],
    );
    first
}
