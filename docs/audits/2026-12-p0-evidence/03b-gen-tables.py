#!/usr/bin/env python3
"""Check 0.3, run B: writes the per-hit tables of the three grep commands.

Run from the repository root, on commit 82c8c3f:

    python3 docs/audits/2026-12-p0-evidence/03b-gen-tables.py

It reruns each command with docs/audits/tools/src_grep.py, joins every hit with the
classification below (keyed by file and line) and fails when a hit has none or a
classification has no hit, so the row count of each table is the raw count.

Classes: "input-reachable defect", "internal invariant", "not applicable".
Finding ids are those of tests/audit_p0_03b.rs; H1 is a hypothesis, not a finding.
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
GREP = os.path.join(HERE, "..", "tools", "src_grep.py")

DEFECT = "input-reachable defect"
INVARIANT = "internal invariant"
NA = "not applicable"
TEST = (NA, "test code: inside a #[cfg(test)] item", "")
TESTKIT = (
    NA,
    "test support: src/git/testkit.rs is compiled into the library (pub mod testkit, "
    "src/git/mod.rs:15) but only tests and the fixtures of the evaluation call it; no "
    "tool or server path does",
    "",
)

COMMAND_NEW = {
    "src/git/mirror.rs:1222": TEST,
    "src/git/mod.rs:339": (
        INVARIANT,
        "ssh_command_is_free: `git config --get core.sshCommand` with literal arguments "
        "(src/git/mod.rs:342); no input reaches its command line. It is a second call "
        "site beside the wrapper, runs in the server's working directory, and has no "
        "time limit. It runs only for an ssh URL (src/git/mod.rs:429)",
        "",
    ),
    "src/git/mod.rs:419": (
        DEFECT,
        "run_git_input, the wrapper: every other git process starts here. Arguments are "
        "passed one by one and the exit status is checked, but the environment is "
        "inherited (only the eight location variables are removed, src/git/mod.rs:231) "
        "and hooks are switched off only by the vault callers, so the mirror commands "
        "run hooks (test p0_03b_3_mirror_commands_run_no_hook)",
        "P0-03b-3",
    ),
    "src/git/mod.rs:778": TEST,
    "src/git/testkit.rs:266": TESTKIT,
}

LOCATION = (
    INVARIANT,
    "one of the eight location variables removed from every git process "
    "(isolate_git_location, src/git/mod.rs:243, called at src/git/mod.rs:340 and :420); "
    "test git_location_variables_are_ignored sets all eight and the repository they "
    "name stays untouched",
    "",
)
HISTORY_WORD = (
    NA,
    "false match of GIT_[A-Z_]+: SIGNAL_GIT_AI_NOTE is the name of a commit signal, "
    "not an environment variable",
    "",
)
TESTKIT_ENV = (
    NA,
    "test support (src/git/testkit.rs, compiled into the library, called by tests "
    "only): the fixture git's own environment",
    "",
)

HARDENING = {
    "src/git/mirror.rs:1225": TEST,
    "src/git/mirror.rs:1226": TEST,
    "src/git/mod.rs:231": LOCATION,
    "src/git/mod.rs:232": LOCATION,
    "src/git/mod.rs:233": LOCATION,
    "src/git/mod.rs:234": LOCATION,
    "src/git/mod.rs:235": LOCATION,
    "src/git/mod.rs:236": LOCATION,
    "src/git/mod.rs:237": LOCATION,
    "src/git/mod.rs:238": LOCATION,
    "src/git/mod.rs:239": LOCATION,
    "src/git/mod.rs:244": LOCATION,
    "src/git/mod.rs:245": (
        DEFECT,
        "env_remove of the eight location variables is the only cleaning of the "
        "environment: there is no env_clear, so git configuration that arrives through "
        "GIT_CONFIG_COUNT, GIT_CONFIG_GLOBAL, GIT_CONFIG_PARAMETERS, HOME or "
        "GIT_TEMPLATE_DIR is in force for every git process",
        "P0-03b-3",
    ),
    "src/git/mod.rs:262": (
        NA,
        "reads EXOGRAPH_GIT_TIMEOUT_SECONDS, the server's own setting for the transfer "
        "limit; parsed as a positive integer, not passed to git",
        "",
    ),
    "src/git/mod.rs:284": (
        INVARIANT,
        "GIT_ASKPASS is set to the empty string for commands that talk to a remote "
        "(NO_PROMPT_ENV, applied at src/git/mod.rs:427): a constant",
        "",
    ),
    "src/git/mod.rs:336": (
        INVARIANT,
        "reads whether GIT_SSH_COMMAND or GIT_SSH is set, to leave the user's choice of "
        "ssh program alone; the value is not used. By design the user's ssh command is "
        "honoured",
        "",
    ),
    "src/git/mod.rs:377": (
        INVARIANT,
        "`-c core.hooksPath=/dev/null` of `git init` for a new vault: a constant "
        "(init_args, src/git/mod.rs:374)",
        "",
    ),
    "src/git/mod.rs:379": (
        INVARIANT,
        "`-c core.fsmonitor=false` of `git init` for a new vault: a constant",
        "",
    ),
    "src/git/mod.rs:427": (
        INVARIANT,
        "adds the constant NO_PROMPT_ENV to commands that talk to a remote",
        "",
    ),
    "src/git/mod.rs:430": (
        INVARIANT,
        "sets GIT_SSH_COMMAND to a constant, only for an ssh URL and only when neither "
        "the environment nor git's configuration names an ssh command",
        "",
    ),
    "src/git/mod.rs:434": (INVARIANT, "GIT_TERMINAL_PROMPT=0: a constant", ""),
    "src/git/mod.rs:435": (INVARIANT, "LC_ALL=C: a constant", ""),
    "src/git/mod.rs:621": TEST,
    "src/git/mod.rs:779": TEST,
    "src/git/mod.rs:780": TEST,
    "src/git/mod.rs:787": TEST,
    "src/git/testkit.rs:279": TESTKIT_ENV,
    "src/git/testkit.rs:293": TESTKIT_ENV,
    "src/git/testkit.rs:294": TESTKIT_ENV,
    "src/git/testkit.rs:295": TESTKIT_ENV,
    "src/git/testkit.rs:296": TESTKIT_ENV,
    "src/git/testkit.rs:297": TESTKIT_ENV,
    "src/git/testkit.rs:298": TESTKIT_ENV,
    "src/git/testkit.rs:299": TESTKIT_ENV,
    "src/git/testkit.rs:300": TESTKIT_ENV,
    "src/git/testkit.rs:301": TESTKIT_ENV,
    "src/git/testkit.rs:302": TESTKIT_ENV,
    "src/git/testkit.rs:303": TESTKIT_ENV,
    "src/git/testkit.rs:304": TESTKIT_ENV,
    "src/git/testkit.rs:305": TESTKIT_ENV,
    "src/history/index.rs:25": HISTORY_WORD,
    "src/history/index.rs:474": HISTORY_WORD,
    "src/history/index.rs:495": HISTORY_WORD,
    "src/history/index.rs:542": HISTORY_WORD,
    "src/history/index.rs:548": HISTORY_WORD,
    "src/history/notes.rs:32": HISTORY_WORD,
    "src/history/notes.rs:82": HISTORY_WORD,
    "src/history/notes.rs:111": HISTORY_WORD,
    "src/history/notes.rs:128": HISTORY_WORD,
    "src/history/trailers.rs:16": HISTORY_WORD,
    "src/mcp/commits.rs:37": (
        DEFECT,
        "`-c core.hooksPath=/dev/null` of every git command in a vault (NO_HOOKS). It "
        "holds: no hook of a hostile vault runs (test "
        "a_hosted_commit_runs_no_hook_monitor_editor_or_signer). It is not enough: the "
        "vault's own configuration still names filter programs that `git add -A` runs",
        "P0-03b-1",
    ),
    "src/mcp/commits.rs:39": (
        INVARIANT,
        "`-c core.fsmonitor=false` of every git command in a vault: a constant on the "
        "command line, which wins over the vault's config and over GIT_CONFIG_COUNT "
        "(tests a_hosted_commit_runs_no_hook_monitor_editor_or_signer and "
        "environment_config_cannot_re_enable_hooks_in_a_vault)",
        "",
    ),
    "src/mcp/commits.rs:308": TEST,
}

FORWARD = (
    NA,
    "a declaration or a forwarder inside the wrapper module: it adds no argument of "
    "its own",
    "",
)

CALL_SITES = {
    "src/git/mirror.rs:246": (
        DEFECT,
        "git clone --bare --no-local --quiet -c remote.origin.fetch=... -- <url> <tmp>: "
        "the URL (config) and the directory (config id) come after `--`, so neither "
        "can be an option (test command_running_urls_...). No hook is switched off: a "
        "reference-transaction hook named through the environment runs during the clone",
        "P0-03b-3",
    ),
    "src/git/mirror.rs:343": (
        DEFECT,
        "git fetch [--prune] --quiet -- <url> <refspecs>: URL and refspecs (config) "
        "after `--`. No hook is switched off: a hook file in the mirror, or one named "
        "through the environment, runs on every fetch",
        "P0-03b-3",
    ),
    "src/git/mirror.rs:354": (
        INVARIANT,
        "git ls-remote for the remote's default branch: the URL is placed after `--` "
        "(src/git/mod.rs:529-535); ls-remote changes no ref and runs no hook",
        "",
    ),
    "src/git/mirror.rs:369": (
        INVARIANT,
        "git for-each-ref --format=%(refname) in the mirror: literal arguments",
        "",
    ),
    "src/git/mirror.rs:384": (
        INVARIANT,
        "git update-ref --stdin fed `delete <name>` lines: the names are the mirror's "
        "own refs as for-each-ref printed them (src/git/mirror.rs:369), which git does "
        "not let hold a space, a newline or a control character, so a name cannot add "
        "a command; they reach standard input, not the command line. (The command "
        "changes refs, so the hooks of P0-03b-3 run here too)",
        "",
    ),
    "src/git/mirror.rs:417": (
        DEFECT,
        "git symbolic-ref HEAD <branch>: <branch> is what the remote's ls-remote "
        "answer names as its HEAD (git output), passed with no `--end-of-options` "
        "before it. The mirror must hold a ref that name resolves to "
        "(src/git/mirror.rs:409-415), and gix resolves names that start with `-`. Not "
        "reproduced: git serving a local repository only names targets under refs/; a "
        "server written for the purpose is needed. Observed worst case with plain git: "
        "`symbolic-ref HEAD -d` exits 128 and the sync of that repository fails",
        "H1 (hypothesis, not a finding)",
    ),
    "src/git/mirror.rs:1260": TEST,
    "src/git/mirror.rs:1657": TEST,
    "src/git/mirror.rs:1661": TEST,
    "src/git/mirror.rs:1707": TEST,
    "src/git/mirror.rs:1731": TEST,
    "src/git/mirror.rs:2284": TEST,
    "src/git/mirror.rs:2328": TEST,
    "src/git/mirror.rs:2384": TEST,
    "src/git/mod.rs:369": FORWARD,
    "src/git/mod.rs:370": (
        INVARIANT,
        "git -c core.hooksPath=/dev/null -c core.fsmonitor=false init -q <dir>: <dir> "
        "is the root joined with a vault id, and a vault id is org or "
        "<kind>/<name> with a name that starts with a letter or digit "
        "(VaultId::parse, src/access/vault_id.rs:116), so it cannot start with `-`; "
        "recorded by test no_tool_but_a_vault_creating_write_starts_git",
        "",
    ),
    "src/git/mod.rs:404": FORWARD,
    "src/git/mod.rs:512": FORWARD,
    "src/git/mod.rs:513": FORWARD,
    "src/git/mod.rs:519": FORWARD,
    "src/git/mod.rs:520": FORWARD,
    "src/git/mod.rs:525": FORWARD,
    "src/git/mod.rs:544": (
        INVARIANT,
        "git ls-remote --symref --quiet -- <url> <patterns>: the URL and the patterns "
        "(tracked refs of the config) are pushed after the literal `--` "
        "(src/git/mod.rs:529-543)",
        "",
    ),
    "src/git/mod.rs:625": TEST,
    "src/git/mod.rs:633": TEST,
    "src/git/mod.rs:648": TEST,
    "src/git/mod.rs:671": TEST,
    "src/git/mod.rs:697": TEST,
    "src/git/mod.rs:714": TEST,
    "src/git/mod.rs:794": TEST,
    "src/mcp/commits.rs:46": (
        DEFECT,
        "vault_git: runs git in the vault directory with -C and trusts what that "
        "directory says its repository is. A `.git` file that names a git directory "
        "elsewhere, or core.worktree in the vault's config, sends the commit out of the "
        "vault or brings outside files into it",
        "P0-03b-2",
    ),
    "src/mcp/commits.rs:146": (
        DEFECT,
        "git add -A in the vault, hosted mode: literal arguments, but git runs the "
        "clean and process filters the vault's own configuration (or a file it "
        "includes, or a repository nested in the vault) names for files that an "
        "attributes file assigns to them",
        "P0-03b-1",
    ),
    "src/mcp/commits.rs:147": (
        INVARIANT,
        "git diff --cached --name-only -z: literal arguments; it compares the index "
        "with HEAD and runs no filter, external diff or textconv (test "
        "a_hosted_commit_runs_no_hook_monitor_editor_or_signer)",
        "",
    ),
    "src/mcp/commits.rs:151": (
        INVARIANT,
        "git diff --cached --no-ext-diff --no-textconv ... -- .exograph/writes: "
        "literal arguments, external diff and textconv switched off on the command line",
        "",
    ),
    "src/mcp/commits.rs:168": (
        INVARIANT,
        "git commit -q --no-verify -m <message>: the message holds ids read from the "
        "vault's write log (file content) but is the value of -m, one argument, so it "
        "cannot be an option; signing is switched off on the command line. Where the "
        "commit lands is P0-03b-2, classified at src/mcp/commits.rs:46",
        "",
    ),
    "src/mcp/commits.rs:224": TEST,
    "src/mcp/commits.rs:231": TEST,
    "src/mcp/commits.rs:270": TEST,
    "src/mcp/commits.rs:319": TEST,
    "src/store/indexer.rs:940": (
        INVARIANT,
        "the indexer's poll: ls-remote with the config's URL and tracked refs, which "
        "the callee places after `--` (src/git/mod.rs:529-543)",
        "",
    ),
    "src/vault/append.rs:888": (
        INVARIANT,
        "note_append creating a vault: git init with the vault's directory, see "
        "src/git/mod.rs:370",
        "",
    ),
}

TABLES = [
    ("03b-command-new.tsv", r"Command::new", COMMAND_NEW),
    (
        "03b-git-hardening-words.tsv",
        r"env_clear|env_remove|\.env\(|\.envs\(|end-of-options|core\.hooksPath|core\.fsmonitor|safe\.directory|GIT_[A-Z_]+",
        HARDENING,
    ),
    (
        "03b-git-call-sites.tsv",
        r"run_git(_input)?\(|vault_git\(|init_working_tree\(|ls_remote(_with_default)?\(|remote_default_branch\(",
        CALL_SITES,
    ),
]


def main():
    failed = False
    for name, pattern, classes in TABLES:
        out = subprocess.run(
            [sys.executable, GREP, pattern], capture_output=True, text=True, check=True
        ).stdout
        rows = []
        seen = set()
        for line in out.splitlines():
            tag, rest = line.split("\t", 1)
            path, number, _text = rest.split(":", 2)
            key = f"{path}:{number}"
            seen.add(key)
            if key not in classes:
                print(f"{name}: no classification for {key}", file=sys.stderr)
                failed = True
                continue
            cls, reason, finding = classes[key]
            rows.append((path, number, f"{pattern} [{tag}]", cls, reason, finding))
        for key in classes:
            if key not in seen:
                print(f"{name}: classification without a hit: {key}", file=sys.stderr)
                failed = True
        with open(os.path.join(HERE, name), "w") as f:
            f.write("file\tline\tpattern_or_lint\tclass\treason\tfinding_id\n")
            for row in rows:
                f.write("\t".join(row) + "\n")
        counts = {}
        for row in rows:
            counts[row[3]] = counts.get(row[3], 0) + 1
        print(f"{name}\t{len(rows)} rows\t{counts}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
