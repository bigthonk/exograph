//! One file content into `sym`, `ref`, `dep` and `api` rows.

use rusqlite::Connection;

use super::{Extracted, ParseStatus, extract};
use crate::error::Result;

pub(crate) fn index_blob(
    conn: &Connection,
    blob_id: i64,
    path: &str,
    bytes: &[u8],
) -> Result<ParseStatus> {
    let extracted = extract(path, bytes);
    store(conn, blob_id, &extracted)?;
    Ok(extracted.parse)
}

/// Writes the rows of one extraction. `local_id` is the position in each list, which is
/// file order, so the rows are a function of the content and the path alone.
pub(crate) fn store(conn: &Connection, blob_id: i64, extracted: &Extracted) -> Result<()> {
    {
        let mut insert = conn.prepare_cached(
            "INSERT INTO sym (blob_id, local_id, parent, kind, name, qname, start_line, end_line,
                              start_byte, end_byte, signature, doc_start, doc_end)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13)",
        )?;
        for (local_id, sym) in extracted.syms.iter().enumerate() {
            insert.execute((
                blob_id,
                local_id as i64,
                sym.parent,
                &sym.kind,
                &sym.name,
                &sym.qname,
                sym.start_line,
                sym.end_line,
                sym.start_byte,
                sym.end_byte,
                &sym.signature,
                sym.doc.map(|d| d.0),
                sym.doc.map(|d| d.1),
            ))?;
        }
    }
    {
        let mut insert = conn.prepare_cached(
            "INSERT INTO ref (blob_id, local_id, kind, name, enclosing, line, start_byte, end_byte)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
        )?;
        for (local_id, reference) in extracted.refs.iter().enumerate() {
            insert.execute((
                blob_id,
                local_id as i64,
                &reference.kind,
                &reference.name,
                reference.enclosing,
                reference.line,
                reference.start_byte,
                reference.end_byte,
            ))?;
        }
    }
    {
        let mut insert = conn.prepare_cached(
            "INSERT INTO dep (blob_id, local_id, ecosystem, role, package, version, scope, line)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
        )?;
        for (local_id, dep) in extracted.deps.iter().enumerate() {
            insert.execute((
                blob_id,
                local_id as i64,
                &dep.ecosystem,
                &dep.role,
                &dep.package,
                &dep.version,
                &dep.scope,
                dep.line,
            ))?;
        }
    }
    {
        let mut insert = conn.prepare_cached(
            "INSERT INTO api (blob_id, local_id, kind, role, name, method, source, sym, line)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
        )?;
        for (local_id, api) in extracted.apis.iter().enumerate() {
            insert.execute((
                blob_id,
                local_id as i64,
                &api.kind,
                &api.role,
                &api.name,
                &api.method,
                &api.source,
                api.sym,
                api.line,
            ))?;
        }
    }
    conn.prepare_cached("UPDATE blob SET lang = ?2, parse = ?3 WHERE id = ?1")?
        .execute((blob_id, extracted.lang, extracted.parse.as_str()))?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::store::db::{self, NewBlob};
    use crate::util::Oid;

    fn shard() -> Connection {
        let conn = Connection::open_in_memory().unwrap();
        conn.execute_batch(db::SHARD_SQL).unwrap();
        conn
    }

    fn blob(conn: &Connection, n: u8, bytes: &[u8]) -> i64 {
        db::insert_blob(
            conn,
            &NewBlob {
                oid: Oid::from_bytes(&[n; 20]).unwrap(),
                lang: None,
                bytes: bytes.len() as u64,
                lines: 1,
                text: true,
                parse: "none",
            },
        )
        .unwrap()
    }

    fn dump(conn: &Connection, table: &str) -> Vec<String> {
        let mut stmt = conn
            .prepare(&format!("SELECT * FROM {table} ORDER BY blob_id, local_id"))
            .unwrap();
        let columns = stmt.column_count();
        stmt.query_map([], |row| {
            Ok((0..columns)
                .map(|i| format!("{:?}", row.get_ref(i).unwrap()))
                .collect::<Vec<_>>()
                .join("|"))
        })
        .unwrap()
        .collect::<rusqlite::Result<_>>()
        .unwrap()
    }

    #[test]
    fn a_blob_gets_its_rows_its_language_and_its_parse_status() {
        let conn = shard();
        let source = b"/// Doc.\npub struct A;\nimpl A {\n    fn m(&self) { helper(); }\n}\nfn helper() {}\n";
        let id = blob(&conn, 1, source);
        assert_eq!(
            index_blob(&conn, id, "src/a.rs", source).unwrap(),
            ParseStatus::Ok
        );
        let (lang, parse): (Option<String>, String) = conn
            .query_row("SELECT lang, parse FROM blob WHERE id = ?1", [id], |r| {
                Ok((r.get(0)?, r.get(1)?))
            })
            .unwrap();
        assert_eq!(lang.as_deref(), Some("rust"));
        assert_eq!(parse, "ok");
        type SymRow = (i64, Option<i64>, String, String, i64, i64, Option<i64>);
        let syms: Vec<SymRow> = conn
            .prepare("SELECT local_id, parent, kind, qname, start_line, end_line, doc_start FROM sym ORDER BY local_id")
            .unwrap()
            .query_map([], |r| {
                Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?, r.get(5)?, r.get(6)?))
            })
            .unwrap()
            .collect::<rusqlite::Result<_>>()
            .unwrap();
        assert_eq!(
            syms,
            vec![
                (
                    0,
                    None,
                    "struct".to_string(),
                    "A".to_string(),
                    2,
                    2,
                    Some(0)
                ),
                (
                    1,
                    Some(0),
                    "method".to_string(),
                    "A.m".to_string(),
                    4,
                    4,
                    None
                ),
                (
                    2,
                    None,
                    "function".to_string(),
                    "helper".to_string(),
                    6,
                    6,
                    None
                ),
            ]
        );
        let refs: Vec<(String, String, Option<i64>, i64)> = conn
            .prepare("SELECT kind, name, enclosing, line FROM ref ORDER BY local_id")
            .unwrap()
            .query_map([], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)))
            .unwrap()
            .collect::<rusqlite::Result<_>>()
            .unwrap();
        assert_eq!(
            refs,
            vec![
                ("type".to_string(), "A".to_string(), None, 3),
                ("call".to_string(), "helper".to_string(), Some(1), 4),
            ]
        );
    }

    #[test]
    fn manifests_and_interfaces_get_rows_without_a_language() {
        let conn = shard();
        let cargo = b"[package]\nname = \"a\"\nversion = \"1.0.0\"\n\n[dependencies]\nb = \"2\"\n";
        let id = blob(&conn, 1, cargo);
        assert_eq!(
            index_blob(&conn, id, "Cargo.toml", cargo).unwrap(),
            ParseStatus::None
        );
        let proto = b"package p;\nservice S { rpc M (A) returns (B); }\n";
        let id = blob(&conn, 2, proto);
        assert_eq!(
            index_blob(&conn, id, "api/s.proto", proto).unwrap(),
            ParseStatus::None
        );
        assert_eq!(dump(&conn, "dep").len(), 2);
        assert_eq!(dump(&conn, "api").len(), 1);
        let langs: Vec<(Option<String>, String)> = conn
            .prepare("SELECT lang, parse FROM blob ORDER BY id")
            .unwrap()
            .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))
            .unwrap()
            .collect::<rusqlite::Result<_>>()
            .unwrap();
        assert_eq!(
            langs,
            vec![(None, "none".to_string()), (None, "none".to_string())]
        );
    }

    #[test]
    fn syntax_errors_are_partial_and_odd_bytes_are_failed() {
        let conn = shard();
        let broken = b"fn ok() {}\nfn broken( {\n";
        let id = blob(&conn, 1, broken);
        assert_eq!(
            index_blob(&conn, id, "a.rs", broken).unwrap(),
            ParseStatus::Partial
        );
        let not_utf8 = b"fn a() {}\n\xff\xfe";
        let id = blob(&conn, 2, not_utf8);
        assert_eq!(
            index_blob(&conn, id, "b.rs", not_utf8).unwrap(),
            ParseStatus::Failed
        );
        let text = b"just words\n";
        let id = blob(&conn, 3, text);
        assert_eq!(
            index_blob(&conn, id, "notes.txt", text).unwrap(),
            ParseStatus::None
        );
        let parses: Vec<String> = conn
            .prepare("SELECT parse FROM blob ORDER BY id")
            .unwrap()
            .query_map([], |r| r.get(0))
            .unwrap()
            .collect::<rusqlite::Result<_>>()
            .unwrap();
        assert_eq!(parses, ["partial", "failed", "none"]);
        // The function before the error is still a symbol.
        let n: i64 = conn
            .query_row("SELECT count(*) FROM sym WHERE name = 'ok'", [], |r| {
                r.get(0)
            })
            .unwrap();
        assert_eq!(n, 1);
    }

    #[test]
    fn the_same_content_gives_the_same_rows() {
        let source = include_bytes!("link.rs");
        let (a, b) = (shard(), shard());
        for conn in [&a, &b] {
            let id = blob(conn, 7, source);
            index_blob(conn, id, "src/syntax/link.rs", source).unwrap();
        }
        for table in ["sym", "ref", "dep", "api"] {
            assert_eq!(dump(&a, table), dump(&b, table), "{table}");
        }
        assert!(dump(&a, "sym").len() > 10);
        assert!(dump(&a, "ref").len() > 100);
    }
}
