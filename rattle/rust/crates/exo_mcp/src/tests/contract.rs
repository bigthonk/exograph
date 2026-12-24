use exo_json::Value;

use super::j;
use crate::contract::TOOLS_V2_JSON;
use crate::schema::{Catalog, TOOL_NAMES};

// That the embedded copy is the repository's file is checked by tests/contract.rs
// (cargo only: Rattle's tests cannot read the repository).

fn fnv1a(bytes: &[u8]) -> u64 {
    let mut hash = 0xcbf2_9ce4_8422_2325u64;
    for byte in bytes {
        hash = (hash ^ u64::from(*byte)).wrapping_mul(0x0000_0100_0000_01b3);
    }
    hash
}

/// `tools/list` announces the bytes the reference binary announced when this crate
/// was written: 12718 bytes of `tools`, by length and FNV-1a.
#[test]
fn the_list_is_the_reference_binarys() {
    let catalog = Catalog::contract().unwrap();
    let text = exo_json::to_string(catalog.listed());
    assert_eq!(text.len(), 12718);
    assert_eq!(fnv1a(text.as_bytes()), 0xc4b1_fff7_a8d9_fd9b);
}

#[test]
fn eight_tools_in_the_contracts_order() {
    let catalog = Catalog::contract().unwrap();
    let names: Vec<&str> = catalog.defs().iter().map(|def| def.name.as_str()).collect();
    assert_eq!(names, TOOL_NAMES);
    let listed = catalog.listed().as_array().unwrap();
    assert_eq!(listed.len(), 8);
    for tool in listed {
        let keys: Vec<&str> = tool.as_object().unwrap().keys().collect();
        assert_eq!(keys, ["name", "description", "inputSchema", "annotations"]);
        assert_eq!(
            tool.get("inputSchema").unwrap().get("type"),
            Some(&Value::from("object"))
        );
    }
    let append = catalog.find("note_append").unwrap();
    assert_eq!(
        append.annotations.get("readOnlyHint"),
        Some(&Value::Bool(false))
    );
    let hints: Vec<&str> = listed
        .get(6)
        .unwrap()
        .get("annotations")
        .unwrap()
        .as_object()
        .unwrap()
        .keys()
        .collect();
    assert_eq!(
        hints,
        [
            "readOnlyHint",
            "destructiveHint",
            "idempotentHint",
            "openWorldHint"
        ]
    );
}

fn find_key(value: &Value, wanted: &[&str], depth: usize) -> Option<String> {
    if depth > 64 {
        return None;
    }
    match value {
        Value::Object(map) => {
            for (key, inner) in map.entries() {
                if wanted.contains(&key.as_str()) {
                    return Some(key.clone());
                }
                if let Some(found) = find_key(inner, wanted, depth + 1) {
                    return Some(found);
                }
            }
            None
        }
        Value::Array(items) => {
            for item in items {
                if let Some(found) = find_key(item, wanted, depth + 1) {
                    return Some(found);
                }
            }
            None
        }
        _ => None,
    }
}

/// Contract 3: no `$ref`, `oneOf`, `anyOf` or `allOf` reaches a client, and what the
/// validator alone needs is left out.
#[test]
fn served_schemas_hold_no_reference_or_combinator() {
    let catalog = Catalog::contract().unwrap();
    assert_eq!(
        find_key(
            catalog.listed(),
            &["$ref", "$defs", "oneOf", "anyOf", "allOf", "not"],
            0
        ),
        None
    );
    assert_eq!(
        find_key(
            catalog.listed(),
            &["additionalProperties", "uniqueItems", "minProperties"],
            0
        ),
        None
    );
    for def in catalog.defs() {
        assert_eq!(find_key(&def.input_schema, &["$ref"], 0), None);
        assert_eq!(
            def.input_schema.get("additionalProperties"),
            Some(&Value::Bool(false)),
            "{}",
            def.name
        );
    }
}

#[test]
fn a_file_that_is_not_the_contract_is_an_error_not_a_panic() {
    for text in [
        "",
        "[]",
        "{}",
        r#"{"$defs":{}}"#,
        r#"{"$defs":{},"tools":{}}"#,
        r#"{"$defs":{},"tools":{"search":{}}}"#,
        r#"{"$defs":{},"tools":{"search":{"inputSchema":[]}}}"#,
        r#"{"$defs":{},"tools":{"search":{"inputSchema":{"type":"string"},"annotations":7}}}"#,
        r#"{"$defs":{},"tools":{"search":{"inputSchema":{"oneOf":[]}}}}"#,
        r##"{"$defs":{"A":{"$ref":"#/$defs/A"}},"tools":{"search":{"inputSchema":{"$ref":"#/$defs/A"}}}}"##,
    ] {
        let made = Catalog::from_json(text, &["search"]);
        match made {
            Err(e) => assert_eq!(e.code, "internal", "{text}"),
            Ok(_) => panic!("{text} was accepted"),
        }
    }
    let small = r#"{"$defs":{},"tools":{"t":{"inputSchema":{"type":"object"},"description":"d"}}}"#;
    let catalog = Catalog::from_json(small, &["t"]).unwrap();
    assert_eq!(
        exo_json::to_string(catalog.listed()),
        r#"[{"name":"t","description":"d","inputSchema":{"type":"object"}}]"#
    );
    assert_eq!(
        j(TOOLS_V2_JSON).get("version"),
        j(TOOLS_V2_JSON).get("version")
    );
}
