//! The whole pipeline, end to end and from the outside: three fixture repositories in
//! several languages whose manifests depend on each other, an invented vault whose
//! anchors pin real fixture commits (notes written here, and a copy of `fixtures/vault`
//! with its anchors rewritten), a full sync, and the two standing checks of KICKOFF
//! rule 8.
//!
//! - **Rebuild.** Dump every table of every index file, delete `index/`, sync again from
//!   the mirrors, dump again: the two dumps are equal.
//! - **Incremental.** Push to the fixture origins, sync, and compare with a second root
//!   that was built from nothing at the same heads.
//!
//! A dump leaves out the columns the contract marks `state` and replaces every integer
//! id by the natural key of the row it names (contract rules 2 and 3). It is driven by
//! the table lists below, and a test checks those lists against the contract DDL, so a
//! table or a column that no list mentions fails the build's tests.
//!
//! Each table also says which module fills it. Every module is built, so every table
//! that is not reserved must hold rows after one sync of the fixture.
//!
//! "Identical answers" is checked twice: on the answers of the modules' own query
//! functions ([`module_answers`]), which is what the tools are made of, and on the
//! answers of the eight tools themselves ([`tool_answers`]): 111 distinct calls
//! through `mcp::call_tool`, at both verbosity levels, compared byte for byte, cursors
//! included. `status` reports `state` and is compared on what it says about content
//! only. `note_append` writes once per root through the tool
//! ([`write_through_the_tool`]); what it wrote is truth, and the other tools must serve
//! it identically from every index.
//!
//! A last test ([`the_tools_agree_with_each_other`]) holds the tools to one another:
//! the same symbol, note line, commit and resolved ref are the same JSON whichever tool
//! serves them, a cursor is refused by every call but its own, and the command line
//! exits non-zero with the error body when a tool fails.

use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};

use exograph::git::testkit::TestRepo;
use exograph::store::db::{CATALOG_SQL, SHARD_SQL};
use exograph::store::testkit::{self, wait_for_lease};
use exograph::store::{Catalog, RepoView, Root, SyncOptions, SyncReport, sync_all};
use exograph::util::{AuthorFields, Oid, author_id, line_id, note_checksum};
use exograph::{history, mcp, syntax, text, vault};
use rusqlite::{Connection, OpenFlags};
use serde_json::{Value, json};

// ---------------------------------------------------------------------------
// What the contract says about each table
// ---------------------------------------------------------------------------

/// The shard (`docs/contract/shard-v1.sql`), one table per line: its name, what fills
/// it, and its columns in the order of the DDL.
///
/// What fills it is the module the contract names (section 2.1), or `reserved` for a
/// table that stays empty until a later stage. Every other table must have rows after
/// one sync of the fixture.
///
/// A column is dumped as it is unless it is marked. `=state` is a column the contract
/// marks `state`, and `=own` is the table's own integer id: both are left out. `=blob`,
/// `=ref`, `=tree`, `=commit`, `=symkey`, `=repo` and `=note` are integer ids of another
/// table and are replaced by that row's natural key ([`natural_key`]). Positions inside
/// one file content or one commit (`local_id`, `ord`) are part of the answer, not ids.
/// A table whose only column is `rowid` is a full-text table.
///
/// `attr` comes from `refs/notes/ai`. The contract does not fix that format; the history
/// module reads the Git AI standard's authorship log, and the fixture carries two such
/// notes.
const SHARD_TABLES: &str = "
meta        store           key value
head        git             ref_id=own ref_name commit_oid indexed_at=state
blob        text            id=own oid lang bytes lines text parse
blob_text   text            rowid=blob
sym         syntax          blob_id=blob local_id parent kind name qname start_line end_line start_byte end_byte signature doc_start doc_end
ref         syntax          blob_id=blob local_id kind name enclosing line start_byte end_byte
dep         syntax          blob_id=blob local_id ecosystem role package version scope line
api         syntax          blob_id=blob local_id kind role name method source sym line
tree        git             id=own ref_id=ref path blob_id=blob mode
edge        syntax          ref_id=ref src_tree=tree src_ref dst_tree=tree dst_sym kind resolver tier
commits     history         id=own oid parents author_name author_email author_time committer_name committer_email commit_time subject
commit_text history         rowid=commit
chain       history         ref_id=ref ord commit_id=commit
change      history         commit_id=commit path status old_blob new_blob added deleted
symkey      history         id=own path qname kind
sym_touch   history         commit_id=commit key_id=symkey touch
contrib     history         commit_id=commit ord kind name email tool model signal tier
attr        history         commit_id=commit path start_line end_line contrib_ord
lineage     reserved        commit_id=commit old_key=symkey new_key=symkey method score
validity    reserved        key_id=symkey ref_id=ref from_ord to_ord from_time to_time
";

/// The catalog (`docs/contract/catalog-v1.sql`), in the same form.
///
/// The fixture gives every table its input: manifests that require packages another
/// fixture repository provides (`xedge`), a `.mailmap` (`identity`), a CODEOWNERS file
/// (`owner`), and a vault with an author record and a write-log entry.
const CATALOG_TABLES: &str = "
meta        store           key value
repo        git             id=own name url derived_head
repo_ref    git             repo_id=repo ref_name indexed_head indexed_at=state remote_head=state checked_at=state behind_since=state
xedge       syntax          src_repo=repo dst_repo=repo kind name src_path src_line dst_path dst_line resolver tier
identity    history         repo_id=repo email canonical_name canonical_email
owner       history         repo_id=repo ord pattern owner
note        vault           id=own vault path title type layer author checksum lines
note_text   vault           rowid=note
author      vault           vault id kind agent actor chain owners identity_trust model model_trust harness harness_trust origin
write       vault           vault id author_id session time note_path n_lines
write_read  vault           vault write_id ord kind target pin note_vault
obs         vault           note_id=note line line_id category provenance author_id by_date obs_date valid_from valid_to write_id
rel         vault           note_id=note line ord type target to_note=note to_line_id at
link        vault           note_id=note line ord repo repo_id=repo path fragment commit_oid drift basis drift_head
vec         reserved        owner_kind owner_key model dim embedding
";

/// For a column marked `=<kind>`: the table it points into, that table's id column,
/// and the expression that prints the natural key of its row `k`.
fn natural_key(kind: &str) -> (&'static str, &'static str, &'static str) {
    match kind {
        "blob" => ("blob", "id", "quote(k.oid)"),
        "ref" => ("head", "ref_id", "quote(k.ref_name)"),
        // Printed beside the ref's name, within which a path is unique.
        "tree" => ("tree", "id", "quote(k.path)"),
        "commit" => ("commits", "id", "quote(k.oid)"),
        "symkey" => (
            "symkey",
            "id",
            "quote(k.path) || ' ' || quote(k.qname) || ' ' || quote(k.kind)",
        ),
        "repo" => ("repo", "id", "quote(k.name)"),
        "note" => ("note", "id", "quote(k.vault) || ' ' || quote(k.path)"),
        other => panic!("no natural key is known for {other:?}"),
    }
}

/// The modules the contract names as filling a table (sections 2.1 and 2.2).
const MODULES: [&str; 6] = ["store", "git", "text", "syntax", "history", "vault"];

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Fill {
    /// The named module fills it, and the fixture gives it rows.
    By(&'static str),
    Reserved,
}

#[derive(Clone, Copy, Debug)]
enum Col {
    Plain,
    /// `state`, or the table's own id.
    LeftOut,
    /// An integer id of another table; the name is one [`natural_key`] knows.
    Key(&'static str),
}

#[derive(Clone, Debug)]
struct Table {
    name: &'static str,
    fill: Fill,
    cols: Vec<(&'static str, Col)>,
}

impl Table {
    /// For a full-text table, what its rowid is the id of.
    fn text_owner(&self) -> Option<&'static str> {
        match self.cols.as_slice() {
            [("rowid", Col::Key(owner))] => Some(owner),
            _ => None,
        }
    }
}

fn parse_tables(lines: &'static str) -> Vec<Table> {
    lines
        .lines()
        .filter(|line| !line.trim().is_empty())
        .map(|line| {
            let mut words = line.split_whitespace();
            let name = words.next().unwrap();
            let fill = match words.next().unwrap() {
                "reserved" => Fill::Reserved,
                module => {
                    assert!(MODULES.contains(&module), "no module is named {module:?}");
                    Fill::By(module)
                }
            };
            let cols = words
                .map(|word| match word.split_once('=') {
                    None => (word, Col::Plain),
                    Some((col, "state" | "own")) => (col, Col::LeftOut),
                    Some((col, kind)) => {
                        natural_key(kind);
                        (col, Col::Key(kind))
                    }
                })
                .collect();
            Table { name, fill, cols }
        })
        .collect()
}

// ---------------------------------------------------------------------------
// The canonical dump
// ---------------------------------------------------------------------------

/// The expression that prints the natural key of the row that `value` is the id of. A
/// reference to a row that does not exist prints as `DANGLING`, which no dump may hold.
fn key_expr(value: &str, kind: &str) -> String {
    let (table, id, natural) = natural_key(kind);
    format!(
        "CASE WHEN {value} IS NULL THEN 'NULL' ELSE coalesce(\
         (SELECT {natural} FROM \"{table}\" k WHERE k.\"{id}\" = {value}), 'DANGLING') END"
    )
}

fn query_rows(conn: &Connection, label: &str, sql: &str) -> Vec<String> {
    let mut stmt = conn
        .prepare(sql)
        .unwrap_or_else(|e| panic!("{label}: {e}\n{sql}"));
    let width = stmt.column_count();
    let mut rows = Vec::new();
    let mut query = stmt.query([]).unwrap();
    while let Some(row) = query.next().unwrap() {
        let mut line = label.to_string();
        for i in 0..width {
            line.push('|');
            line.push_str(&row.get::<_, String>(i).unwrap());
        }
        rows.push(line);
    }
    rows
}

/// Every row of every table of one index file, in a canonical form and order. Values
/// print as SQL literals, so a blob is hex and NULL is `NULL`.
fn dump_conn(conn: &Connection, tables: &[Table]) -> Vec<String> {
    let mut rows = Vec::new();
    for table in tables {
        let name = table.name;
        if let Some(owner) = table.text_owner() {
            // The index stores no text, so what can be compared is what a query can
            // see: which terms each document holds (and where, when the table keeps
            // positions), and each document's length, which ranking uses.
            conn.execute_batch(&format!(
                "DROP TABLE IF EXISTS temp.\"{name}_terms\";
                 CREATE VIRTUAL TABLE temp.\"{name}_terms\" USING fts5vocab('main', '{name}', 'instance');"
            ))
            .unwrap();
            rows.extend(query_rows(
                conn,
                name,
                &format!(
                    "SELECT {}, quote(t.term), quote(t.col), quote(t.\"offset\") FROM temp.\"{name}_terms\" t",
                    key_expr("t.doc", owner)
                ),
            ));
            rows.extend(query_rows(
                conn,
                &format!("{name}#doc"),
                &format!(
                    "SELECT {}, quote(t.sz) FROM \"{name}_docsize\" t",
                    key_expr("t.id", owner)
                ),
            ));
            continue;
        }
        let exprs: Vec<String> = table
            .cols
            .iter()
            .filter_map(|(col, how)| match how {
                Col::Plain => Some(format!("quote(t.\"{col}\")")),
                Col::LeftOut => None,
                Col::Key(kind) => Some(key_expr(&format!("t.\"{col}\""), kind)),
            })
            .collect();
        let sql = format!("SELECT {} FROM \"{name}\" t", exprs.join(", "));
        rows.extend(query_rows(conn, name, &sql));
    }
    rows.sort();
    rows
}

/// Checks a list against a database created from the contract DDL: the same tables, and
/// for each the same columns in the same order.
fn assert_list_covers(conn: &Connection, tables: &[Table]) {
    let text_tables: BTreeSet<&str> = tables
        .iter()
        .filter(|t| t.text_owner().is_some())
        .map(|t| t.name)
        .collect();
    let mut ordinary: BTreeSet<String> = BTreeSet::new();
    let mut virtual_tables: BTreeSet<String> = BTreeSet::new();
    let mut stmt = conn
        .prepare("SELECT name, sql FROM sqlite_master WHERE type = 'table'")
        .unwrap();
    let mut query = stmt.query([]).unwrap();
    while let Some(row) = query.next().unwrap() {
        let name: String = row.get(0).unwrap();
        let sql: String = row.get(1).unwrap();
        // `<name>_data`, `<name>_idx` and so on are a full-text table's own storage.
        let is_storage = text_tables.iter().any(|t| {
            name.strip_prefix(t)
                .is_some_and(|rest| rest.starts_with('_'))
        });
        if sql.starts_with("CREATE VIRTUAL TABLE") {
            virtual_tables.insert(name);
        } else if !is_storage && !name.starts_with("sqlite_") {
            ordinary.insert(name);
        }
    }
    let listed = |text: bool| -> BTreeSet<String> {
        tables
            .iter()
            .filter(|t| t.text_owner().is_some() == text)
            .map(|t| t.name.to_string())
            .collect()
    };
    assert_eq!(listed(false), ordinary, "tables of the contract DDL");
    assert_eq!(
        listed(true),
        virtual_tables,
        "full-text tables of the contract DDL"
    );

    for table in tables.iter().filter(|t| t.text_owner().is_none()) {
        let mut stmt = conn
            .prepare("SELECT name FROM pragma_table_info(?1) ORDER BY cid")
            .unwrap();
        let columns: Vec<String> = stmt
            .query_map([table.name], |r| r.get(0))
            .unwrap()
            .collect::<rusqlite::Result<_>>()
            .unwrap();
        let listed: Vec<&str> = table.cols.iter().map(|(c, _)| *c).collect();
        assert_eq!(listed, columns, "columns of {}", table.name);
    }
}

/// Number of rows per table. A full-text table counts its documents.
fn count_rows(conn: &Connection, tables: &[Table]) -> BTreeMap<&'static str, i64> {
    tables
        .iter()
        .map(|table| {
            let counted = match table.text_owner() {
                Some(_) => format!("{}_docsize", table.name),
                None => table.name.to_string(),
            };
            let n: i64 = conn
                .query_row(&format!("SELECT count(*) FROM \"{counted}\""), [], |r| {
                    r.get(0)
                })
                .unwrap();
            (table.name, n)
        })
        .collect()
}

/// The index files of a root, by their path under `index/`.
fn index_files(root: &Root) -> BTreeMap<String, PathBuf> {
    fn walk(dir: &Path, base: &Path, out: &mut BTreeMap<String, PathBuf>) {
        for entry in std::fs::read_dir(dir).unwrap() {
            let path = entry.unwrap().path();
            if path.is_dir() {
                walk(&path, base, out);
            } else if path.extension().is_some_and(|e| e == "sqlite") {
                let rel = path.strip_prefix(base).unwrap();
                out.insert(rel.to_string_lossy().into_owned(), path);
            }
        }
    }
    let mut out = BTreeMap::new();
    if root.index_dir().exists() {
        walk(&root.index_dir(), &root.index_dir(), &mut out);
    }
    out
}

const CATALOG_FILE: &str = "catalog-v1.sqlite";

/// The table list of an index file, from its path under `index/`.
fn tables_of(rel: &str) -> Vec<Table> {
    if rel == CATALOG_FILE {
        parse_tables(CATALOG_TABLES)
    } else {
        assert!(
            rel.starts_with("shards/") && rel.ends_with("-v1.sqlite"),
            "an index file the contract does not describe: {rel}"
        );
        parse_tables(SHARD_TABLES)
    }
}

/// Opens an index file the way another process would: read-only, straight from disk.
fn open_index_file(path: &Path) -> Connection {
    Connection::open_with_flags(path, OpenFlags::SQLITE_OPEN_READ_ONLY).unwrap()
}

type Dump = BTreeMap<String, Vec<String>>;

/// The canonical dump of every index file of a root.
fn dump_index(root: &Root) -> Dump {
    let files = index_files(root);
    assert!(files.contains_key(CATALOG_FILE), "{files:?}");
    for repo in &root.config.repos {
        let rel = format!("shards/{}-v1.sqlite", repo.id);
        assert!(
            files.contains_key(&rel),
            "no shard for {}: {files:?}",
            repo.id
        );
    }
    files
        .iter()
        .map(|(rel, path)| {
            let mut rows = dump_conn(&open_index_file(path), &tables_of(rel));
            // The vault summary of the last pass holds the files' times and inodes: it is
            // state, as `sync_error:` rows are, and not part of rebuild equality.
            let summary = format!("meta|'{}'|", exograph::vault::META_VAULT_SUMMARY);
            rows.retain(|r| !r.starts_with(&summary));
            let dangling: Vec<&String> = rows.iter().filter(|r| r.contains("DANGLING")).collect();
            assert!(dangling.is_empty(), "{rel}: {dangling:#?}");
            (rel.clone(), rows)
        })
        .collect()
}

/// Row counts per table: `catalog.<table>` for the catalog, and `shard.<table>` summed
/// over every repository.
fn count_index(root: &Root) -> BTreeMap<String, i64> {
    let mut total: BTreeMap<String, i64> = BTreeMap::new();
    for (rel, path) in index_files(root) {
        let file = if rel == CATALOG_FILE {
            "catalog"
        } else {
            "shard"
        };
        for (table, n) in count_rows(&open_index_file(&path), &tables_of(&rel)) {
            *total.entry(format!("{file}.{table}")).or_default() += n;
        }
    }
    total
}

/// Fails with the rows that differ, not with two whole dumps.
fn assert_same_dump(left: &Dump, right: &Dump, left_is: &str, right_is: &str) {
    let mut report = String::new();
    let files: BTreeSet<&String> = left.keys().chain(right.keys()).collect();
    let empty = Vec::new();
    for file in files {
        let (l, r) = (
            left.get(file).unwrap_or(&empty),
            right.get(file).unwrap_or(&empty),
        );
        if l == r {
            continue;
        }
        let a: BTreeSet<&String> = l.iter().collect();
        let b: BTreeSet<&String> = r.iter().collect();
        let only_a: Vec<&&String> = a.difference(&b).collect();
        let only_b: Vec<&&String> = b.difference(&a).collect();
        report.push_str(&format!(
            "\n{file}: {} rows against {}; {} only in the index {left_is}, {} only in the index {right_is}\n",
            l.len(),
            r.len(),
            only_a.len(),
            only_b.len()
        ));
        for row in only_a.iter().take(40) {
            report.push_str(&format!("  only {left_is}: {row}\n"));
        }
        for row in only_b.iter().take(40) {
            report.push_str(&format!("  only {right_is}: {row}\n"));
        }
    }
    assert!(
        report.is_empty(),
        "the index {left_is} differs from the index {right_is}:{report}"
    );
}

// ---------------------------------------------------------------------------
// Tool answers
// ---------------------------------------------------------------------------

/// What a call needs of a root before it can have an answer. The fixture's story takes
/// things away: a branch is deleted, a repository leaves the config, a default ref
/// changes. A call whose needs the root no longer meets fails, and that failure is the
/// answer the two indexes must agree on.
mod needs {
    /// The default ref of `pricing-core` is `main`.
    pub const CORE_DEFAULT: u8 = 1;
    /// `payments` has an indexed `main`.
    pub const PAYMENTS: u8 = 2;
    /// `payments` has an indexed `release`.
    pub const RELEASE: u8 = 4;
    /// `web` is configured and indexed.
    pub const WEB: u8 = 8;
    /// Every repository answers at its default ref.
    pub const ALL: u8 = CORE_DEFAULT | PAYMENTS | WEB;
}

/// Which of the [`needs`] a root meets.
fn holds(root: &Root) -> u8 {
    let tracks = |id: &str, name: &str, default: bool| {
        RepoView::open(root, id).is_ok_and(|view| {
            if default {
                view.default_head().ref_name == name
            } else {
                view.heads.iter().any(|head| head.ref_name == name)
            }
        })
    };
    let mut held = 0;
    if tracks(CORE, "refs/heads/main", true) {
        held |= needs::CORE_DEFAULT;
    }
    if tracks(PAYMENTS, "refs/heads/main", true) {
        held |= needs::PAYMENTS;
    }
    if tracks(PAYMENTS, "refs/heads/release", false) {
        held |= needs::RELEASE;
    }
    if tracks(WEB, "refs/heads/main", true) {
        held |= needs::WEB;
    }
    held
}

/// The calls whose answers are compared: every read-only tool, every `op`, both
/// verbosity levels, each kind of target and filter, paging and grouping. A call names
/// commits by ref, by date or by the fixture's own pinned commits, so the same list is
/// asked of every root.
fn tool_calls(o: &Origins) -> Vec<(&'static str, Value, u8)> {
    use needs::{ALL, CORE_DEFAULT, RELEASE};
    const P: u8 = needs::PAYMENTS;
    const W: u8 = needs::WEB;
    let core = CORE;
    let core_first = o.core_first.to_hex();
    let payments_first = o.payments_first.to_hex();
    let web_first = o.web_first.to_hex();
    let d = "detailed";
    vec![
        // ---- search ----
        ("search", json!({ "query": "price" }), 0),
        ("search", json!({ "query": "price", "verbosity": d }), 0),
        (
            "search",
            json!({ "query": "Pricing", "scope": ["notes", "commits"], "verbosity": d }),
            0,
        ),
        (
            "search",
            json!({ "query": "PricingClient", "mode": "literal", "case_sensitive": true,
                    "scope": ["code"], "repo": [core], "ref": "main", "verbosity": d }),
            0,
        ),
        (
            "search",
            json!({ "query": r"fn \w+\(", "mode": "regex", "scope": ["code"], "lang": ["rust"],
                    "limit": 5 }),
            0,
        ),
        (
            "search",
            json!({ "query": "quote", "scope": ["code"], "kind": ["function"], "verbosity": d }),
            0,
        ),
        ("search", json!({ "query": "quote", "group_by": "kind" }), 0),
        ("search", json!({ "query": "quote", "group_by": "path" }), 0),
        (
            "search",
            json!({ "query": "price", "scope": ["code", "notes", "commits", "diffs"],
                    "group_by": "repo" }),
            0,
        ),
        (
            "search",
            json!({ "query": "the", "scope": ["commits", "diffs"], "since": "2023-11-14",
                    "until": "2023-11-16", "verbosity": d }),
            0,
        ),
        (
            "search",
            json!({ "query": "price", "scope": ["commits", "diffs"],
                    "until": "2023-11-14T23:30:00Z" }),
            0,
        ),
        (
            "search",
            json!({ "query": "price", "scope": ["code"], "repo": [core], "ref": "main",
                    "as_of": core_first, "verbosity": d }),
            0,
        ),
        (
            "search",
            json!({ "query": "schema", "scope": ["commits", "diffs"],
                    "author": { "person": "Grace Fixture" }, "group_by": "author" }),
            0,
        ),
        (
            "search",
            json!({ "query": "pricing", "scope": ["notes"], "author": { "kind": "ai" },
                    "verbosity": d }),
            0,
        ),
        (
            "search",
            json!({ "query": "pricing", "scope": ["notes"], "kind": ["decision"],
                    "since": "2026-01-01", "until": "2026-12-31" }),
            0,
        ),
        (
            "search",
            json!({ "query": "legacy cache", "scope": ["notes"], "as_of": "2026-07-01",
                    "verbosity": d }),
            0,
        ),
        (
            "search",
            json!({ "query": "price", "scope": ["code"], "path": "src", "limit": 3 }),
            0,
        ),
        (
            "search",
            json!({ "query": "refund", "repo": ["example.test/acme/p*"], "ref": "main",
                    "scope": ["code", "commits"] }),
            0,
        ),
        (
            "search",
            json!({ "query": "refund", "scope": ["code"], "ref": "release", "verbosity": d }),
            RELEASE,
        ),
        // ---- read ----
        (
            "read",
            json!({ "repo": core, "path": "src/lib.rs", "ref": "main", "verbosity": d }),
            0,
        ),
        (
            "read",
            json!({ "repo": core, "path": "src/lib.rs", "ref": "main" }),
            0,
        ),
        (
            "read",
            json!({ "repo": core, "path": "src/lib.rs", "ref": "main",
                    "symbol": "PricingClient.price", "verbosity": d }),
            0,
        ),
        (
            "read",
            json!({ "repo": core, "path": "Cargo.toml", "ref": "main", "as_of": "2023-11-14" }),
            0,
        ),
        (
            "read",
            json!({ "repo": core, "path": "proto/pricing.proto", "ref": "main",
                    "lines": [1, 4] }),
            0,
        ),
        (
            "read",
            json!({ "repo": PAYMENTS, "path": "src/retry.rs", "lines": [12, 40],
                    "max_lines": 10, "verbosity": d }),
            P,
        ),
        (
            "read",
            json!({ "repo": PAYMENTS, "commit": "main", "verbosity": d }),
            P,
        ),
        (
            "read",
            json!({ "repo": PAYMENTS, "commit": "main", "path": "src/main.rs", "max_lines": 5 }),
            P,
        ),
        (
            "read",
            json!({ "repo": PAYMENTS, "commit": payments_first }),
            P,
        ),
        (
            "read",
            json!({ "anchor": format!("code://{core}/src/lib.rs#PricingClient.price@{core_first}"),
                    "verbosity": d }),
            0,
        ),
        (
            "read",
            json!({ "anchor": format!("code://{WEB}/src/quote.ts#L3-L5@{web_first}") }),
            W,
        ),
        (
            "read",
            json!({ "anchor": format!("code://{PAYMENTS}@{payments_first}"), "max_lines": 20 }),
            P,
        ),
        (
            "read",
            json!({ "repo": WEB, "path": "src/app.js", "as_of": web_first, "verbosity": d }),
            W,
        ),
        (
            "read",
            json!({ "note": "projects/pricing.md", "verbosity": d }),
            0,
        ),
        (
            "read",
            json!({ "note": "projects/pricing.md", "lines": [9, 12] }),
            0,
        ),
        ("read", json!({ "note": "Claims Intake" }), 0),
        (
            "read",
            json!({ "note": "sources/reviews/pricing-review-2026-11-28.md", "verbosity": d }),
            0,
        ),
        ("read", json!({ "note": WRITTEN_NOTE, "verbosity": d }), 0),
        // ---- symbol ----
        (
            "symbol",
            json!({ "op": "definitions", "name": "PricingClient" }),
            CORE_DEFAULT,
        ),
        (
            "symbol",
            json!({ "op": "definitions", "name": "PricingClient", "verbosity": d }),
            CORE_DEFAULT,
        ),
        (
            "symbol",
            json!({ "op": "definitions", "name": "price", "repo": [core], "ref": "main",
                    "kind": ["method"], "verbosity": d }),
            0,
        ),
        (
            "symbol",
            json!({ "op": "definitions", "name": "quote", "repo": ["example.test/acme/*"] }),
            CORE_DEFAULT,
        ),
        (
            "symbol",
            json!({ "op": "definitions", "name": "main", "limit": 1 }),
            P,
        ),
        (
            "symbol",
            json!({ "op": "references", "name": "round", "repo": [core], "ref": "main",
                    "verbosity": d }),
            0,
        ),
        (
            "symbol",
            json!({ "op": "references", "name": "quote" }),
            CORE_DEFAULT,
        ),
        (
            "symbol",
            json!({ "op": "callers", "name": "round", "repo": [core], "ref": "main",
                    "depth": 2, "verbosity": d }),
            0,
        ),
        (
            "symbol",
            json!({ "op": "callees", "name": "main", "repo": [PAYMENTS], "path": "src",
                    "depth": 3, "verbosity": d }),
            P,
        ),
        (
            "symbol",
            json!({ "op": "callees", "name": "PricingClient.price", "repo": [core],
                    "ref": "main" }),
            0,
        ),
        (
            "symbol",
            json!({ "op": "outline", "repo": [core], "path": "src/lib.rs", "ref": "main",
                    "verbosity": d }),
            0,
        ),
        (
            "symbol",
            json!({ "op": "outline", "repo": [WEB], "path": "src/quote.ts" }),
            W,
        ),
        (
            "symbol",
            json!({ "op": "outline", "repo": [PAYMENTS], "path": "svc/main.go",
                    "kind": ["function"], "verbosity": d }),
            P,
        ),
        // ---- map ----
        ("map", json!({}), 0),
        ("map", json!({ "verbosity": d }), 0),
        ("map", json!({ "node": "example.test", "verbosity": d }), 0),
        ("map", json!({ "node": "example.test/acme" }), 0),
        (
            "map",
            json!({ "node": core, "ref": "main", "verbosity": d }),
            0,
        ),
        ("map", json!({ "node": core }), 0),
        (
            "map",
            json!({ "node": format!("{core}/proto"), "ref": "main", "verbosity": d }),
            0,
        ),
        (
            "map",
            json!({ "node": format!("{PAYMENTS}/src"), "verbosity": d }),
            P,
        ),
        (
            "map",
            json!({ "node": PAYMENTS, "ref": "release" }),
            RELEASE,
        ),
        (
            "map",
            json!({ "node": WEB, "budget_tokens": 200, "verbosity": d }),
            W,
        ),
        // ---- history ----
        (
            "history",
            json!({ "op": "log", "repo": [core], "ref": "main", "path": "src", "verbosity": d }),
            0,
        ),
        ("history", json!({ "op": "log" }), ALL),
        (
            "history",
            json!({ "op": "log", "repo": [PAYMENTS], "first_parent": false, "verbosity": d }),
            P,
        ),
        (
            "history",
            json!({ "op": "log", "repo": [core], "ref": "main", "path": "src/lib.rs",
                    "symbol": "PricingClient.price" }),
            0,
        ),
        (
            "history",
            json!({ "op": "log", "since": "2023-11-14T23:00:00Z", "until": "2023-11-16" }),
            ALL,
        ),
        (
            "history",
            json!({ "op": "log", "repo": [core], "ref": "main", "since": core_first }),
            0,
        ),
        (
            "history",
            json!({ "op": "log", "author": { "person": "grace@example.test" },
                    "verbosity": d }),
            ALL,
        ),
        (
            "history",
            json!({ "op": "log", "author": { "kind": "ai" } }),
            ALL,
        ),
        ("history", json!({ "op": "log", "limit": 2 }), ALL),
        (
            "history",
            json!({ "op": "blame", "repo": [core], "path": "src/lib.rs", "ref": "main",
                    "verbosity": d }),
            0,
        ),
        (
            "history",
            json!({ "op": "blame", "repo": [PAYMENTS], "path": "src/refund.rs",
                    "lines": [1, 5] }),
            P,
        ),
        (
            "history",
            json!({ "op": "blame", "repo": [core], "path": "Cargo.toml", "ref": "main",
                    "until": core_first }),
            0,
        ),
        (
            "history",
            json!({ "op": "pickaxe", "query": "discount", "verbosity": d }),
            ALL,
        ),
        (
            "history",
            json!({ "op": "pickaxe", "query": r"fn \w+", "mode": "regex", "repo": [core],
                    "ref": "main" }),
            0,
        ),
        (
            "history",
            json!({ "op": "pickaxe", "query": "PricingClient", "limit": 2 }),
            ALL,
        ),
        (
            "history",
            json!({ "op": "activity", "group_by": "author" }),
            ALL,
        ),
        (
            "history",
            json!({ "op": "activity", "group_by": "month" }),
            ALL,
        ),
        (
            "history",
            json!({ "op": "activity", "group_by": "kind" }),
            ALL,
        ),
        (
            "history",
            json!({ "op": "activity", "group_by": "repo" }),
            ALL,
        ),
        (
            "history",
            json!({ "op": "activity", "group_by": "path", "repo": [core], "ref": "main",
                    "limit": 3 }),
            0,
        ),
        (
            "history",
            json!({ "op": "activity", "group_by": "author", "repo": [PAYMENTS],
                    "ref": "release", "first_parent": false }),
            RELEASE,
        ),
        // ---- links ----
        ("links", json!({ "repo": WEB }), W),
        ("links", json!({ "repo": WEB, "verbosity": d }), W),
        (
            "links",
            json!({ "repo": core, "direction": "in", "kind": ["package", "schema", "route"],
                    "verbosity": d }),
            0,
        ),
        (
            "links",
            json!({ "repo": core, "path": "src/lib.rs", "kind": ["anchor", "evidence"],
                    "verbosity": d }),
            0,
        ),
        (
            "links",
            json!({ "repo": core, "path": "src/lib.rs", "symbol": "PricingClient.price",
                    "kind": ["anchor"] }),
            0,
        ),
        (
            "links",
            json!({ "repo": PAYMENTS, "depth": 2, "group_by": "kind" }),
            P,
        ),
        (
            "links",
            json!({ "repo": core, "depth": 2, "group_by": "repo" }),
            CORE_DEFAULT,
        ),
        (
            "links",
            json!({ "repo": core, "group_by": "tier" }),
            CORE_DEFAULT,
        ),
        ("links", json!({ "repo": PAYMENTS, "limit": 2 }), P),
        ("links", json!({ "note": "projects/pricing.md" }), 0),
        (
            "links",
            json!({ "note": "projects/pricing.md", "verbosity": d }),
            0,
        ),
        (
            "links",
            json!({ "note": "Pricing", "direction": "out", "kind": ["anchor"],
                    "group_by": "drift" }),
            0,
        ),
        (
            "links",
            json!({ "note": "projects/pricing.md", "group_by": "author" }),
            0,
        ),
        (
            "links",
            json!({ "note": "projects/q1-plan.md", "kind": ["evidence"], "direction": "out",
                    "depth": 3 }),
            0,
        ),
        (
            "links",
            json!({ "note": WRITTEN_NOTE, "direction": "out", "depth": 2, "verbosity": d }),
            0,
        ),
        (
            "links",
            json!({ "note": "decisions/refund-window.md", "direction": "in", "depth": 2 }),
            0,
        ),
        // ---- note_append: calls that must not write, where the error is the point ----
        (
            "note_append",
            json!({ "note": "projects/pricing.md",
                    "expected_checksum": format!("sha256:{}", "0".repeat(64)),
                    "relations": [{ "type": "depends_on", "target": "Claims Intake" }] }),
            REFUSES,
        ),
        (
            "note_append",
            json!({ "note": "sources/reviews/pricing-review-2026-11-28.md",
                    "expected_checksum": format!("sha256:{}", "0".repeat(64)),
                    "relations": [{ "type": "depends_on", "target": "Pricing" }],
                    "verbosity": d }),
            REFUSES,
        ),
    ]
}

/// The need no root meets: the call is there for its error.
const REFUSES: u8 = 128;

/// The note the pipeline writes through `note_append`. The fixture's own writer
/// ([`write_vault`]) never touches it.
const WRITTEN_NOTE: &str = "projects/pipeline.md";

/// The agent the fixture's config lets write: alex's.
const AGENT: &str = "claude-code";

/// The vault the fixture's notes are in ([`write_vault`]): alex's own, which is also
/// where a write by [`AGENT`] acting for alex goes when it names no vault (contract
/// 7.3).
const VAULT: &str = "person/alex";

/// The directory of [`VAULT`] in a root.
fn vault_dir(root: &Root) -> PathBuf {
    root.vaults_dir().join(VAULT)
}

/// The session of one comparison: [`AGENT`] acting for alex, the chain
/// `person:alex > agent:claude-code`. It reads the fixture's notes, it may write, and
/// it never takes the lease.
fn session(root: &Root) -> mcp::Ctx {
    let ctx = testkit::open(root.clone(), Some(AGENT.to_string()), false).unwrap();
    assert!(
        ctx.may_write(),
        "the config lets {AGENT} act for alex: {:?}",
        ctx.caller
    );
    ctx
}

/// Answers of the tools to a fixed, broad set of calls ([`tool_calls`]), each paged
/// call followed to its second page.
///
/// - A call whose needs the root meets must succeed. One whose needs it does not meet
///   may fail, with `not_found` or `not_indexed`; never as a malformed call, and never
///   inside the server.
/// - Every answer has the shape of the contract ([`assert_contract_shape`]).
/// - `status` is called at both levels and must succeed; only what it says about the
///   index's content is kept ([`stable_status`]), because the rest is `state`
///   (contract rule 3).
/// - `note_append` is called only where it refuses; the writes that succeed are made
///   once per root by [`write_through_the_tool`], and their lines are served here by
///   `read`, `search` and `links`.
fn tool_answers(root: &Root, o: &Origins) -> Vec<(String, Value)> {
    let held = holds(root);
    let repo_ids: Vec<&str> = root.config.repos.iter().map(|r| r.id.as_str()).collect();
    // A configured repository without an index: `search` and `symbol` then answer
    // `not_indexed` instead of "nothing found", whatever else the root holds.
    let unindexed = repo_ids.iter().any(|id| RepoView::open(root, id).is_err());
    let mut ctx = session(root);
    let mut out: Vec<(String, Value)> = Vec::new();
    let mut succeeded: BTreeMap<&str, usize> = BTreeMap::new();
    // Every failure that should not be one, so that one run names them all.
    let mut unexpected: Vec<String> = Vec::new();
    let mut ask = |tool: &'static str, args: Value, needs: u8| -> Option<Value> {
        let name = format!("{tool} {args}");
        let answer = match mcp::call_tool(&mut ctx, tool, &args) {
            Ok(value) => {
                assert_contract_shape(tool, &args, &value, &repo_ids);
                *succeeded.entry(tool).or_default() += 1;
                out.push((name, value.clone()));
                return Some(value);
            }
            Err(e) => e,
        };
        let allowed: &[&str] = if needs == REFUSES {
            &["stale_checksum", "refused"]
        } else {
            &["not_found", "not_indexed"]
        };
        let found_nothing_yet =
            unindexed && matches!(tool, "search" | "symbol") && answer.code() == "not_indexed";
        if needs & !held == 0 && !found_nothing_yet {
            unexpected.push(format!(
                "{name} failed on a root that has what it needs: {answer}"
            ));
        } else if !allowed.contains(&answer.code()) {
            unexpected.push(format!("{name}: {answer}"));
        }
        out.push((name, answer.to_json()));
        None
    };
    for (tool, args, needs) in tool_calls(o) {
        let Some(first) = ask(tool, args.clone(), needs) else {
            continue;
        };
        // A page that says there is more is followed once: the cursor is part of the
        // answer, and it must mean the same in both indexes.
        if let Some(cursor) = first.get("cursor") {
            let mut next = args;
            next["cursor"] = cursor.clone();
            ask(tool, next, needs).expect("the call has an answer");
        }
    }
    for args in [
        json!({}),
        json!({ "verbosity": "detailed" }),
        json!({ "repo": [CORE], "verbosity": "detailed" }),
    ] {
        let status = mcp::call_tool(&mut ctx, "status", &args)
            .unwrap_or_else(|e| panic!("status {args}: {e}"));
        assert_contract_shape("status", &args, &status, &repo_ids);
        *succeeded.entry("status").or_default() += 1;
        out.push((format!("status {args}"), stable_status(&status)));
    }

    assert!(unexpected.is_empty(), "{}", unexpected.join("\n"));
    let distinct: BTreeSet<&String> = out.iter().map(|(name, _)| name).collect();
    assert_eq!(distinct.len(), out.len(), "every call is asked once");
    let total: usize = succeeded.values().sum();
    if held & needs::ALL == needs::ALL {
        // 111 are asked on the full fixture and 109 succeed (106 once `release` is
        // gone); the two that do not are the writes that must be refused.
        assert!(total >= 100, "{total} calls succeeded: {succeeded:?}");
        for tool in [
            "search", "read", "symbol", "map", "history", "links", "status",
        ] {
            assert!(
                succeeded.get(tool).is_some_and(|n| *n >= 3),
                "{tool}: {succeeded:?}"
            );
        }
    } else {
        // What the edited config leaves: one repository on another default ref, one
        // whose only tracked ref is gone and which therefore has no index, and the
        // vault. 63 of 106 succeed there; four searches that find nothing in what is
        // indexed are `not_indexed`, because of the repository that is not.
        assert!(total >= 60, "{total} calls succeeded: {succeeded:?}");
    }
    out
}

/// What `status` says that is a function of truth: the indexed commit of each tracked
/// ref and the counts of what the index holds. Lag, times of indexing and checking,
/// the remote's head and the role of the process are `state`.
fn stable_status(status: &Value) -> Value {
    let repos: Vec<Value> = status["repos"]
        .as_array()
        .unwrap()
        .iter()
        .map(|repo| {
            let mut kept = serde_json::Map::new();
            for key in [
                "repo",
                "ref",
                "indexed",
                "blobs",
                "text_bytes",
                "symbols",
                "commits",
                "skipped",
            ] {
                if let Some(value) = repo.get(key) {
                    kept.insert(key.to_string(), value.clone());
                }
            }
            Value::Object(kept)
        })
        .collect();
    json!({
        "repos": repos,
        "vault": status["vault"],
        "author": status.get("author"),
        "schema": status["server"]["schema"],
        "principal": status["server"]["principal"],
        "configured": status["totals"]["repos"],
    })
}

// ---------------------------------------------------------------------------
// The shape every answer has
// ---------------------------------------------------------------------------

fn is_hex(text: &str, len: usize) -> bool {
    text.len() == len && text.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
}

fn is_rfc3339_utc(text: &str) -> bool {
    let b = text.as_bytes();
    b.len() == 20
        && b[4] == b'-'
        && b[7] == b'-'
        && b[10] == b'T'
        && b[13] == b':'
        && b[16] == b':'
        && b[19] == b'Z'
        && b.iter()
            .enumerate()
            .all(|(i, c)| [4, 7, 10, 13, 16, 19].contains(&i) || c.is_ascii_digit())
}

/// Fields that only `verbosity: detailed` adds (contract 3.2, below each `// detailed`),
/// by the path of keys that leads to them; `*` stands for the items of a list.
fn detailed_only(tool: &str) -> &'static [&'static str] {
    match tool {
        "search" => &[
            "hits.*.text",
            "hits.*.signature",
            "hits.*.line",
            "hits.*.commit",
        ],
        "read" => &["outline", "cited_by", "lines", "commit"],
        "symbol" => &[
            "symbols.*.signature",
            "symbols.*.parent",
            "symbols.*.refs",
            "edges.*.text",
        ],
        "map" => &[
            "languages",
            "manifests",
            "entry_points",
            "routes",
            "top_modules",
            "churn",
            "owners",
        ],
        "history" => &[
            "commits.*.author",
            "commits.*.parents",
            "commits.*.body",
            "commits.*.files",
            "commits.*.symbols",
            "commits.*.contrib",
            "blame.*.commit.author",
            "blame.*.commit.parents",
            "blame.*.commit.body",
            "blame.*.commit.files",
            "blame.*.commit.symbols",
            "blame.*.commit.contrib",
        ],
        "links" => &["edges.*.text"],
        "note_append" => &["text", "served"],
        "status" => &[
            "author",
            "repos.*.indexed_at",
            "repos.*.remote",
            "repos.*.checked_at",
            "repos.*.blobs",
            "repos.*.text_bytes",
            "repos.*.symbols",
            "repos.*.commits",
            "repos.*.skipped",
        ],
        other => panic!("no tool is named {other}"),
    }
}

/// True when `value` holds anything at `path` ([`detailed_only`]).
fn has_path(value: &Value, path: &str) -> bool {
    let (key, rest) = match path.split_once('.') {
        Some((key, rest)) => (key, Some(rest)),
        None => (path, None),
    };
    if key == "*" {
        return value.as_array().is_some_and(|items| {
            items
                .iter()
                .any(|item| rest.is_none_or(|rest| has_path(item, rest)))
        });
    }
    match (value.get(key), rest) {
        (None, _) => false,
        (Some(_), None) => true,
        (Some(inner), Some(rest)) => has_path(inner, rest),
    }
}

/// Checks one answer against the contract, whatever tool gave it:
///
/// - it reads into the tool's response type and writes out as the same JSON, so it has
///   no field the contract does not name and none of another type;
/// - at `concise` it has none of the fields below a `// detailed` line;
/// - `cursor` is present exactly when `more` is true;
/// - every location is written one way ([`assert_locations`]): a configured repository
///   id, a full lowercase commit id, `[first, last]` with first at least 1 and not
///   after last, a note with its `sha256:` checksum, a 12-digit line id;
/// - every `resolved` entry has the same six fields, a full ref name and a UTC time.
fn assert_contract_shape(tool: &str, args: &Value, answer: &Value, repo_ids: &[&str]) {
    use mcp::types as t;
    fn round_trip<T: serde::de::DeserializeOwned + serde::Serialize>(what: &str, answer: &Value) {
        let typed: T = serde_json::from_value(answer.clone())
            .unwrap_or_else(|e| panic!("{what}: not the contract's shape: {e}\n{answer}"));
        assert_eq!(&serde_json::to_value(&typed).unwrap(), answer, "{what}");
    }
    let what = format!("{tool} {args}");
    match tool {
        "search" => round_trip::<t::SearchResult>(&what, answer),
        "read" => round_trip::<t::ReadResult>(&what, answer),
        "symbol" => round_trip::<t::SymbolResult>(&what, answer),
        "map" => round_trip::<t::MapResult>(&what, answer),
        "history" => round_trip::<t::HistoryResult>(&what, answer),
        "links" => round_trip::<t::LinksResult>(&what, answer),
        "note_append" => round_trip::<t::AppendResult>(&what, answer),
        "status" => round_trip::<t::StatusResult>(&what, answer),
        other => panic!("no tool is named {other}"),
    }
    if args.get("verbosity").and_then(Value::as_str) != Some("detailed") {
        for path in detailed_only(tool) {
            assert!(!has_path(answer, path), "{what}: concise answer has {path}");
        }
    }
    if let Some(more) = answer.get("more") {
        assert_eq!(
            answer.get("cursor").is_some(),
            more == &json!(true),
            "{what}: a cursor exactly when there is more"
        );
    }
    if let Some(resolved) = answer.get("resolved") {
        let entries = resolved.as_array().unwrap();
        assert!(!entries.is_empty(), "{what}: an empty resolved is left out");
        for entry in entries {
            let entry = entry.as_object().unwrap();
            let keys: Vec<&str> = entry.keys().map(String::as_str).collect();
            assert_eq!(
                keys,
                ["as", "commit", "commit_time", "input", "ref", "repo"],
                "{what}"
            );
            let field = |key: &str| entry[key].as_str().unwrap();
            assert!(["commit", "ref", "date"].contains(&field("as")), "{what}");
            assert!(repo_ids.contains(&field("repo")), "{what}: {entry:?}");
            assert!(field("ref").starts_with("refs/"), "{what}: {entry:?}");
            assert!(is_hex(field("commit"), 40), "{what}: {entry:?}");
            assert!(is_rfc3339_utc(field("commit_time")), "{what}: {entry:?}");
            assert!(!field("input").is_empty(), "{what}");
        }
    }
    assert_locations(&what, answer, repo_ids);
}

/// Walks an answer and checks everything in it that is a location or names a commit.
fn assert_locations(what: &str, value: &Value, repo_ids: &[&str]) {
    match value {
        Value::Array(items) => {
            for item in items {
                assert_locations(what, item, repo_ids);
            }
        }
        Value::Object(map) => {
            let text = |key: &str| map.get(key).and_then(Value::as_str);
            // A code or commit location, the bare `{repo}` end of a link, a resolved
            // entry: whatever says `repo` holds a repository id as the config writes
            // them. An anchor may name a repository that is not mirrored (its drift is
            // `unresolved`), so only the form is checked here; `resolved` entries are
            // checked against the config by the caller.
            if let Some(repo) = text("repo") {
                let known = repo_ids.contains(&repo);
                let formed = repo.split('/').count() >= 3
                    && repo.split('/').all(|part| !part.is_empty())
                    && !repo.contains(char::is_whitespace)
                    && !repo.ends_with(".git");
                assert!(known || formed, "{what}: repository {repo:?} in {value}");
            }
            if let Some(commit) = map.get("commit")
                && let Some(commit) = commit.as_str()
            {
                assert!(is_hex(commit, 40), "{what}: commit {commit:?} in {value}");
            }
            if map.contains_key("repo") && map.contains_key("path") && map.contains_key("commit") {
                let path = text("path").unwrap();
                assert!(
                    !path.is_empty() && !path.starts_with('/') && !path.contains('\\'),
                    "{what}: path {path:?}"
                );
            }
            if let Some(note) = text("note")
                && map.contains_key("checksum")
            {
                assert!(
                    note.ends_with(".md") && !note.starts_with('/'),
                    "{what}: {note:?}"
                );
                let checksum = text("checksum").unwrap();
                assert!(
                    checksum
                        .strip_prefix("sha256:")
                        .is_some_and(|hex| is_hex(hex, 64)),
                    "{what}: checksum {checksum:?}"
                );
            }
            if let Some(line_id) = text("line_id") {
                assert!(is_hex(line_id, 12), "{what}: line id {line_id:?}");
            }
            // `lines` is a span wherever a location or a blame span carries it; in a
            // detailed note read it is the list of observation lines.
            if let Some(Value::Array(lines)) = map.get("lines")
                && lines.iter().all(Value::is_number)
            {
                let span: Vec<u64> = lines.iter().filter_map(Value::as_u64).collect();
                assert!(
                    span.len() == 2 && span[0] >= 1 && span[0] <= span[1],
                    "{what}: lines {lines:?}"
                );
            }
            for key in ["time", "commit_time"] {
                if let Some(time) = text(key) {
                    assert!(is_rfc3339_utc(time), "{what}: {key} {time:?}");
                }
            }
            for inner in map.values() {
                assert_locations(what, inner, repo_ids);
            }
        }
        _ => {}
    }
}

// ---------------------------------------------------------------------------
// The one write
// ---------------------------------------------------------------------------

/// Writes to the vault through `note_append`, as a session would: it searches and
/// reads first, creates [`WRITTEN_NOTE`] with one call at `concise`, and appends to it
/// with one at `detailed`. Returns the two answers.
///
/// The write is truth from then on: the note, the author record and the log entry are
/// files of the vault. What it answered is compared with what the other tools serve
/// from an index built before and after a rebuild ([`assert_written_is_served`]).
fn write_through_the_tool(root: &Root, o: &Origins) -> [Value; 2] {
    let repo_ids: Vec<&str> = root.config.repos.iter().map(|r| r.id.as_str()).collect();
    let mut ctx = session(root);
    let anchor = format!("code://{CORE}/src/lib.rs#round@{}", o.core_first);
    for (tool, args) in [
        ("search", json!({ "query": "round" })),
        (
            "read",
            json!({ "repo": CORE, "path": "src/lib.rs", "symbol": "round", "ref": "main" }),
        ),
        (
            "read",
            json!({ "note": "sources/reviews/pricing-review-2026-11-28.md" }),
        ),
        (
            "history",
            json!({ "op": "log", "repo": [CORE], "ref": "main", "path": "src/lib.rs" }),
        ),
    ] {
        mcp::call_tool(&mut ctx, tool, &args).unwrap_or_else(|e| panic!("{tool} {args}: {e}"));
    }
    let create = json!({
        "note": WRITTEN_NOTE,
        "title": "Pipeline",
        "type": "project",
        "model": "anthropic/claude-fable-5-2",
        "observations": [{
            "category": "fact",
            "text": format!("Prices are rounded by {anchor}"),
            "provenance": "inferred",
            "date": "2026-11-28",
            "sources": [{ "title": "Pricing review 2026-11-28", "at": "m4" }]
        }],
        "relations": [{ "type": "depends_on", "target": "Pricing" }]
    });
    let created = mcp::call_tool(&mut ctx, "note_append", &create)
        .unwrap_or_else(|e| panic!("note_append {create}: {e}"));
    assert_contract_shape("note_append", &create, &created, &repo_ids);
    let append = json!({
        "note": WRITTEN_NOTE,
        "expected_checksum": created["checksum"],
        "model": "anthropic/claude-fable-5-2",
        "observations": [{
            "category": "status",
            "text": "Rounding was to the nearest whole unit",
            "provenance": "stated",
            "effective_from": "2026-06-10",
            "effective_to": "2026-07-27",
            "date": "2026-07-27",
            "sources": [{ "title": "Pricing review 2026-11-28", "at": "m9" }]
        }],
        "verbosity": "detailed"
    });
    let appended = mcp::call_tool(&mut ctx, "note_append", &append)
        .unwrap_or_else(|e| panic!("note_append {append}: {e}"));
    assert_contract_shape("note_append", &append, &appended, &repo_ids);
    assert_eq!(created["write_id"], format!("{}.1", ctx.session));
    assert_eq!(appended["write_id"], format!("{}.2", ctx.session));
    assert_eq!(created["author"], appended["author"]);
    assert_eq!(created["author"]["actor"], format!("agent:{AGENT}"));
    assert_eq!(appended["served"]["tools"]["read"], 2);
    assert!(
        appended["served"]["code"]
            .as_array()
            .unwrap()
            .iter()
            .any(|a| a.as_str().unwrap().contains("#round@")),
        "{appended}"
    );
    [created, appended]
}

/// What the two writes answered is what the index serves, from whichever index: the
/// note at the checksum of the second write, each written line under its line id with
/// the write that wrote it and the author it was stamped with, and the evidence of the
/// first line.
fn assert_written_is_served(root: &Root, written: &[Value; 2]) {
    let [created, appended] = written;
    let mut ctx = session(root);
    let read = mcp::call_tool(
        &mut ctx,
        "read",
        &json!({ "note": WRITTEN_NOTE, "verbosity": "detailed" }),
    )
    .unwrap();
    assert_eq!(read["loc"]["checksum"], appended["checksum"]);
    let lines = read["lines"].as_array().unwrap();
    for (answer, at) in [(created, 0), (appended, 0)] {
        let line_id = &answer["written"][at]["line_id"];
        let line = lines
            .iter()
            .find(|line| &line["loc"]["line_id"] == line_id)
            .unwrap_or_else(|| panic!("line {line_id} is not served: {read}"));
        assert_eq!(line["write_id"], answer["write_id"], "{line}");
        assert_eq!(line["author"], answer["author"], "{line}");
        assert_eq!(line["loc"]["checksum"], appended["checksum"]);
    }
    for text in appended["text"].as_array().unwrap() {
        assert!(
            read["text"]
                .as_str()
                .unwrap()
                .contains(text.as_str().unwrap()),
            "{text} is not in the note"
        );
    }
    let links = mcp::call_tool(
        &mut ctx,
        "links",
        &json!({ "note": WRITTEN_NOTE, "direction": "out", "kind": ["evidence"] }),
    )
    .unwrap();
    let first = &created["written"][0]["line_id"];
    assert!(
        links["edges"]
            .as_array()
            .unwrap()
            .iter()
            .any(|edge| { &edge["from"]["line_id"] == first && edge["to"]["symbol"] == "round" }),
        "{links}"
    );
    let status = mcp::call_tool(&mut ctx, "status", &json!({ "verbosity": "detailed" })).unwrap();
    assert_eq!(status["author"]["actor"], format!("agent:{AGENT}"));
    assert_eq!(
        status["server"]["chain"],
        json!(["person:alex", format!("agent:{AGENT}")])
    );
}

/// Copies what [`write_through_the_tool`] left in the vault of `from` into the vault of
/// `to`: the note, the author records and the write log. They are truth, so a root
/// built from nothing to be compared with `from` has to hold them too.
fn copy_tool_writes(from: &Root, to: &Root) {
    let (source, target) = (vault_dir(from), vault_dir(to));
    let mut copied = 0;
    for (path, bytes) in files_under(&source) {
        let rel = path.strip_prefix(&source).unwrap();
        let ours = rel.starts_with(".exograph") || rel == Path::new(WRITTEN_NOTE);
        let dest = target.join(rel);
        if ours && !dest.exists() {
            std::fs::create_dir_all(dest.parent().unwrap()).unwrap();
            std::fs::write(dest, bytes).unwrap();
            copied += 1;
        }
    }
    assert!(
        copied >= 3,
        "the note, its author record and its log: {copied}"
    );
}

/// A module's answer as JSON: the value, or the error it gave.
fn answer<T: serde::Serialize>(result: exograph::Result<T>) -> Value {
    match result {
        Ok(value) => serde_json::to_value(value).unwrap(),
        Err(e) => e.to_json(),
    }
}

/// Answers of the modules' own query functions to a fixed set of questions, over every
/// repository of the config and over the vault: code search with its symbol decoration,
/// symbols and edges, the descriptors `map` is made of, history, and notes with their
/// drift and links. These are what the tools serve, so two indexes that give the same
/// answers here give the same answers to a client.
fn module_answers(root: &Root) -> Vec<(String, Value)> {
    let mut out: Vec<(String, Value)> = Vec::new();
    let words = |query: &str| text::Pattern {
        query: query.to_string(),
        mode: text::SearchMode::Words,
        case_sensitive: false,
    };
    for repo in &root.config.repos {
        let id = repo.id.as_str();
        let mut put = |what: &str, value: Value| out.push((format!("{id}: {what}"), value));
        let view = match RepoView::open(root, id) {
            Ok(view) => view,
            Err(e) => {
                put("open", e.to_json());
                continue;
            }
        };
        let head = view.default_head().clone();

        for (query, mode) in [
            ("price", text::SearchMode::Words),
            ("quote", text::SearchMode::Literal),
            (r"fn \w+\(", text::SearchMode::Regex),
        ] {
            let query = text::CodeQuery {
                pattern: text::Pattern {
                    query: query.to_string(),
                    mode,
                    case_sensitive: false,
                },
                limit: 100,
                detailed: true,
                ..Default::default()
            };
            put(
                &format!("text::search {:?}", query.pattern.query),
                answer(text::search(&view, &head, &query)),
            );
        }

        for name in [
            "PricingClient",
            "PricingClient.price",
            "round",
            "quote",
            "total",
            "showQuote",
        ] {
            let query = syntax::SymbolQuery {
                name: name.to_string(),
                path: None,
                kinds: Vec::new(),
                depth: 3,
                limit: 100,
                detailed: true,
            };
            put(
                &format!("syntax::definitions {name}"),
                answer(syntax::definitions(&view, &head, &query)),
            );
            put(
                &format!("syntax::references {name}"),
                answer(syntax::references(&view, &head, &query)),
            );
            put(
                &format!("syntax::callers {name}"),
                answer(syntax::callers(&view, &head, &query)),
            );
            put(
                &format!("syntax::callees {name}"),
                answer(syntax::callees(&view, &head, &query)),
            );
        }
        let paths: Vec<String> = view
            .conn
            .prepare("SELECT path FROM tree WHERE ref_id = ?1 ORDER BY path")
            .unwrap()
            .query_map([head.ref_id], |r| r.get(0))
            .unwrap()
            .collect::<rusqlite::Result<_>>()
            .unwrap();
        for path in &paths {
            put(
                &format!("syntax::outline {path}"),
                answer(syntax::outline(&view, &head, path, true)),
            );
        }
        put(
            "syntax::languages",
            answer(syntax::languages(&view, &head, None)),
        );
        put(
            "syntax::manifests",
            answer(syntax::manifests(&view, &head, None)),
        );
        put(
            "syntax::entry_points",
            answer(syntax::entry_points(&view, &head, None)),
        );
        put("syntax::routes", answer(syntax::routes(&view, &head, None)));
        put(
            "syntax::top_modules",
            answer(syntax::top_modules(&view, &head, None, 20)),
        );

        let history_query = |first_parent: bool, group_by: Option<&str>| history::HistoryQuery {
            first_parent,
            group_by: group_by.map(str::to_string),
            limit: 100,
            detailed: true,
            ..Default::default()
        };
        let log = history::log(&view, &head, &history_query(true, None));
        if let Ok(commits) = &log {
            for commit in commits {
                put(
                    &format!("history::diff_text {}", commit.subject),
                    answer(history::diff_text(&view, &commit.loc.commit, None)),
                );
            }
        }
        put("history::log", answer(log));
        put(
            "history::log of every commit",
            answer(history::log(&view, &head, &history_query(false, None))),
        );
        put(
            "history::log src",
            answer(history::log(
                &view,
                &head,
                &history::HistoryQuery {
                    path: Some("src".into()),
                    ..history_query(true, None)
                },
            )),
        );
        for group_by in ["author", "month", "kind", "path"] {
            put(
                &format!("history::activity {group_by}"),
                answer(history::activity(
                    &view,
                    &head,
                    &history_query(true, Some(group_by)),
                )),
            );
        }
        for path in paths.iter().filter(|p| p.starts_with("src/")) {
            put(
                &format!("history::blame {path}"),
                answer(history::blame(
                    &view,
                    &head,
                    &history::HistoryQuery {
                        path: Some(path.clone()),
                        ..history_query(true, None)
                    },
                )),
            );
        }
        put("history::churn", answer(history::churn(&view, &head, None)));
        put(
            "history::search",
            answer(history::search(
                &view,
                &head,
                &history::CommitQuery {
                    pattern: words("the"),
                    messages: true,
                    diffs: true,
                    limit: 100,
                    detailed: true,
                    ..Default::default()
                },
            )),
        );
    }

    let catalog = Catalog::open_ro(root).unwrap();
    let conn = &catalog.conn;
    let mut put = |what: String, value: Value| out.push((format!("vault: {what}"), value));
    for query in ["pricing", "refund window", "client"] {
        let query = vault::NoteQuery {
            pattern: words(query),
            limit: 100,
            detailed: true,
            ..Default::default()
        };
        put(
            format!("search {:?}", query.pattern.query),
            answer(vault::search(conn, root, &query)),
        );
    }
    let notes: Vec<String> = conn
        .prepare("SELECT path FROM note ORDER BY path")
        .unwrap()
        .query_map([], |r| r.get(0))
        .unwrap()
        .collect::<rusqlite::Result<_>>()
        .unwrap();
    for note in &notes {
        put(
            format!("read {note}"),
            answer(vault::read(conn, root, note, None, 2000, true)),
        );
        let subject = vault::LinkSubject::Note {
            vault: None,
            note: note.clone(),
            line_id: None,
        };
        put(
            format!("links {note}"),
            answer(vault::links(conn, root, &subject, true, true, true)),
        );
        put(
            format!("links_walk {note}"),
            answer(vault::links_walk(
                conn,
                root,
                &subject,
                true,
                true,
                &[],
                3,
                false,
            )),
        );
    }
    for repo in [CORE, PAYMENTS, WEB] {
        let subject = vault::LinkSubject::Code {
            repo: repo.to_string(),
            path: None,
            symbol: None,
        };
        put(
            format!("links {repo}"),
            answer(vault::links(conn, root, &subject, true, true, true)),
        );
        put(
            format!("notes_citing {repo}"),
            answer(vault::notes_citing(conn, repo, "", None)),
        );
    }
    put(
        "notes_citing src/lib.rs".to_string(),
        answer(vault::notes_citing(
            conn,
            CORE,
            "src/lib.rs",
            Some([10, 14]),
        )),
    );
    out
}

/// Fails with the answers that differ, not with two whole lists.
fn assert_same_answers(left: &[(String, Value)], right: &[(String, Value)], what: &str) {
    let names = |answers: &[(String, Value)]| -> Vec<String> {
        answers.iter().map(|(name, _)| name.clone()).collect()
    };
    assert_eq!(names(left), names(right), "the questions asked, {what}");
    for ((name, l), (_, r)) in left.iter().zip(right) {
        assert_eq!(l, r, "{name}, {what}");
    }
}

/// Rows of a query as text, columns joined by `|`, for assertions that name rows.
fn rows(conn: &Connection, sql: &str) -> Vec<String> {
    let mut stmt = conn.prepare(sql).unwrap_or_else(|e| panic!("{e}\n{sql}"));
    let width = stmt.column_count();
    let mut out = Vec::new();
    let mut query = stmt.query([]).unwrap();
    while let Some(row) = query.next().unwrap() {
        let cells: Vec<String> = (0..width)
            .map(|i| match row.get_ref(i).unwrap() {
                rusqlite::types::ValueRef::Null => "NULL".to_string(),
                rusqlite::types::ValueRef::Integer(n) => n.to_string(),
                rusqlite::types::ValueRef::Real(x) => x.to_string(),
                rusqlite::types::ValueRef::Text(t) => String::from_utf8_lossy(t).into_owned(),
                rusqlite::types::ValueRef::Blob(b) => exograph::util::hex_encode(b),
            })
            .collect();
        out.push(cells.join("|"));
    }
    out
}

/// The drift of every anchor in the vault: note, line, repository, path, fragment,
/// state and basis.
fn drift_rows(root: &Root) -> Vec<String> {
    rows(
        &open_index_file(&root.catalog_path()),
        "SELECT n.path, l.repo, l.path, coalesce(l.fragment, '-'), l.drift, l.basis
         FROM link l JOIN note n ON n.id = l.note_id ORDER BY n.path, l.line, l.ord",
    )
}

// ---------------------------------------------------------------------------
// Fixture: three repositories and a vault
// ---------------------------------------------------------------------------

const CORE: &str = "example.test/acme/pricing-core";
const PAYMENTS: &str = "example.test/acme/payments";
const WEB: &str = "example.test/acme/web";

/// Small enough that the fixture's rate table is over it.
const MAX_TEXT_BYTES: usize = 4096;

const CORE_LIB_V1: &str = r#"//! Prices for the fixture organisation.

/// A client for price lookups.
pub struct PricingClient {
    pub base: u32,
}

impl PricingClient {
    /// The price of one unit, in cents.
    pub fn price(&self) -> u32 {
        round(self.base)
    }
}

fn round(value: u32) -> u32 {
    value / 10 * 10
}
"#;

const CORE_LIB_V2: &str = r#"//! Prices for the fixture organisation.

/// A client for price lookups.
pub struct PricingClient {
    pub base: u32,
}

impl PricingClient {
    /// The price of one unit, in cents.
    pub fn price(&self) -> u32 {
        round(self.base)
    }

    /// The price after a discount in percent.
    pub fn discounted(&self, percent: u32) -> u32 {
        round(self.price() * (100 - percent) / 100)
    }
}

fn round(value: u32) -> u32 {
    (value + 5) / 10 * 10
}
"#;

const PROTO: &str = r#"syntax = "proto3";

package pricing;

service Pricing {
  rpc Quote (QuoteRequest) returns (QuoteReply);
}

message QuoteRequest {
  string sku = 1;
}

message QuoteReply {
  uint32 cents = 1;
}
"#;

const PY_PRICING: &str = r#""""Prices for Python callers."""


class Catalog:
    def __init__(self, base):
        self.base = base

    def quote(self, sku):
        return quote(sku) + self.base


def quote(sku):
    return len(sku) * 10
"#;

const TS_CLIENT: &str = r#"export interface Quote {
  sku: string;
  cents: number;
}

export function quote(sku: string): Quote {
  return { sku, cents: sku.length * 10 };
}
"#;

const PAYMENTS_MAIN_V1: &str = r#"use pricing_core::PricingClient;

fn total(client: &PricingClient, units: u32) -> u32 {
    client.price() * units
}

fn main() {
    let client = PricingClient { base: 105 };
    println!("{}", total(&client, 3));
}
"#;

const PAYMENTS_MAIN_V2: &str = r#"use pricing_core::PricingClient;

fn total(client: &PricingClient, units: u32) -> u32 {
    client.discounted(10) * units
}

fn main() {
    let client = PricingClient { base: 105 };
    println!("{}", total(&client, 3));
}
"#;

const GO_MAIN: &str = r#"package main

import "fmt"

// Total is the price of a number of units.
func Total(cents int, units int) int {
	return cents * units
}

func main() {
	fmt.Println(Total(100, 3))
}
"#;

const C_HEADER: &str =
    "#ifndef FAST_H\n#define FAST_H\n\nint fast_total(int cents, int units);\n\n#endif\n";

const C_SOURCE: &str = r#"#include "fast.h"

int fast_total(int cents, int units) {
    return cents * units;
}
"#;

const OPENAPI: &str = r#"openapi: 3.0.3
info:
  title: Payments
  version: 0.3.0
paths:
  /v1/payments:
    post:
      operationId: createPayment
      responses:
        "201":
          description: Created
  /v1/payments/{id}:
    get:
      operationId: getPayment
      responses:
        "200":
          description: Found
"#;

const REFUND_RS_V1: &str = r#"//! Refunds for the fixture organisation.

pub struct RefundService {
    pub window_days: u32,
}

impl RefundService {
    /// Issues a refund to the original payment method.
    pub fn issue(&self, cents: u32) -> u32 {
        cents
    }

    /// True while a request is inside the refund window.
    pub fn check_window(&self, age_days: u32) -> bool {
        age_days <= self.window_days
    }
}
"#;

/// `issue` moves down and keeps its bytes; `check_window` changes.
const REFUND_RS_V2: &str = r#"//! Refunds for the fixture organisation.

pub struct RefundService {
    pub window_days: u32,
}

impl RefundService {
    /// The refund window in days.
    pub fn window(&self) -> u32 {
        self.window_days
    }

    /// Issues a refund to the original payment method.
    pub fn issue(&self, cents: u32) -> u32 {
        cents
    }

    /// True while a request is inside the refund window.
    pub fn check_window(&self, age_days: u32) -> bool {
        age_days < self.window()
    }
}
"#;

/// A file of 45 lines, so that the fixture vault's `#L12-L40` has something to name.
fn retry_rs() -> String {
    let mut source = String::from(
        "//! Retries for card declines.\n\npub const MAX_RETRIES: u32 = 3;\n\n\
         pub fn delay_ms(attempt: u32) -> u32 {\n    match attempt {\n",
    );
    for n in 0..36 {
        source.push_str(&format!("        {n} => {},\n", 100 * (n + 1)));
    }
    source.push_str("        _ => 5000,\n    }\n}\n");
    assert_eq!(source.lines().count(), 45);
    source
}

/// An authorship note in the form the history module reads (`refs/notes/ai`): lines of
/// `path` written in an assistant's session, and lines a known person wrote.
fn ai_note(path: &str, session_lines: &str, human_lines: &str) -> String {
    format!(
        r#"{path}
  s_c9883b05a2487d::t_9f8e7d6c5b4a32 {session_lines}
  h_31dce776f88375 {human_lines}
---
{{
  "schema_version": "authorship/3.0.0",
  "base_commit_sha": "0000000000000000000000000000000000000000",
  "prompts": {{}},
  "sessions": {{
    "s_c9883b05a2487d": {{
      "agent_id": {{ "tool": "example-agent", "id": "6ef2299e", "model": "example-model-1" }},
      "human_author": "grace@example.test"
    }}
  }},
  "humans": {{ "h_31dce776f88375": {{ "author": "Grace Fixture <grace@example.test>" }} }}
}}"#
    )
}

const LICENSE_TEXT: &str = "Invented licence text for a fixture. It grants nothing.\n";

const QUOTE_TS_V1: &str = r#"import { quote } from "@acme/pricing-client";

export function showQuote(sku: string): string {
  return `${sku}: ${quote(sku).cents}`;
}

export class QuoteView {
  constructor(private sku: string) {}

  render(): string {
    return showQuote(this.sku);
  }
}
"#;

const QUOTE_TS_V2: &str = r#"import { quote } from "@acme/pricing-client";

// Prices are shown in cents.
export function showQuote(sku: string): string {
  return `${sku}: ${quote(sku).cents} cents`;
}

export class QuoteView {
  constructor(private sku: string) {}

  render(): string {
    return showQuote(this.sku);
  }
}
"#;

const APP_JS_V1: &str = "function main() {\n  return 'web';\n}\n\nmodule.exports = { main };\n";

const APP_JS_V2: &str = r#"const { QuoteView } = require("./quote");

function main() {
  return new QuoteView("sku-1").render();
}

module.exports = { main };
"#;

const REPORT_PY: &str = r#"from acme_pricing import quote


def report(skus):
    return {sku: quote(sku) for sku in skus}
"#;

const CART_TS_V1: &str = r#"import { showQuote } from "./quote";

export function showCart(skus: string[]): string[] {
  return skus.map(showQuote);
}
"#;

const CART_TS_V2: &str = r#"import { showQuote } from "./quote";

export function showCart(skus: string[]): string {
  return skus.map(showQuote).join("\n");
}
"#;

fn package_json(pricing_client: &str) -> String {
    format!(
        "{{\n  \"name\": \"@acme/web\",\n  \"version\": \"1.0.0\",\n  \"dependencies\": {{\n    \"@acme/pricing-client\": \"{pricing_client}\"\n  }}\n}}\n"
    )
}

/// A rate table of about twice [`MAX_TEXT_BYTES`].
fn rates_csv() -> String {
    let mut csv = String::from("sku,cents\n");
    for n in 0..600 {
        csv.push_str(&format!("sku-{n:04},{}\n", 1000 + n));
    }
    assert!(csv.len() > MAX_TEXT_BYTES);
    csv
}

/// The fixture's upstream repositories.
struct Origins {
    core: TestRepo,
    payments: TestRepo,
    web: TestRepo,
    /// The heads after the first push. The vault's anchors pin these commits.
    core_first: Oid,
    payments_first: Oid,
    web_first: Oid,
}

/// The first push: every repository as the first sync sees it.
///
/// `payments` requires the cargo package `pricing-core` provides; `web` requires its npm
/// package and its pypi package. Between them the trees hold Rust, Go, C, Python,
/// TypeScript and JavaScript, a proto file and an OpenAPI description, a binary file, a
/// file that is not UTF-8, a file over `max_text_bytes`, an empty file, an executable
/// file, a symbolic link, one content at two paths, a path with a space in it, and on the
/// branch `odd` a path that is not UTF-8. The histories hold a merge, two authors, an
/// email that `.mailmap` rewrites, attribution trailers, and an authorship note under
/// `refs/notes/ai`. `payments` also holds the files the anchors of `fixtures/vault`
/// name.
fn first_push(dir: &Path) -> Origins {
    let mut core = TestRepo::init(dir.join("pricing-core"));
    core.write(
        "Cargo.toml",
        "[package]\nname = \"pricing-core\"\nversion = \"0.1.0\"\nedition = \"2021\"\n",
    );
    core.write("src/lib.rs", CORE_LIB_V1);
    core.write(
        "README.md",
        "# pricing-core\n\nPrices for the fixture organisation.\n",
    );
    core.commit("Add the pricing client");
    core.write("proto/pricing.proto", PROTO);
    core.write(
        "py/pyproject.toml",
        "[project]\nname = \"acme-pricing\"\nversion = \"0.1.0\"\n",
    );
    core.write("py/acme_pricing/__init__.py", PY_PRICING);
    core.write(
        "clients/ts/package.json",
        "{\n  \"name\": \"@acme/pricing-client\",\n  \"version\": \"0.1.0\"\n}\n",
    );
    core.write("clients/ts/index.ts", TS_CLIENT);
    core.write(
        ".mailmap",
        "Grace Fixture <grace@example.test> <grace.old@example.test>\n",
    );
    core.write(
        ".github/CODEOWNERS",
        "*       @acme/pricing\n/proto/ @acme/platform grace@example.test\n",
    );
    let core_first = core.commit_as(
        "Publish the schema and the clients\n\nCo-Authored-By: Example Bot <bot@example.test>",
        "Grace Fixture",
        "grace.old@example.test",
    );
    core.add_note(
        history::AI_NOTES_REF,
        &core_first,
        &ai_note("py/acme_pricing/__init__.py", "1-9", "12-13"),
    );
    // A second branch whose tree holds a path that is not UTF-8. Not every file system
    // can hold such a name, so the tree is written without a working directory.
    let blob = core.git_stdin(&["hash-object", "-w", "--stdin"], b"odd\n");
    let blob = blob.trim();
    let mut entries = format!("100644 blob {blob}\tplain.txt\0").into_bytes();
    entries.extend_from_slice(format!("100644 blob {blob}\tcaf").as_bytes());
    entries.extend_from_slice(b"\xe9.txt\0");
    let tree = core.git_stdin(&["mktree", "-z"], &entries);
    let odd = core.git(&[
        "commit-tree",
        tree.trim(),
        "-p",
        &core_first.to_hex(),
        "-m",
        "Add a file whose name is not UTF-8",
    ]);
    core.git(&["update-ref", "refs/heads/odd", odd.trim()]);

    let mut payments = TestRepo::init(dir.join("payments"));
    payments.write(
        "Cargo.toml",
        "[package]\nname = \"payments\"\nversion = \"0.3.0\"\nedition = \"2021\"\n\n[dependencies]\npricing-core = \"0.1\"\n",
    );
    payments.write("src/main.rs", PAYMENTS_MAIN_V1);
    payments.write("LICENSE", LICENSE_TEXT);
    payments.write("docs/COPYING", LICENSE_TEXT);
    payments.write("data/rates.csv", rates_csv());
    payments.write(
        "assets/logo.png",
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR fixture",
    );
    payments.write("docs/legacy.txt", b"caf\xe9 au lait\n");
    payments.write("README.md", "# payments\n\nCharges, refunds and settles.\n");
    payments.write("src/refund.rs", REFUND_RS_V1);
    payments.write("src/retry.rs", retry_rs());
    payments.write(
        "config/settlement jobs.toml",
        "[job]\nname = \"settle\"\nevery = \"1h\"\n",
    );
    payments.commit("Start the payments service");
    payments.branch("release");
    payments.branch("feature").checkout("feature");
    payments.write(
        "svc/go.mod",
        "module example.test/acme/payments/svc\n\ngo 1.22\n",
    );
    payments.write("svc/main.go", GO_MAIN);
    payments.commit_as("Add the Go service", "Grace Fixture", "grace@example.test");
    payments.checkout("main");
    payments.write("ext/fast.h", C_HEADER);
    payments.write("ext/fast.c", C_SOURCE);
    payments.write("openapi.yaml", OPENAPI);
    payments.commit("Add the C extension and the HTTP description");
    let payments_first = payments.merge("feature", "Merge the Go service");

    let mut web = TestRepo::init(dir.join("web"));
    web.write("package.json", package_json("^0.1.0"));
    web.write("src/quote.ts", QUOTE_TS_V1);
    web.write("src/app.js", APP_JS_V1);
    web.write(
        "tools/pyproject.toml",
        "[project]\nname = \"acme-tools\"\nversion = \"0.1.0\"\ndependencies = [\"acme-pricing>=0.1\"]\n",
    );
    web.write("tools/report.py", REPORT_PY);
    web.write("tools/__init__.py", "");
    web.write("bin/dev.sh", "#!/bin/sh\nexec node src/app.js\n");
    web.set_executable("bin/dev.sh");
    web.symlink("docs/quote.ts", "../src/quote.ts");
    web.commit("Start the web front end");
    web.write("src/app.js", APP_JS_V2);
    let web_first = web.commit("Show the quote on load\n\nAssisted-by: Example Bot");

    Origins {
        core,
        payments,
        web,
        core_first,
        payments_first,
        web_first,
    }
}

/// The second push: ordinary work on every repository.
///
/// Contents change, appear and disappear; a file moves (a delete and an add of the same
/// content); the oversize file leaves `main` and then, as `release` catches up, the
/// repository; a manifest requires a new version; symbols and files the vault anchors are
/// edited, moved and removed; a second authorship note arrives.
fn second_push(o: &mut Origins) {
    o.core.write("src/lib.rs", CORE_LIB_V2);
    o.core.write(
        "Cargo.toml",
        "[package]\nname = \"pricing-core\"\nversion = \"0.2.0\"\nedition = \"2021\"\n",
    );
    o.core.remove("clients/ts/index.ts");
    o.core.write("clients/ts/src/index.ts", TS_CLIENT);
    let rounded = o.core.commit("Round to the nearest ten and add a discount");
    o.core.add_note(
        history::AI_NOTES_REF,
        &rounded,
        &ai_note("src/lib.rs", "15-18", "22-24"),
    );

    o.payments.remove("data/rates.csv");
    o.payments.remove("config/settlement jobs.toml");
    o.payments.write("src/refund.rs", REFUND_RS_V2);
    o.payments.write(
        "README.md",
        "# payments\n\nCharges, refunds and settles, with a discount.\n",
    );
    o.payments.write("src/main.rs", PAYMENTS_MAIN_V2);
    o.payments.write(
        "assets/icon.png",
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR icon",
    );
    o.payments.commit("Charge the discounted price");
    o.payments.git(&["branch", "--force", "release", "main"]);

    o.web.write("package.json", package_json("^0.2.0"));
    o.web.remove("tools");
    o.web.write("src/quote.ts", QUOTE_TS_V2);
    o.web.commit("Say that prices are in cents");
    o.web.write("src/cart.ts", CART_TS_V1);
    o.web
        .commit_as("Add the cart", "Grace Fixture", "grace@example.test");
}

/// The third push: history is rewritten and a tracked branch disappears.
///
/// `web` loses its last commit and gets another in its place, which is what a forced
/// push looks like from a mirror. `payments` deletes `release`, which the config still
/// tracks. `pricing-core` does not move.
fn third_push(o: &mut Origins) {
    o.web.git(&["checkout", "--quiet", "-B", "main", "HEAD~1"]);
    o.web.write("src/cart.ts", CART_TS_V2);
    o.web.commit("Add the cart as one string");
    o.payments.git(&["branch", "-D", "release"]);
}

/// The fixture's `exograph.toml`.
///
/// `edited` is the config after the owner changed what is tracked: `pricing-core` lists
/// its two branches the other way round, so its default ref changes without any head
/// moving; `payments` tracks only `release`; and `web` is gone.
fn config(o: &Origins, edited: bool) -> String {
    let (core_refs, payments_refs) = if edited {
        (r#"["odd", "HEAD"]"#, r#"["release"]"#)
    } else {
        (r#"["HEAD", "odd"]"#, r#"["HEAD", "release"]"#)
    };
    let web = if edited {
        String::new()
    } else {
        format!("[[repo]]\nurl  = {:?}\nid   = \"{WEB}\"\n", o.web.url())
    };
    format!(
        r#"schema       = 2
organisation = "alex"

[index]
max_text_bytes = {MAX_TEXT_BYTES}

[[repo]]
url  = {core:?}
id   = "{CORE}"
refs = {core_refs}

[[repo]]
url  = {payments:?}
id   = "{PAYMENTS}"
refs = {payments_refs}

{web}
[people.alex]

[agents.claude-code]
kind  = "ai"
owner = "person:alex"

[legacy]
claude = "ai"
alex   = "human"
"#,
        core = o.core.url(),
        payments = o.payments.url(),
    )
}

/// The commit the anchors of `fixtures/vault` pin, in full and as that fixture
/// abbreviates it. It exists nowhere; the copy made here pins a real one instead.
const FIXTURE_COMMIT: &str = "3c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3f4a5b6c7d";
const FIXTURE_COMMIT_SHORT: &str = "3c9d0e1";

/// Every file under `dir` as text, by its path relative to `dir`.
fn text_files_under(dir: &Path) -> BTreeMap<String, String> {
    files_under(dir)
        .into_iter()
        .map(|(path, bytes)| {
            let rel = path
                .strip_prefix(dir)
                .unwrap()
                .to_string_lossy()
                .into_owned();
            (rel.replace('\\', "/"), String::from_utf8(bytes).unwrap())
        })
        .collect()
}

/// The committed fixture vault (`fixtures/vault`, invented content) with its anchors
/// rewritten to pin `commit`, a real commit of the fixture repository `payments`.
///
/// An anchor is part of its line, so rewriting it changes the line's id (contract 4.4),
/// and a `[[Title#^line-id]]` pointer at that line has to follow, which in turn changes
/// the id of the pointing line. The pointers are therefore rewritten until nothing
/// changes any more. The same replacements are made in the write log, whose `lines`
/// must stay the lines of the notes for a write to count. Checksums in the log are left
/// as they are: they describe the files as they were, and the index does not compare
/// them.
fn rewritten_fixture_vault(commit: &Oid) -> BTreeMap<String, String> {
    let dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("fixtures/vault");
    let original = text_files_under(&dir);
    assert!(
        original.len() > 10,
        "fixtures/vault is part of the repository"
    );
    let full = commit.to_hex();
    let pin = |text: &str| {
        text.replace(FIXTURE_COMMIT, &full)
            .replace(FIXTURE_COMMIT_SHORT, &full[..FIXTURE_COMMIT_SHORT.len()])
    };
    let mut current: BTreeMap<String, String> =
        original.iter().map(|(p, t)| (p.clone(), pin(t))).collect();
    for _ in 0..16 {
        // Line ids that changed, old to new. No replacement adds or removes a line.
        let mut renamed: BTreeMap<String, String> = BTreeMap::new();
        for (path, before) in original.iter().filter(|(p, _)| p.ends_with(".md")) {
            for (old, new) in before.lines().zip(current[path].lines()) {
                if old != new {
                    renamed.insert(line_id(old), line_id(new));
                }
            }
        }
        let next: BTreeMap<String, String> = original
            .iter()
            .map(|(path, text)| {
                let mut text = pin(text);
                for (old, new) in &renamed {
                    text = text.replace(&format!("#^{old}]]"), &format!("#^{new}]]"));
                }
                (path.clone(), text)
            })
            .collect();
        if next == current {
            assert!(!renamed.is_empty(), "the fixture pins {FIXTURE_COMMIT}");
            return current;
        }
        current = next;
    }
    panic!("the pointers of fixtures/vault do not settle");
}

/// Writes the fixture vault into `<root>/vaults/person/alex` ([`VAULT`]), as a plain
/// directory and not a git working tree: invented content in the format of
/// contract sections 4 and 5, with `code://` anchors that pin the first push. The copy
/// of `fixtures/vault` goes in first ([`rewritten_fixture_vault`]), and the notes
/// written here are added to it.
///
/// It holds a source note; a derived note with lines written through `note_append` (an
/// author record and a write-log entry say so) and lines written by hand, among them a
/// line with no provenance tag, an endorsement that points at another line, a line
/// span, a whole file, a whole commit and a repository that is not mirrored; and a
/// second derived note with a checkbox and a fenced block that must not be parsed.
/// `later` adds what was written between the first push and the second.
fn write_vault(root_dir: &Path, o: &Origins, later: bool) {
    let vault = root_dir.join("vaults").join(VAULT);
    let write = |rel: &str, content: &str| {
        let path = vault.join(rel);
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        std::fs::write(path, content).unwrap();
    };
    for (rel, content) in rewritten_fixture_vault(&o.payments_first) {
        write(&rel, &content);
    }

    let source_path = "sources/reviews/pricing-review-2026-11-28.md";
    let source = "---\ntitle: Pricing review 2026-11-28\ntype: meeting\n---\n# Pricing review 2026-11-28\n\n\
        m4 Alex: every price lookup goes through the pricing client.\n\
        m9 Alex: until late July quotes came from the legacy cache.\n";
    write(source_path, source);

    // The author of contract 5.1's example, whose id the contract states.
    let author = author_id(&AuthorFields {
        kind: "ai",
        principal: "alex",
        agent: "claude-code",
        model: Some("anthropic/claude-fable-5-2"),
        model_trust: Some("client-reported"),
        harness: Some("claude-code 2.1.332"),
        harness_trust: Some("client-reported"),
    });
    assert_eq!(author, "015ee0e9");
    write(
        &format!(".exograph/authors/{author}.md"),
        &format!(
            "---\ntype: author\nid: {author}\nkind: ai\nprincipal: alex\nagent: claude-code\n\
             model: anthropic/claude-fable-5-2\nmodel_trust: client-reported\n\
             harness: claude-code 2.1.332\nharness_trust: client-reported\ncreated: 2026-11-30\n---\n"
        ),
    );

    let symbol_anchor = format!(
        "code://{CORE}/src/lib.rs#PricingClient.price@{}",
        o.core_first
    );
    let decision = format!(
        "- [decision] Price lookups go through {symbol_anchor} #inferred (by:claude-code@{author} 2026-11-30) src:[[Pricing review 2026-11-28]] @m4 (2026-11-28)"
    );
    let status = format!(
        "- [status] @effective[2026-06-10,2026-07-27) Quotes were served from the legacy cache #stated (by:claude-code@{author} 2026-11-30) src:[[Pricing review 2026-11-28]] @m9 (2026-07-27)"
    );
    let relation = "- depends_on [[Claims Intake]]";
    let head = "---\ntitle: Pricing\ntype: project\nderived: true\nauthor: claude-code\ncreated: 2026-11-30\n---\n# Pricing\n";
    // The note as the one `note_append` call left it, which is what the log records.
    let as_written =
        format!("{head}\n## Observations\n\n{decision}\n{status}\n\n## Relations\n\n{relation}\n");
    let by_hand = [
        format!(
            "- [fact] The quote view prints cents code://{WEB}/src/quote.ts#L3-L5@{} #stated (by:alex 2026-12-01) (unsourced - owner fiat, review 2026-12-01) (2026-12-01)",
            o.web_first
        ),
        format!(
            "- [fact] The manifest names the pricing crate code://{PAYMENTS}/Cargo.toml@{} #inferred (by:alex 2026-12-01) (unsourced - owner fiat, review 2026-12-01) (2026-12-01)",
            o.payments_first
        ),
        format!(
            "- [note] The payments service was read as a whole at code://{PAYMENTS}@{} (by:claude 2026-10-01)",
            o.payments_first
        ),
        "- [idea] The claims service may call the same client code://example.test/acme/claims/src/intake.rs@0123456789abcdef0123456789abcdef01234567 #hunch (by:claude 2026-10-02) (2026-10-02)".to_string(),
        format!(
            "- [endorsed] Checked against the client [[Pricing#^{}]] #stated (by:alex 2026-12-02) (unsourced - owner fiat, review 2026-12-02) (2026-12-02)",
            line_id(&decision)
        ),
    ];
    let pricing = format!(
        "{head}\n## Observations\n\n{decision}\n{status}\n{}\n\n## Relations\n\n{relation}\n",
        by_hand.join("\n")
    );
    write("projects/pricing.md", &pricing);

    let log = json!({
        "v": 1,
        "id": "8c41d2e09a7b.1",
        "time": "2026-11-30T22:14:05Z",
        "session": "8c41d2e09a7b",
        "author": author,
        "note": "projects/pricing.md",
        "before": null,
        "after": note_checksum(as_written.as_bytes()),
        "lines": [decision, status, relation],
        "served": {
            "code": [symbol_anchor],
            "commits": [format!("code://{CORE}@{}", o.core_first)],
            "notes": [{ "path": source_path, "checksum": note_checksum(source.as_bytes()) }],
            "tools": { "read": 2, "search": 3 }
        }
    });
    write(
        ".exograph/writes/2026-11/8c41d2e09a7b.jsonl",
        &format!("{log}\n"),
    );

    let mut claims = String::from(
        "# Claims Intake\n\nNotes on the intake service.\n\n- [ ] ask who owns the intake queue\n\n\
         ```\n- [fact] A line inside a fenced block is not an observation #stated\n```\n\n\
         ## Observations\n\n\
         - [fact] Intake prices claims with the pricing client [[Pricing]] #stated (by:alex 2026-11-29) (unsourced - owner fiat, planning 2026-11-29) (2026-11-29)\n",
    );
    if later {
        claims.push_str(&format!(
            "- [fact] The client now rounds to the nearest ten code://{CORE}/src/lib.rs#round@{} #inferred (by:alex 2026-12-03) (unsourced - owner fiat, review 2026-12-03) (2026-12-03)\n",
            o.core.head()
        ));
        write(
            "sources/reviews/rounding-2026-12-03.md",
            "---\ntitle: Rounding 2026-12-03\ntype: meeting\n---\n# Rounding 2026-12-03\n\nm1 Alex: round to the nearest ten.\n",
        );
    }
    write("projects/claims-intake.md", &claims);
}

/// Creates a root in `dir` with the fixture's config and vault.
fn make_root(dir: &Path, o: &Origins, at: At) -> Root {
    std::fs::create_dir_all(dir).unwrap();
    std::fs::write(dir.join("exograph.toml"), config(o, at == At::EditedConfig)).unwrap();
    write_vault(dir, o, at != At::FirstPush);
    Root::open(dir).unwrap()
}

/// The point in the fixture's story at which a root is created.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum At {
    /// The vault and the config as they were when the first push was synced.
    FirstPush,
    /// The vault as it was from the second push on, the config unchanged.
    LaterPush,
    /// The same vault, and the config after the owner edited it ([`config`]).
    EditedConfig,
}

fn sync(root: &Root, fetch: bool) -> SyncReport {
    let lease = wait_for_lease(root);
    let report = sync_all(root, &lease, &SyncOptions { fetch, repo: None }).unwrap();
    assert!(report.ok(), "{report:#?}");
    report
}

/// Every file under `dir`, with its bytes.
fn files_under(dir: &Path) -> BTreeMap<PathBuf, Vec<u8>> {
    fn walk(dir: &Path, out: &mut BTreeMap<PathBuf, Vec<u8>>) {
        for entry in std::fs::read_dir(dir).unwrap() {
            let path = entry.unwrap().path();
            if path.is_dir() {
                walk(&path, out);
            } else {
                let bytes = std::fs::read(&path).unwrap();
                out.insert(path, bytes);
            }
        }
    }
    let mut out = BTreeMap::new();
    walk(dir, &mut out);
    out
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

/// The dump is only worth something if it reads everything. The lists must name every
/// table and column of the contract DDL, and the dump of a full-text table must show
/// what was indexed and stop showing what was deleted.
#[test]
fn the_dump_covers_the_contract_schema() {
    let shard_tables = parse_tables(SHARD_TABLES);
    let catalog_tables = parse_tables(CATALOG_TABLES);
    let new_shard = || {
        let conn = Connection::open_in_memory().unwrap();
        conn.execute_batch(SHARD_SQL).unwrap();
        conn
    };
    let shard = new_shard();
    assert_list_covers(&shard, &shard_tables);
    let catalog = Connection::open_in_memory().unwrap();
    catalog.execute_batch(CATALOG_SQL).unwrap();
    assert_list_covers(&catalog, &catalog_tables);
    assert!(dump_conn(&shard, &shard_tables).is_empty());
    assert!(dump_conn(&catalog, &catalog_tables).is_empty());

    // Integer ids are replaced by natural keys, and `state` is left out: two shards
    // with the same rows under other ids and another clock dump the same.
    let fill = |conn: &Connection, id: i64, clock: i64| {
        conn.execute_batch(&format!(
            "INSERT INTO head VALUES ({id}, 'refs/heads/main', x'aa', {clock});
             INSERT INTO blob VALUES ({id}, x'01', NULL, 4, 1, 1, 'none');
             INSERT INTO blob VALUES ({id} + 1, x'02', NULL, 5, 1, 1, 'none');
             INSERT INTO blob_text (rowid, body) VALUES ({id}, 'abcd');
             INSERT INTO blob_text (rowid, body) VALUES ({id} + 1, 'wxyz');
             INSERT INTO tree VALUES ({id} + 7, {id}, 'a.txt', {id}, 33188);
             INSERT INTO tree VALUES ({id} + 8, {id}, 'b.txt', {id} + 1, 33188);
             INSERT INTO commits VALUES ({id} + 3, x'aa', x'', 'A', 'a@x', 1, 'A', 'a@x', 1, 'one two');
             INSERT INTO commit_text (rowid, subject, body) VALUES ({id} + 3, 'one two', 'three');
             INSERT INTO chain VALUES ({id}, 0, {id} + 3);"
        ))
        .unwrap();
    };
    let other = new_shard();
    fill(&shard, 1, 100);
    fill(&other, 40, 900);
    let dump = dump_conn(&shard, &shard_tables);
    assert_eq!(dump, dump_conn(&other, &shard_tables));
    for row in [
        "head|'refs/heads/main'|X'AA'",
        "blob|X'02'|NULL|5|1|1|'none'",
        "tree|'refs/heads/main'|'b.txt'|X'02'|33188",
        "chain|'refs/heads/main'|0|X'AA'",
        // A trigram table keeps no positions; a word table does.
        "blob_text|X'01'|'abc'|NULL|NULL",
        "blob_text|X'01'|'bcd'|NULL|NULL",
        "blob_text|X'02'|'xyz'|NULL|NULL",
        "commit_text|X'AA'|'two'|'subject'|1",
        "commit_text|X'AA'|'three'|'body'|0",
    ] {
        assert!(dump.contains(&row.to_string()), "no row {row} in {dump:#?}");
    }
    let documents = |dump: &[String]| {
        dump.iter()
            .filter(|r| r.starts_with("blob_text#doc|"))
            .count()
    };
    assert_eq!(documents(&dump), 2);

    // A document that was deleted, as the indexer's sweep deletes one, leaves the dump.
    shard
        .execute_batch(
            "DELETE FROM tree WHERE path = 'b.txt';
             DELETE FROM blob_text WHERE rowid = 2;
             DELETE FROM blob WHERE id = 2;",
        )
        .unwrap();
    let dump = dump_conn(&shard, &shard_tables);
    let text_rows: Vec<&String> = dump.iter().filter(|r| r.starts_with("blob_text")).collect();
    assert!(
        text_rows.iter().all(|r| r.contains("|X'01'|")),
        "{text_rows:#?}"
    );
    assert_eq!(text_rows.len(), 3, "two terms and one document");
    assert_eq!(documents(&dump), 1);
    assert_eq!(count_rows(&shard, &shard_tables)["blob_text"], 1);

    // And it is then the dump of a shard that never held the document.
    let never = new_shard();
    never
        .execute_batch(
            "INSERT INTO head VALUES (1, 'refs/heads/main', x'aa', 5);
             INSERT INTO blob VALUES (1, x'01', NULL, 4, 1, 1, 'none');
             INSERT INTO blob_text (rowid, body) VALUES (1, 'abcd');
             INSERT INTO tree VALUES (1, 1, 'a.txt', 1, 33188);
             INSERT INTO commits VALUES (1, x'aa', x'', 'A', 'a@x', 1, 'A', 'a@x', 1, 'one two');
             INSERT INTO commit_text (rowid, subject, body) VALUES (1, 'one two', 'three');
             INSERT INTO chain VALUES (1, 0, 1);",
        )
        .unwrap();
    assert_eq!(dump, dump_conn(&never, &shard_tables));
}

/// One full sync of the fixture: every table that is not reserved has rows, the rows a
/// reader of the fixture expects are there, the trees match what git lists, and the
/// vault is left alone.
#[test]
fn a_full_sync_fills_every_table() {
    let tmp = tempfile::tempdir().unwrap();
    let o = first_push(&tmp.path().join("upstream"));
    let root = make_root(&tmp.path().join("root"), &o, At::FirstPush);
    let vault_before = files_under(&root.vaults_dir());
    let report = sync(&root, true);

    assert_eq!(report.repos.len(), 3);
    assert!(report.vault.notes > 12, "{:?}", report.vault);
    assert_eq!(
        files_under(&root.vaults_dir()),
        vault_before,
        "indexing must not write to the vault"
    );

    let counts = count_index(&root);
    let mut checked = 0;
    for (file, tables) in [("shard", SHARD_TABLES), ("catalog", CATALOG_TABLES)] {
        for table in parse_tables(tables) {
            let name = format!("{file}.{}", table.name);
            let n = counts[&name];
            match table.fill {
                Fill::By(module) => assert!(n > 0, "{name} is empty; {module} fills it"),
                Fill::Reserved => assert_eq!(n, 0, "{name} is reserved"),
            }
            checked += 1;
        }
    }
    assert_eq!(checked, 20 + 15, "every table of contract 2.1 and 2.2");

    // Every repository on its own has what its content calls for.
    for id in [CORE, PAYMENTS, WEB] {
        let shard = count_rows(
            &open_index_file(&root.shard_path(id)),
            &parse_tables(SHARD_TABLES),
        );
        for table in [
            "head",
            "blob",
            "blob_text",
            "sym",
            "ref",
            "dep",
            "tree",
            "edge",
            "commits",
            "commit_text",
            "chain",
            "change",
            "symkey",
            "sym_touch",
        ] {
            assert!(shard[table] > 0, "{id}: {table} is empty");
        }
    }
    let core = open_index_file(&root.shard_path(CORE));
    let payments = open_index_file(&root.shard_path(PAYMENTS));
    let web = open_index_file(&root.shard_path(WEB));
    let catalog = open_index_file(&root.catalog_path());

    // syntax: languages, symbols with qualified names, manifests, interfaces, edges.
    assert_eq!(
        rows(
            &payments,
            "SELECT DISTINCT lang FROM blob WHERE lang IS NOT NULL ORDER BY lang"
        ),
        ["c", "go", "rust"]
    );
    assert_eq!(
        rows(
            &web,
            "SELECT DISTINCT lang FROM blob WHERE lang IS NOT NULL ORDER BY lang"
        ),
        ["javascript", "python", "typescript"]
    );
    assert_eq!(
        rows(
            &core,
            "SELECT s.kind, s.qname FROM sym s JOIN tree t ON t.blob_id = s.blob_id
             WHERE t.path = 'src/lib.rs' AND t.ref_id = (SELECT min(ref_id) FROM head)
             ORDER BY s.local_id"
        ),
        [
            "struct|PricingClient",
            "field|PricingClient.base",
            "method|PricingClient.price",
            "function|round"
        ]
    );
    assert_eq!(
        rows(
            &core,
            "SELECT ecosystem, role, package FROM dep ORDER BY ecosystem, role, package"
        ),
        [
            "cargo|provides|pricing-core",
            "npm|provides|@acme/pricing-client",
            "pypi|provides|acme-pricing"
        ]
    );
    assert_eq!(
        rows(
            &core,
            "SELECT kind, role, name, source FROM api ORDER BY name"
        ),
        ["rpc|provides|pricing.Pricing/Quote|proto"]
    );
    assert_eq!(
        rows(
            &payments,
            "SELECT kind, role, name, method, source FROM api ORDER BY name, method"
        ),
        [
            "route|provides|/v1/payments|POST|openapi",
            "route|provides|/v1/payments/{}|GET|openapi"
        ]
    );
    // The `impl` block names its type, and `price` calls `round` in the same file.
    assert_eq!(
        rows(
            &core,
            "SELECT s.path, d.path, y.qname, e.kind, e.resolver, e.tier
             FROM edge e JOIN tree s ON s.id = e.src_tree JOIN tree d ON d.id = e.dst_tree
             JOIN sym y ON y.blob_id = d.blob_id AND y.local_id = e.dst_sym
             WHERE e.ref_id = (SELECT min(ref_id) FROM head) AND s.path = 'src/lib.rs'
             ORDER BY e.src_ref"
        ),
        [
            "src/lib.rs|src/lib.rs|PricingClient|type|unique-name|3",
            "src/lib.rs|src/lib.rs|round|call|unique-name|3"
        ]
    );
    assert!(
        !rows(
            &web,
            "SELECT 1 FROM edge WHERE resolver = 'import' AND tier = 2"
        )
        .is_empty(),
        "web follows its relative imports"
    );

    // syntax, across repositories: each manifest that requires a package another
    // fixture repository provides.
    assert_eq!(
        rows(
            &catalog,
            "SELECT s.name, d.name, x.kind, x.name, x.src_path, x.dst_path, x.resolver, x.tier
             FROM xedge x JOIN repo s ON s.id = x.src_repo JOIN repo d ON d.id = x.dst_repo
             WHERE x.kind = 'package' ORDER BY s.name, x.name"
        ),
        [
            format!("{PAYMENTS}|{CORE}|package|pricing-core|Cargo.toml|Cargo.toml|manifest|1"),
            format!(
                "{WEB}|{CORE}|package|@acme/pricing-client|package.json|clients/ts/package.json|manifest|1"
            ),
            format!(
                "{WEB}|{CORE}|package|acme-pricing|tools/pyproject.toml|py/pyproject.toml|manifest|1"
            ),
        ]
    );

    // history: every commit of every tracked ref, trailers, the note, symbols touched.
    assert_eq!(
        rows(&payments, "SELECT count(*) FROM commits"),
        ["4"],
        "three commits and the merge"
    );
    assert_eq!(
        rows(
            &core,
            "SELECT c.subject, k.kind, coalesce(k.name, '-'), coalesce(k.tool, '-'), k.signal, k.tier
             FROM contrib k JOIN commits c ON c.id = k.commit_id ORDER BY c.id, k.ord"
        ),
        [
            // A co-author the classifier does not know as a tool: unknown, never human.
            "Publish the schema and the clients|unknown|Example Bot|-|co-authored-by|3",
            "Publish the schema and the clients|human|Grace Fixture|-|git-ai-note|2",
            "Publish the schema and the clients|ai|-|example-agent|git-ai-note|2",
        ]
    );
    assert_eq!(
        rows(
            &core,
            "SELECT path, start_line, end_line, contrib_ord FROM attr ORDER BY start_line"
        ),
        [
            "py/acme_pricing/__init__.py|1|9|2",
            "py/acme_pricing/__init__.py|12|13|1"
        ]
    );
    assert_eq!(
        rows(&web, "SELECT kind, signal FROM contrib"),
        ["ai|assisted-by"]
    );
    assert_eq!(
        rows(
            &core,
            "SELECT k.qname, t.touch FROM sym_touch t JOIN symkey k ON k.id = t.key_id
             JOIN commits c ON c.id = t.commit_id
             WHERE k.path = 'src/lib.rs' AND c.subject = 'Add the pricing client'
             ORDER BY k.qname"
        ),
        [
            "PricingClient|A",
            "PricingClient.base|A",
            "PricingClient.price|A",
            "round|A"
        ]
    );
    assert_eq!(
        rows(
            &catalog,
            "SELECT email, canonical_name, canonical_email FROM identity"
        ),
        ["grace.old@example.test|Grace Fixture|grace@example.test"]
    );
    assert_eq!(
        rows(
            &catalog,
            "SELECT ord, pattern, owner FROM owner ORDER BY ord, owner"
        ),
        [
            "1|*|@acme/pricing",
            "2|/proto/|@acme/platform",
            "2|/proto/|grace@example.test"
        ]
    );

    // vault: the copy of fixtures/vault kept its one rejected author record and its one
    // abandoned write, so the rewriting of its anchors left the write log in step with
    // the notes; and every pointer at a rewritten line still finds it.
    let report = vault::index_report(&catalog).unwrap();
    assert_eq!(
        (report.rejected_authors, report.ignored_writes),
        (1, 1),
        "{report:?}"
    );
    assert_eq!(
        rows(
            &catalog,
            "SELECT n.path, r.type FROM rel r JOIN note n ON n.id = r.note_id
             WHERE r.to_line_id IS NOT NULL AND NOT EXISTS
                   (SELECT 1 FROM obs o WHERE o.note_id = r.to_note AND o.line_id = r.to_line_id)
             ORDER BY 1, 2"
        ),
        [] as [&str; 0],
        "pointers that resolve to no line"
    );
    // Drift, with the real parser, at the commit the anchors pin: nothing has moved.
    let none = |note: &str, repo: &str, path: &str, fragment: &str, basis: &str| {
        format!("{note}|{repo}|{path}|{fragment}|none|{basis}")
    };
    let platform = "projects/payments-platform.md";
    let pricing = "projects/pricing.md";
    assert_eq!(
        drift_rows(&root),
        [
            none(
                "decisions/refund-window.md",
                PAYMENTS,
                "src/refund.rs",
                "RefundService.check_window",
                "symbol"
            ),
            none(
                platform,
                PAYMENTS,
                "src/refund.rs",
                "RefundService.issue",
                "symbol"
            ),
            none(platform, PAYMENTS, "src/retry.rs", "L12-L40", "lines"),
            none(
                platform,
                PAYMENTS,
                "config/settlement jobs.toml",
                "-",
                "blob"
            ),
            none(platform, PAYMENTS, "", "-", "blob"),
            format!("{platform}|example.test/acme/fraud|src/retry.rs|-|unresolved|blob"),
            none(platform, PAYMENTS, "README.md", "-", "blob"),
            none(pricing, CORE, "src/lib.rs", "PricingClient.price", "symbol"),
            none(pricing, WEB, "src/quote.ts", "L3-L5", "lines"),
            none(pricing, PAYMENTS, "Cargo.toml", "-", "blob"),
            none(pricing, PAYMENTS, "", "-", "blob"),
            format!("{pricing}|example.test/acme/claims|src/intake.rs|-|unresolved|blob"),
        ]
    );

    // text with syntax: a hit names its enclosing symbol and how often it is referenced.
    let view = RepoView::open(&root, CORE).unwrap();
    let head = view.default_head().clone();
    let hits = text::search(
        &view,
        &head,
        &text::CodeQuery {
            pattern: text::Pattern {
                query: "fn round".into(),
                mode: text::SearchMode::Literal,
                case_sensitive: true,
            },
            limit: 10,
            detailed: true,
            ..Default::default()
        },
    )
    .unwrap();
    assert_eq!(
        serde_json::to_value(&hits).unwrap(),
        json!([{
            "loc": { "repo": CORE, "path": "src/lib.rs", "commit": o.core_first.to_hex(),
                     "lines": [15, 15], "symbol": "round" },
            "scope": "code",
            "score": hits[0].score,
            "refs": 1,
            "tier": 3,
            "text": ["fn round(value: u32) -> u32 {"],
            "signature": "fn round(value: u32) -> u32",
        }])
    );
    drop(view);

    // The trees, against git itself.
    for (id, repo, refs) in [
        (CORE, &o.core, vec!["main"]),
        (PAYMENTS, &o.payments, vec!["main", "release"]),
        (WEB, &o.web, vec!["main"]),
    ] {
        let conn = open_index_file(&root.shard_path(id));
        for name in refs {
            let listed = repo.git(&["ls-tree", "-r", "--name-only", name]);
            let mut expected: Vec<&str> = listed.lines().collect();
            expected.sort_unstable();
            let mut stmt = conn
                .prepare(
                    "SELECT t.path FROM tree t JOIN head h ON h.ref_id = t.ref_id
                     WHERE h.ref_name = ?1 AND h.commit_oid = ?2 ORDER BY t.path",
                )
                .unwrap();
            let indexed: Vec<String> = stmt
                .query_map((format!("refs/heads/{name}"), repo.rev(name)), |r| r.get(0))
                .unwrap()
                .collect::<rusqlite::Result<_>>()
                .unwrap();
            assert!(!expected.is_empty());
            assert_eq!(indexed, expected, "{id} at {name}");
        }
    }

    // What the text stage must skip is counted.
    let payments = open_index_file(&root.shard_path(PAYMENTS));
    let skipped = |key: &str| -> String {
        payments
            .query_row("SELECT value FROM meta WHERE key = ?1", [key], |r| r.get(0))
            .unwrap()
    };
    assert_eq!(skipped("skipped_binary"), "1");
    assert_eq!(skipped("skipped_oversize"), "1");
    assert_eq!(skipped("skipped_not_utf8"), "1");
    // An executable file and a symbolic link keep their git modes.
    let web = open_index_file(&root.shard_path(WEB));
    let modes: Vec<(String, i64)> = web
        .prepare("SELECT path, mode FROM tree WHERE mode <> 33188 ORDER BY path")
        .unwrap()
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))
        .unwrap()
        .collect::<rusqlite::Result<_>>()
        .unwrap();
    assert_eq!(
        modes,
        [
            ("bin/dev.sh".to_string(), 0o100755),
            ("docs/quote.ts".to_string(), 0o120000)
        ]
    );
}

/// KICKOFF rule 8: delete the index, rebuild, and get identical answers. Checked twice:
/// for an index one sync built, and for one that then followed a push.
#[test]
fn delete_and_rebuild_gives_the_same_index() {
    let tmp = tempfile::tempdir().unwrap();
    let mut o = first_push(&tmp.path().join("upstream"));
    let root_dir = tmp.path().join("root");
    let root = make_root(&root_dir, &o, At::FirstPush);

    let rebuild_and_compare = |what: &str, o: &Origins, written: &[Value; 2]| {
        let dump = dump_index(&root);
        let answers = tool_answers(&root, o);
        assert_written_is_served(&root, written);
        let from_modules = module_answers(&root);
        std::fs::remove_dir_all(root.index_dir()).unwrap();
        assert!(index_files(&root).is_empty());
        // The mirrors are truth and are still there: no network is needed.
        let report = sync(&root, false);
        assert!(report.repos.iter().all(|r| !r.fetched));
        assert_same_dump(&dump, &dump_index(&root), what, "rebuilt from the mirrors");
        assert_same_answers(
            &answers,
            &tool_answers(&root, o),
            &format!("tool answers, {what}"),
        );
        assert_written_is_served(&root, written);
        assert_same_answers(&from_modules, &module_answers(&root), what);
        assert!(from_modules.len() > 100, "{}", from_modules.len());
        dump
    };

    sync(&root, true);
    // One session reads and then writes through `note_append`; the vault pass of the
    // next sync indexes what it wrote.
    let written = write_through_the_tool(&root, &o);
    sync(&root, false);
    let first = rebuild_and_compare("built by one sync", &o, &written);

    second_push(&mut o);
    write_vault(&root_dir, &o, true);
    sync(&root, true);
    let second = rebuild_and_compare("that followed a push", &o, &written);
    assert_ne!(first, second, "the push changed the index");
}

/// An index that followed the pushes one by one holds the same rows as one built from
/// nothing at the same heads, in a root that never saw the earlier commits. Checked
/// after ordinary pushes, after rewritten history and a deleted branch, and after the
/// config itself was edited.
#[test]
fn an_incremental_index_equals_one_built_from_scratch() {
    let tmp = tempfile::tempdir().unwrap();
    let mut o = first_push(&tmp.path().join("upstream"));
    let root_dir = tmp.path().join("root");
    let root = make_root(&root_dir, &o, At::FirstPush);
    let first = sync(&root, true);
    assert!(first.repos.iter().all(|r| r.cloned));
    // A session writes through `note_append` between the first push and the second.
    // What it left in the vault is truth, and every root built from nothing below is
    // given the same files.
    let written = write_through_the_tool(&root, &o);

    second_push(&mut o);
    write_vault(&root_dir, &o, true);
    let second = sync(&root, true);
    for repo in &second.repos {
        assert!(!repo.cloned, "{repo:?}");
        let default_ref = &repo.refs[0];
        assert!(
            default_ref.moved() && default_ref.old_head.is_some(),
            "{repo:?}"
        );
        assert!(repo.new_blobs > 0 && repo.removed_blobs > 0, "{repo:?}");
    }
    let fresh = make_root(&tmp.path().join("fresh-2"), &o, At::LaterPush);
    copy_tool_writes(&root, &fresh);
    sync(&fresh, true);
    assert_same_dump(
        &dump_index(&root),
        &dump_index(&fresh),
        "that followed the second push",
        "built from scratch",
    );
    assert_same_answers(
        &tool_answers(&root, &o),
        &tool_answers(&fresh, &o),
        "tool answers after the second push",
    );
    assert_written_is_served(&root, &written);
    assert_written_is_served(&fresh, &written);
    assert_same_answers(
        &module_answers(&root),
        &module_answers(&fresh),
        "after the second push",
    );
    // What the push did to the code the vault cites, as the real parser sees it.
    let drift = drift_rows(&root);
    for expected in [
        // `issue` moved down a few lines and kept its bytes; `check_window` changed.
        format!(
            "projects/payments-platform.md|{PAYMENTS}|src/refund.rs|RefundService.issue|none|symbol"
        ),
        format!(
            "decisions/refund-window.md|{PAYMENTS}|src/refund.rs|RefundService.check_window|changed|symbol"
        ),
        format!("projects/payments-platform.md|{PAYMENTS}|src/retry.rs|L12-L40|none|lines"),
        format!("projects/payments-platform.md|{PAYMENTS}|config/settlement jobs.toml|-|gone|blob"),
        format!("projects/payments-platform.md|{PAYMENTS}||-|changed|blob"),
        format!("projects/payments-platform.md|{PAYMENTS}|README.md|-|changed|blob"),
        // `price` is the same; the file around it is not.
        format!("projects/pricing.md|{CORE}|src/lib.rs|PricingClient.price|none|symbol"),
        format!("projects/pricing.md|{WEB}|src/quote.ts|L3-L5|changed|lines"),
        format!("projects/pricing.md|{PAYMENTS}|Cargo.toml|-|none|blob"),
        // Pinned at the pushed head itself.
        format!("projects/claims-intake.md|{CORE}|src/lib.rs|round|none|symbol"),
    ] {
        assert!(drift.contains(&expected), "no row {expected} in {drift:#?}");
    }
    // The symbols the push touched, found by parsing both versions of each file.
    assert_eq!(
        rows(
            &open_index_file(&root.shard_path(CORE)),
            "SELECT k.path, k.qname, t.touch FROM sym_touch t JOIN symkey k ON k.id = t.key_id
             JOIN commits c ON c.id = t.commit_id
             WHERE c.subject = 'Round to the nearest ten and add a discount'
             ORDER BY k.path, k.qname"
        ),
        [
            "clients/ts/index.ts|Quote|D",
            "clients/ts/index.ts|Quote.cents|D",
            "clients/ts/index.ts|Quote.sku|D",
            "clients/ts/index.ts|quote|D",
            "clients/ts/src/index.ts|Quote|A",
            "clients/ts/src/index.ts|Quote.cents|A",
            "clients/ts/src/index.ts|Quote.sku|A",
            "clients/ts/src/index.ts|quote|A",
            "src/lib.rs|PricingClient.discounted|A",
            "src/lib.rs|round|M",
        ]
    );
    // The second authorship note came with the push.
    assert_eq!(
        rows(
            &open_index_file(&root.shard_path(CORE)),
            "SELECT path, start_line, end_line FROM attr ORDER BY path, start_line"
        ),
        [
            "py/acme_pricing/__init__.py|1|9",
            "py/acme_pricing/__init__.py|12|13",
            "src/lib.rs|15|18",
            "src/lib.rs|22|24"
        ]
    );

    third_push(&mut o);
    let third = sync(&root, true);
    let by_id = |id: &str| third.repos.iter().find(|r| r.repo_id == id).unwrap();
    assert!(!by_id(CORE).refs[0].moved(), "pricing-core did not move");
    assert_eq!(by_id(PAYMENTS).missing_refs, ["release"]);
    assert_eq!(by_id(PAYMENTS).refs.len(), 1);
    assert!(by_id(WEB).refs[0].moved());
    let fresh = make_root(&tmp.path().join("fresh-3"), &o, At::LaterPush);
    copy_tool_writes(&root, &fresh);
    let from_scratch = sync(&fresh, true);
    let payments = from_scratch.repos.iter().find(|r| r.repo_id == PAYMENTS);
    assert_eq!(payments.unwrap().missing_refs, ["release"]);
    // The old root's mirror still holds the commit that was rewritten away; the fresh
    // one never had it. The indexes must not show the difference.
    assert_same_dump(
        &dump_index(&root),
        &dump_index(&fresh),
        "that followed rewritten history",
        "built from scratch",
    );
    assert_same_answers(
        &tool_answers(&root, &o),
        &tool_answers(&fresh, &o),
        "tool answers after rewritten history",
    );
    assert_same_answers(
        &module_answers(&root),
        &module_answers(&fresh),
        "after rewritten history",
    );

    // The owner edits the config, and no head moves. The index is a function of the
    // config too: the repository that is no longer listed leaves it, and the one whose
    // default ref changed describes its new default ref.
    std::fs::write(root.config_path(), config(&o, true)).unwrap();
    let root = Root::open(&root_dir).unwrap();
    let fourth = sync(&root, true);
    assert_eq!(fourth.repos.len(), 2);
    assert!(fourth.repos.iter().all(|r| r.new_blobs == 0), "{fourth:#?}");
    let fresh = make_root(&tmp.path().join("fresh-4"), &o, At::EditedConfig);
    copy_tool_writes(&root, &fresh);
    sync(&fresh, true);
    let from_scratch = dump_index(&fresh);
    let core_shard = &from_scratch[&format!("shards/{CORE}-v1.sqlite")];
    assert!(
        core_shard.contains(&"meta|'skipped_paths'|'1'".to_string()),
        "the new default ref of pricing-core holds one path that is not UTF-8"
    );
    assert_same_dump(
        &dump_index(&root),
        &from_scratch,
        "that followed an edited config",
        "built from scratch",
    );
    assert_same_answers(
        &tool_answers(&root, &o),
        &tool_answers(&fresh, &o),
        "tool answers after an edited config",
    );
    assert_written_is_served(&fresh, &written);
    assert_same_answers(
        &module_answers(&root),
        &module_answers(&fresh),
        "after an edited config",
    );
}

/// One call that must succeed.
fn ok(ctx: &mut mcp::Ctx, tool: &str, args: Value) -> Value {
    mcp::call_tool(ctx, tool, &args).unwrap_or_else(|e| panic!("{tool} {args}: {e}"))
}

/// The eight tools describe one root, so what two of them say about the same thing is
/// the same JSON: a symbol, a note line, a commit, what a ref resolved to. A cursor
/// belongs to the call that issued it, whichever tool is asked. And the command line
/// reports a failed call the way the server does, with a non-zero exit status.
#[test]
fn the_tools_agree_with_each_other() {
    let tmp = tempfile::tempdir().unwrap();
    let mut o = first_push(&tmp.path().join("upstream"));
    let root_dir = tmp.path().join("root");
    let root = make_root(&root_dir, &o, At::FirstPush);
    sync(&root, true);
    second_push(&mut o);
    write_vault(&root_dir, &o, true);
    sync(&root, true);
    let mut ctx = session(&root);
    let d = "detailed";

    // ---- one symbol: symbol, read and search ----
    let defined = ok(
        &mut ctx,
        "symbol",
        json!({ "op": "definitions", "name": "PricingClient.price", "repo": [CORE],
                "verbosity": d }),
    );
    let symbol = &defined["symbols"][0];
    let head = o.core.head().to_hex();
    assert_eq!(
        symbol["loc"],
        json!({ "repo": CORE, "path": "src/lib.rs", "commit": head, "lines": [10, 12],
                "symbol": "PricingClient.price" })
    );
    let outline = ok(
        &mut ctx,
        "symbol",
        json!({ "op": "outline", "repo": [CORE], "path": "src/lib.rs", "verbosity": d }),
    );
    assert!(
        outline["symbols"].as_array().unwrap().contains(symbol),
        "the outline lists the definition as definitions gave it: {outline}"
    );
    let read = ok(
        &mut ctx,
        "read",
        json!({ "repo": CORE, "path": "src/lib.rs", "symbol": "PricingClient.price",
                "verbosity": d }),
    );
    assert_eq!(
        read["loc"], symbol["loc"],
        "read names the symbol it served"
    );
    assert_eq!(read["outline"], json!([symbol]));
    let found = ok(
        &mut ctx,
        "search",
        json!({ "query": "fn price", "mode": "literal", "scope": ["code"], "repo": [CORE],
                "verbosity": d }),
    );
    let hit = &found["hits"][0];
    assert_eq!(
        hit["loc"],
        json!({ "repo": CORE, "path": "src/lib.rs", "commit": head, "lines": [10, 10],
                "symbol": "PricingClient.price" }),
        "a search hit is one line of the same symbol at the same commit"
    );
    assert_eq!(hit["signature"], symbol["signature"]);
    assert_eq!(hit["refs"], symbol["refs"]);

    // ---- one note line: read, search, links and map ----
    let note = ok(
        &mut ctx,
        "read",
        json!({ "note": "projects/pricing.md", "verbosity": d }),
    );
    let checksum =
        note_checksum(&std::fs::read(vault_dir(&root).join("projects/pricing.md")).unwrap());
    assert_eq!(
        note["loc"],
        json!({ "vault": "person/alex", "note": "projects/pricing.md", "checksum": checksum })
    );
    let decision = note["lines"]
        .as_array()
        .unwrap()
        .iter()
        .find(|line| line["category"] == "decision")
        .expect("the decision line");
    let line_loc = &decision["loc"];
    assert_eq!(line_loc["checksum"], checksum.as_str());
    assert_eq!(line_loc["lines"][0], line_loc["lines"][1]);
    assert_eq!(line_loc["line_id"].as_str().unwrap().len(), 12);
    let hits = ok(
        &mut ctx,
        "search",
        json!({ "query": "Price lookups go through", "mode": "literal", "scope": ["notes"],
                "path": "projects/pricing.md", "verbosity": d }),
    );
    assert_eq!(&hits["hits"][0]["loc"], line_loc);
    assert_eq!(
        &hits["hits"][0]["line"], decision,
        "search and read serve one ObsLine"
    );
    let linked = ok(
        &mut ctx,
        "links",
        json!({ "repo": CORE, "path": "src/lib.rs", "symbol": "PricingClient.price",
                "kind": ["anchor"] }),
    );
    assert_eq!(&linked["edges"][0]["from"], line_loc);
    assert_eq!(linked["edges"][0]["drift"], decision["anchors"][0]);
    assert_eq!(
        linked["edges"][0]["to"],
        json!({ "repo": CORE, "path": "src/lib.rs", "commit": o.core_first.to_hex(),
                "symbol": "PricingClient.price" }),
        "the anchor's end is the code at the commit the line pins"
    );
    let mapped = ok(&mut ctx, "map", json!({ "node": format!("{CORE}/src") }));
    assert!(
        mapped["notes"].as_array().unwrap().contains(line_loc),
        "map lists the line under the directory it cites: {mapped}"
    );
    let cited = ok(
        &mut ctx,
        "read",
        json!({ "anchor": decision["anchors"][0]["anchor"], "verbosity": d }),
    );
    assert!(
        cited["cited_by"].as_array().unwrap().contains(line_loc),
        "{cited}"
    );

    // ---- one commit: history, search and read ----
    let log = ok(
        &mut ctx,
        "history",
        json!({ "op": "log", "repo": [CORE], "limit": 1, "verbosity": d }),
    );
    let commit = &log["commits"][0];
    assert_eq!(commit["loc"], json!({ "repo": CORE, "commit": head }));
    let by_message = ok(
        &mut ctx,
        "search",
        json!({ "query": "Round to the nearest ten", "mode": "literal", "scope": ["commits"],
                "verbosity": d }),
    );
    assert_eq!(by_message["hits"][0]["loc"], commit["loc"]);
    assert_eq!(
        &by_message["hits"][0]["commit"], commit,
        "one Commit, whoever serves it"
    );
    let diff = ok(
        &mut ctx,
        "read",
        json!({ "repo": CORE, "commit": head, "verbosity": d }),
    );
    assert_eq!(diff["loc"], commit["loc"]);
    assert_eq!(&diff["commit"], commit);
    let blamed = ok(
        &mut ctx,
        "history",
        json!({ "op": "blame", "repo": [CORE], "path": "src/lib.rs", "lines": [17, 17],
                "verbosity": d }),
    );
    assert_eq!(&blamed["blame"][0]["commit"], commit);

    // ---- one ref: the same `resolved` entry from the five tools that take `ref` ----
    let entry = json!({ "input": "main", "as": "ref", "repo": CORE, "ref": "refs/heads/main",
                        "commit": head, "commit_time": commit["time"] });
    for (tool, args) in [
        (
            "search",
            json!({ "query": "price", "scope": ["code"], "repo": [CORE], "ref": "main" }),
        ),
        (
            "read",
            json!({ "repo": CORE, "path": "Cargo.toml", "ref": "main" }),
        ),
        (
            "symbol",
            json!({ "op": "definitions", "name": "round", "repo": [CORE], "ref": "main" }),
        ),
        ("map", json!({ "node": CORE, "ref": "main" })),
        (
            "history",
            json!({ "op": "log", "repo": [CORE], "ref": "main" }),
        ),
    ] {
        let answer = ok(&mut ctx, tool, args);
        assert_eq!(answer["resolved"], json!([entry]), "{tool}");
    }
    // The full name is the same ref, and a repository a glob selected that does not
    // track the ref is left out of the answer and of `resolved` alike.
    for (tool, args) in [
        (
            "search",
            json!({ "query": "odd", "scope": ["code"], "ref": "refs/heads/odd" }),
        ),
        (
            "symbol",
            json!({ "op": "definitions", "name": "round", "ref": "main",
                           "repo": ["example.test/acme/pricing-*"] }),
        ),
        ("history", json!({ "op": "log", "ref": "odd" })),
    ] {
        let answer = ok(&mut ctx, tool, args.clone());
        let resolved = answer["resolved"].as_array().unwrap();
        assert_eq!(resolved.len(), 1, "{tool} {args}: {answer}");
        assert_eq!(resolved[0]["repo"], CORE);
        assert_eq!(resolved[0]["as"], "ref");
    }
    // Named outright, a repository that does not track the ref is `not_found`; so is a
    // ref nothing tracks.
    for (tool, mut args) in [
        ("search", json!({ "query": "price", "scope": ["code"] })),
        ("symbol", json!({ "op": "definitions", "name": "round" })),
        ("history", json!({ "op": "log" })),
    ] {
        args["ref"] = json!("odd");
        args["repo"] = json!([CORE, WEB]);
        let named = mcp::call_tool(&mut ctx, tool, &args).unwrap_err();
        assert_eq!(named.code(), "not_found", "{tool}: {named}");
        assert!(named.to_string().contains(WEB), "{tool}: {named}");
        args["ref"] = json!("no-such-branch");
        args.as_object_mut().unwrap().remove("repo");
        let nowhere = mcp::call_tool(&mut ctx, tool, &args).unwrap_err();
        assert_eq!(nowhere.code(), "not_found", "{tool}: {nowhere}");
    }
    // A date resolves to the same entry in the two tools that take a range.
    let dated = json!({ "since": "2023-11-14T23:00:00Z", "until": "2023-11-16" });
    let mut searched = json!({ "query": "the", "scope": ["commits"] });
    let mut logged = json!({ "op": "log" });
    for (key, value) in dated.as_object().unwrap() {
        searched[key] = value.clone();
        logged[key] = value.clone();
    }
    let searched = ok(&mut ctx, "search", searched);
    let logged = ok(&mut ctx, "history", logged);
    assert_eq!(searched["resolved"], logged["resolved"]);
    assert_eq!(searched["resolved"].as_array().unwrap().len(), 6);

    // ---- odd input ----
    // Arguments that pass the schema and mean nothing, or mean harm. Each is answered
    // or refused with a contract code; none is the server's fault (a panic inside a
    // tool is `internal`), and none of the writes lands.
    let long = "a".repeat(5000);
    let vault_before = files_under(&root.vaults_dir());
    let odd: Vec<(&str, Value)> = vec![
        ("search", json!({ "query": "\u{0}" })),
        (
            "search",
            json!({ "query": long, "scope": ["code", "notes", "commits", "diffs"] }),
        ),
        (
            "search",
            json!({ "query": ".*", "mode": "regex", "limit": 200, "verbosity": d }),
        ),
        (
            "search",
            json!({ "query": "(?i)(a|b)*c{1000}", "mode": "regex" }),
        ),
        (
            "search",
            json!({ "query": "x", "path": "../../etc", "repo": ["*"], "lang": ["nope"] }),
        ),
        (
            "search",
            json!({ "query": "x", "since": "9999-99-99", "scope": ["commits"] }),
        ),
        (
            "search",
            json!({ "query": "x", "as_of": "refs/heads/../main", "scope": ["code"] }),
        ),
        (
            "search",
            json!({ "query": "x", "until": "0000-00-00", "scope": ["commits", "notes"] }),
        ),
        (
            "search",
            json!({ "query": "price", "author": { "model": "*" }, "group_by": "author" }),
        ),
        (
            "search",
            json!({ "query": "price", "kind": ["\u{202e}"], "group_by": "lang" }),
        ),
        ("read", json!({ "anchor": "code://" })),
        ("read", json!({ "anchor": "code://x@1234567" })),
        (
            "read",
            json!({ "anchor": format!("code://{CORE}/src/lib.rs#L0-L0@{head}") }),
        ),
        (
            "read",
            json!({ "anchor": format!("code://{CORE}/%00%ff#x@{head}") }),
        ),
        (
            "read",
            json!({ "repo": CORE, "path": "../../../etc/passwd" }),
        ),
        ("read", json!({ "repo": CORE, "path": "/src/lib.rs" })),
        ("read", json!({ "repo": CORE, "path": "src" })),
        (
            "read",
            json!({ "repo": CORE, "path": "src/lib.rs", "lines": [1, 4294967295u32] }),
        ),
        (
            "read",
            json!({ "repo": CORE, "path": "src/lib.rs", "lines": [4000000000u32, 4294967295u32] }),
        ),
        (
            "read",
            json!({ "repo": CORE, "path": "src/lib.rs", "symbol": "\u{0}" }),
        ),
        ("read", json!({ "repo": CORE, "commit": "HEAD~1000000" })),
        ("read", json!({ "repo": CORE, "commit": "@{-1}" })),
        ("read", json!({ "repo": CORE, "commit": "main:src/lib.rs" })),
        (
            "read",
            json!({ "repo": CORE, "path": "src/lib.rs", "as_of": "1970-01-01" }),
        ),
        (
            "read",
            json!({ "repo": PAYMENTS, "path": "assets/logo.png" }),
        ),
        (
            "read",
            json!({ "repo": PAYMENTS, "path": "docs/legacy.txt", "verbosity": d }),
        ),
        ("read", json!({ "note": "../exograph.toml" })),
        ("read", json!({ "note": ".." })),
        ("read", json!({ "note": "sources" })),
        ("read", json!({ "note": ".exograph/authors/015ee0e9.md" })),
        (
            "read",
            json!({ "note": "projects/pricing.md", "lines": [900, 901] }),
        ),
        ("symbol", json!({ "op": "definitions", "name": "*" })),
        ("symbol", json!({ "op": "definitions", "name": long })),
        ("symbol", json!({ "op": "references", "name": "::" })),
        (
            "symbol",
            json!({ "op": "callers", "name": "->", "depth": 5 }),
        ),
        (
            "symbol",
            json!({ "op": "callees", "name": ".", "depth": 5, "limit": 200 }),
        ),
        (
            "symbol",
            json!({ "op": "definitions", "name": "price", "kind": ["nonsense"] }),
        ),
        (
            "symbol",
            json!({ "op": "outline", "repo": [CORE], "path": ".." }),
        ),
        (
            "symbol",
            json!({ "op": "outline", "repo": [CORE], "path": "src/" }),
        ),
        (
            "symbol",
            json!({ "op": "outline", "repo": [PAYMENTS], "path": "assets/logo.png" }),
        ),
        ("map", json!({ "node": "////" })),
        ("map", json!({ "node": "example.test/../.." })),
        ("map", json!({ "node": long })),
        ("map", json!({ "node": format!("{CORE}/src/lib.rs/x") })),
        ("map", json!({ "node": format!("{CORE}/src/../src") })),
        ("map", json!({ "node": CORE, "ref": "refs/heads/../main" })),
        (
            "map",
            json!({ "node": "", "budget_tokens": 200, "verbosity": d }),
        ),
        ("history", json!({ "op": "log", "path": "**" })),
        (
            "history",
            json!({ "op": "log", "path": "..", "symbol": "x" }),
        ),
        (
            "history",
            json!({ "op": "log", "since": "2030-01-01", "until": "1990-01-01" }),
        ),
        (
            "history",
            json!({ "op": "log", "since": "main", "until": "main" }),
        ),
        (
            "history",
            json!({ "op": "log", "author": { "person": "\u{0}" } }),
        ),
        (
            "history",
            json!({ "op": "blame", "repo": [CORE], "path": "src" }),
        ),
        (
            "history",
            json!({ "op": "blame", "repo": [CORE], "path": "src/lib.rs",
                            "lines": [4000000000u32, 4294967295u32] }),
        ),
        (
            "history",
            json!({ "op": "blame", "repo": [PAYMENTS], "path": "assets/logo.png" }),
        ),
        ("history", json!({ "op": "pickaxe", "query": "(" })),
        (
            "history",
            json!({ "op": "pickaxe", "query": "(", "mode": "regex" }),
        ),
        (
            "history",
            json!({ "op": "pickaxe", "query": ".*", "mode": "regex", "limit": 200 }),
        ),
        (
            "history",
            json!({ "op": "activity", "group_by": "path", "path": "*", "limit": 200 }),
        ),
        ("links", json!({ "note": ".." })),
        ("links", json!({ "note": "/" })),
        (
            "links",
            json!({ "note": "projects/pricing.md", "line_id": "000000000000" }),
        ),
        ("links", json!({ "repo": "x" })),
        (
            "links",
            json!({ "repo": CORE, "path": "../", "symbol": "%" }),
        ),
        (
            "links",
            json!({ "repo": CORE, "depth": 5, "limit": 200, "verbosity": d }),
        ),
        (
            "links",
            json!({ "note": "projects/pricing.md", "depth": 5, "group_by": "tier" }),
        ),
        ("status", json!({ "repo": ["*"] })),
        ("status", json!({ "repo": ["*/*/*", long] })),
    ];
    let relation = json!([{ "type": "depends_on", "target": "Pricing" }]);
    let unwritable: Vec<Value> = [
        "../outside.md",
        "a/../../outside.md",
        "/tmp/outside.md",
        "sources/new.md",
        "sources/../sources/new.md",
        ".hidden/new.md",
        "projects/.hidden/new.md",
        ".exograph/authors/00000000.md",
        "projects/\u{0}.md",
        "projects//double.md",
        "./projects/dot.md",
        "projects/pricing.md/inside.md",
    ]
    .into_iter()
    .map(|note| json!({ "note": note, "title": "Odd", "relations": relation }))
    .chain(
        [
            "two\nlines",
            "a tag of its own #stated",
            "a stamp of its own (by:alex 2026-01-01)",
            "a source of its own src:[[Pricing review 2026-11-28]]",
            "no evidence at all",
        ]
        .into_iter()
        .map(|text| {
            json!({ "note": "projects/odd.md", "title": "Odd",
                    "observations": [{ "category": "fact", "text": text,
                                       "provenance": "stated" }] })
        }),
    )
    .collect();
    for (tool, args) in odd
        .into_iter()
        .chain(unwritable.into_iter().map(|args| ("note_append", args)))
    {
        match mcp::call_tool(&mut ctx, tool, &args) {
            Ok(answer) => {
                assert_ne!(tool, "note_append", "{args} was written: {answer}");
                assert_contract_shape(tool, &args, &answer, &[CORE, PAYMENTS, WEB]);
            }
            Err(e) => {
                assert!(e.is_contract_code(), "{tool} {args}: {e}");
                let body = e.to_json();
                assert!(body["error"]["message"].is_string(), "{tool} {args}");
            }
        }
    }
    assert!(
        files_under(&root.vaults_dir()) == vault_before,
        "a refused write changed the vault"
    );
    assert!(!root_dir.join("outside.md").exists() && !tmp.path().join("outside.md").exists());

    // ---- cursors ----
    let paged = [
        ("search", json!({ "query": "price", "limit": 1 })),
        (
            "symbol",
            json!({ "op": "definitions", "name": "quote", "limit": 1 }),
        ),
        ("history", json!({ "op": "log", "limit": 1 })),
        (
            "history",
            json!({ "op": "activity", "group_by": "path", "limit": 1 }),
        ),
        (
            "links",
            json!({ "note": "projects/pricing.md", "limit": 1 }),
        ),
    ];
    let cursors: Vec<Value> = paged
        .iter()
        .map(|(tool, args)| {
            let first = ok(&mut ctx, tool, args.clone());
            assert_eq!(first["more"], true, "{tool} {args}");
            first["cursor"].clone()
        })
        .collect();
    for (at, (tool, args)) in paged.iter().enumerate() {
        for (from, cursor) in cursors.iter().enumerate() {
            let mut next = args.clone();
            next["cursor"] = cursor.clone();
            let answer = mcp::call_tool(&mut ctx, tool, &next);
            if at == from {
                // Its own cursor continues the call, at either verbosity.
                answer.unwrap_or_else(|e| panic!("{tool} {next}: {e}"));
                next["verbosity"] = json!(d);
                ok(&mut ctx, tool, next);
            } else {
                let e = answer.expect_err("a cursor of another call");
                assert_eq!(
                    e.code(),
                    "invalid_argument",
                    "{tool} with a cursor of {from}: {e}"
                );
                assert_eq!(e.to_json()["error"]["field"], "cursor");
            }
        }
        // Text that is no cursor at all, and a cursor of the same tool with another
        // argument.
        let mut junk = args.clone();
        junk["cursor"] = json!("bm90IGEgY3Vyc29y");
        let e = mcp::call_tool(&mut ctx, tool, &junk).unwrap_err();
        assert_eq!(e.to_json()["error"]["field"], "cursor", "{tool}: {e}");
    }
    // A head that moves expires every one of them the same way. `links` reads the
    // catalog, which the push below also changes.
    o.core
        .write("README.md", "# pricing-core\n\nPrices, rounded.\n");
    o.core.commit("Say that prices are rounded");
    sync(&root, true);
    for ((tool, args), cursor) in paged.iter().zip(&cursors) {
        let mut next = args.clone();
        next["cursor"] = cursor.clone();
        let e = mcp::call_tool(&mut ctx, tool, &next).unwrap_err();
        assert_eq!(e.code(), "cursor_expired", "{tool} {args}: {e}");
    }

    // ---- the command line ----
    // `exograph call` without `--as`: a session without a caller, which reads code and
    // no notes and cannot write (contract 7.4). With `--as person:alex` it is alex's
    // session, which reads the fixture's notes.
    const AS_ALEX: [&str; 2] = ["--as", "person:alex"];
    let mut unnamed = mcp::Ctx::open_as(root.clone(), None, false).unwrap();
    let mut alex = testkit::open(root.clone(), Some("alex".to_string()), false).unwrap();
    let run = |who: &[&str], tool: &str, args: Value| {
        std::process::Command::new(env!("CARGO_BIN_EXE_exograph"))
            .args(["call", "--root", root_dir.to_str().unwrap()])
            .args(who)
            .args([tool, &args.to_string()])
            .output()
            .expect("run the exograph binary")
    };
    for (tool, args, code) in [
        (
            "read",
            json!({ "note": "projects/no-such-note.md" }),
            "not_found",
        ),
        (
            "search",
            json!({ "query": "(", "mode": "regex" }),
            "invalid_argument",
        ),
        (
            "symbol",
            json!({ "op": "definitions", "name": "NoSuchSymbolAnywhere" }),
            "not_found",
        ),
        (
            "map",
            json!({ "node": "example.test/acme/nothing" }),
            "not_found",
        ),
        (
            "history",
            json!({ "op": "log", "repo": ["example.test/acme/nothing"] }),
            "not_found",
        ),
        ("links", json!({ "note": "No Such Note" }), "not_found"),
        (
            "note_append",
            json!({ "note": "a.md", "title": "A",
                    "relations": [{ "type": "depends_on", "target": "B" }] }),
            "refused",
        ),
        (
            "status",
            json!({ "repo": ["example.test/acme/nothing"] }),
            "not_found",
        ),
    ] {
        // Every call is made without a caller. The two that name a note to read are
        // made as alex too: there `not_found` is about the note, not about a caller
        // who reads no vault.
        let mut sessions: Vec<(&[&str], &mut mcp::Ctx)> = vec![(&[], &mut unnamed)];
        if matches!(tool, "read" | "links") {
            sessions.push((&AS_ALEX, &mut alex));
        }
        for (who, session) in sessions {
            let out = run(who, tool, args.clone());
            assert_eq!(
                out.status.code(),
                Some(1),
                "{tool} {args} failed and must not exit with success"
            );
            let body: Value = serde_json::from_slice(&out.stdout)
                .unwrap_or_else(|e| panic!("{tool} {args}: stdout is not JSON: {e}"));
            assert_eq!(body["error"]["code"], code, "{tool} {args}: {body}");
            assert!(body["error"]["message"].is_string());
            // The same body the library gives a session started the same way.
            let direct = mcp::call_tool(session, tool, &args).unwrap_err();
            assert_eq!(body, direct.to_json(), "{tool} {args}");
        }
    }
    // alex's session does read the notes from the command line.
    let pricing = json!({ "note": "projects/pricing.md" });
    let out = run(&AS_ALEX, "read", pricing.clone());
    assert_eq!(out.status.code(), Some(0));
    let body: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(body["loc"]["vault"], VAULT);
    assert_eq!(body, ok(&mut alex, "read", pricing));
    let out = run(
        &[],
        "symbol",
        json!({ "op": "definitions", "name": "PricingClient" }),
    );
    assert_eq!(out.status.code(), Some(0));
    let body: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(
        body,
        ok(
            &mut ctx,
            "symbol",
            json!({ "op": "definitions", "name": "PricingClient" })
        )
    );
}
