use super::ok;
use crate::{FieldError, Map, Number, ObjectBuilder, Value};

#[test]
fn type_names_and_predicates() {
    let cases = [
        ("null", "null"),
        ("true", "boolean"),
        ("1", "number"),
        ("\"s\"", "string"),
        ("[]", "array"),
        ("{}", "object"),
    ];
    for (text, name) in cases {
        let value = ok(text);
        assert_eq!(value.type_name(), name);
        assert_eq!(value.is_null(), name == "null");
        assert_eq!(value.is_bool(), name == "boolean");
        assert_eq!(value.is_number(), name == "number");
        assert_eq!(value.is_string(), name == "string");
        assert_eq!(value.is_array(), name == "array");
        assert_eq!(value.is_object(), name == "object");
    }
}

#[test]
fn accessors_return_none_for_other_types() {
    let text = Value::from("7");
    assert_eq!(text.as_str(), Some("7"));
    assert_eq!(text.as_i64(), None);
    assert_eq!(text.as_u64(), None);
    assert_eq!(text.as_f64(), None);
    assert_eq!(text.as_bool(), None);
    assert_eq!(text.as_number(), None);
    assert!(text.as_array().is_none() && text.as_object().is_none());
    assert!(text.get("a").is_none() && text.at(0).is_none());
    assert_eq!(Value::from(true).as_bool(), Some(true));
    assert_eq!(Value::from(0).as_bool(), None);
    assert_eq!(Value::Null.as_str(), None);
}

#[test]
fn number_views() {
    let small = Number::from(7i64);
    assert_eq!(
        (small.as_i64(), small.as_u64(), small.as_f64()),
        (Some(7), Some(7), 7.0)
    );
    assert!(small.is_i64() && small.is_u64() && !small.is_f64());
    let negative = Number::from(-7i64);
    assert_eq!(
        (negative.as_i64(), negative.as_u64(), negative.as_f64()),
        (Some(-7), None, -7.0)
    );
    let large = Number::from(u64::MAX);
    assert_eq!((large.as_i64(), large.as_u64()), (None, Some(u64::MAX)));
    assert_eq!(large.as_f64(), 18446744073709551616.0);
    let float = Number::from_f64(2.0).unwrap();
    assert_eq!(
        (float.as_i64(), float.as_u64(), float.as_f64()),
        (None, None, 2.0)
    );
    assert!(float.is_f64());
    // The same integer is the same number, however it was made.
    assert_eq!(Number::from(1i64), Number::from(1u64));
    assert_eq!(Value::from(1i32), Value::from(1usize));
    assert_eq!(ok("1"), Value::from(1u32));
    // An integer and a float are different numbers, as in serde_json.
    assert_ne!(ok("1"), ok("1.0"));
    assert_eq!(ok("0.0"), ok("-0.0"));
    assert_eq!(ok("1.50"), ok("15e-1"));
}

#[test]
fn conversions() {
    assert_eq!(Value::from("a"), Value::String("a".to_string()));
    assert_eq!(Value::from("a".to_string()), Value::from(&"a".to_string()));
    assert_eq!(Value::from(vec!["a", "b"]).to_string(), r#"["a","b"]"#);
    assert_eq!(Value::from(Vec::<Value>::new()).to_string(), "[]");
    assert_eq!(Value::from(None::<i64>), Value::Null);
    assert_eq!(Value::from(Some(3)), Value::from(3));
    assert_eq!(Value::from(vec![Some(1), None]).to_string(), "[1,null]");
    assert_eq!(Value::from(Number::from(2u64)), Value::from(2));
    assert_eq!(Value::from(Map::new()).to_string(), "{}");
    assert_eq!(Value::default(), Value::Null);
}

#[test]
fn index_gives_null_for_anything_missing() {
    let value = ok(r#"{"a":[10,{"b":"c"}]}"#);
    assert_eq!(value["a"][0], Value::from(10));
    assert_eq!(value["a"][1]["b"], Value::from("c"));
    assert_eq!(value["a"][2], Value::Null);
    assert_eq!(value["x"]["y"][3]["z"], Value::Null);
    assert_eq!(value[0], Value::Null);
    assert_eq!(value["a"]["b"], Value::Null);
}

#[test]
fn pointers() {
    let value =
        ok(r#"{"a":{"b":[10,20,{"c":"d"}]},"":1,"x/y":2,"m~n":3,"~1":4," ":5,"01":6,"arr":[[7]]}"#);
    assert_eq!(value.pointer(""), Some(&value));
    assert_eq!(value.pointer("/a/b/0"), Some(&Value::from(10)));
    assert_eq!(value.pointer("/a/b/2/c").and_then(Value::as_str), Some("d"));
    assert_eq!(value.pointer("/"), Some(&Value::from(1)));
    assert_eq!(value.pointer("/x~1y"), Some(&Value::from(2)));
    assert_eq!(value.pointer("/m~0n"), Some(&Value::from(3)));
    assert_eq!(value.pointer("/~01"), Some(&Value::from(4)));
    assert_eq!(value.pointer("/ "), Some(&Value::from(5)));
    assert_eq!(value.pointer("/01"), Some(&Value::from(6)));
    assert_eq!(value.pointer("/arr/0/0"), Some(&Value::from(7)));
    assert_eq!(value.pointer("a"), None);
    assert_eq!(value.pointer("/a/b/3"), None);
    assert_eq!(value.pointer("/a/b/01"), None);
    assert_eq!(value.pointer("/a/b/+1"), None);
    assert_eq!(value.pointer("/a/b/-1"), None);
    assert_eq!(value.pointer("/a/b/1x"), None);
    assert_eq!(value.pointer("/a/b/"), None);
    assert_eq!(value.pointer("/a/b/99999999999999999999999999"), None);
    assert_eq!(value.pointer("/a/b/0/deeper"), None);
    assert_eq!(value.pointer("/missing"), None);
    assert_eq!(value.pointer("/a/"), None);
}

#[test]
fn pointer_mut_edits_in_place() {
    let mut value = ok(r#"{"a":{"b":[10,20]}}"#);
    *value.pointer_mut("/a/b/1").unwrap() = Value::from("x");
    assert_eq!(value.to_string(), r#"{"a":{"b":[10,"x"]}}"#);
    assert!(value.pointer_mut("/a/c").is_none());
    assert!(value.pointer_mut("nope").is_none());
    let taken = value.pointer_mut("/a").unwrap().take();
    assert_eq!(taken.to_string(), r#"{"b":[10,"x"]}"#);
    assert_eq!(value.to_string(), r#"{"a":null}"#);
    *value.pointer_mut("").unwrap() = Value::Null;
    assert_eq!(value, Value::Null);
}

#[test]
fn mutable_access() {
    let mut value = ok(r#"{"hits":[1,2,3],"more":false}"#);
    value
        .get_mut("hits")
        .and_then(Value::as_array_mut)
        .unwrap()
        .truncate(1);
    value.as_object_mut().unwrap().insert("cut", true);
    *value.get_mut("more").unwrap() = Value::from(true);
    *value.get_mut("hits").unwrap().at_mut(0).unwrap() = Value::from("one");
    assert_eq!(
        value.to_string(),
        r#"{"hits":["one"],"more":true,"cut":true}"#
    );
    assert!(Value::Null.get_mut("a").is_none());
    assert!(Value::Null.at_mut(0).is_none());
    assert!(Value::Null.as_array_mut().is_none() && Value::Null.as_object_mut().is_none());
}

#[test]
fn map_insert_get_remove() {
    let mut map = Map::new();
    assert!(map.is_empty());
    assert_eq!(map.insert("b", 1), None);
    assert_eq!(map.insert("a".to_string(), "x"), None);
    assert_eq!(map.insert("c", Value::Null), None);
    assert_eq!(map.insert("b", 2), Some(Value::from(1)));
    assert_eq!(map.len(), 3);
    assert_eq!(map.keys().collect::<Vec<_>>(), ["b", "a", "c"]);
    assert_eq!(map.get("b"), Some(&Value::from(2)));
    assert!(map.contains_key("c") && !map.contains_key("d"));
    assert_eq!(map.get("d"), None);
    *map.get_mut("a").unwrap() = Value::from(false);
    assert_eq!(map.remove("b"), Some(Value::from(2)));
    assert_eq!(map.remove("b"), None);
    assert_eq!(
        Value::Object(map.clone()).to_string(),
        r#"{"a":false,"c":null}"#
    );
    let pairs: Vec<(&str, &Value)> = map.iter().collect();
    assert_eq!(pairs, [("a", &Value::from(false)), ("c", &Value::Null)]);
    let mut seen = Vec::new();
    for (key, value) in &map {
        seen.push(format!("{key}={value}"));
    }
    assert_eq!(seen, ["a=false", "c=null"]);
    let owned: Vec<(String, Value)> = map.into_iter().collect();
    assert_eq!(owned.len(), 2);
}

#[test]
fn map_from_entries_drops_repeats() {
    let entries = vec![
        ("b".to_string(), Value::from(1)),
        ("a".to_string(), Value::from(2)),
        ("b".to_string(), Value::from(3)),
        ("c".to_string(), Value::from(4)),
        ("a".to_string(), Value::from(5)),
        ("b".to_string(), Value::from(6)),
    ];
    let map = Map::from_entries(entries);
    assert_eq!(Value::Object(map).to_string(), r#"{"b":6,"a":5,"c":4}"#);
    assert!(Map::from_entries(Vec::new()).is_empty());
}

#[test]
fn map_equality_ignores_order() {
    assert_eq!(
        ok(r#"{"a":1,"b":[{"x":1,"y":2}]}"#),
        ok(r#"{"b":[{"y":2,"x":1}],"a":1}"#)
    );
    assert_ne!(ok(r#"{"a":1,"b":2}"#), ok(r#"{"a":1,"b":3}"#));
    assert_ne!(ok(r#"{"a":1,"b":2}"#), ok(r#"{"a":1,"c":2}"#));
    assert_ne!(ok(r#"{"a":1}"#), ok(r#"{"a":1,"b":2}"#));
    // Arrays are ordered.
    assert_ne!(ok("[1,2]"), ok("[2,1]"));
}

#[test]
fn sorting_keys() {
    let mut value = ok(r#"{"b":1,"a":{"z":[{"y":1,"x":2}],"k":"v"},"B":0,"aa":0,"":0}"#);
    value.sort_all_keys();
    assert_eq!(
        value.to_string(),
        r#"{"":0,"B":0,"a":{"k":"v","z":[{"x":2,"y":1}]},"aa":0,"b":1}"#
    );
    let mut map = Map::new();
    map.insert("\u{e9}", 1);
    map.insert("z", 2);
    map.insert("a", 3);
    map.sort_keys();
    assert_eq!(map.keys().collect::<Vec<_>>(), ["a", "z", "\u{e9}"]);
}

#[test]
fn unknown_keys() {
    let value = ok(r#"{"query":"x","limit":3,"verbose":true}"#);
    let map = value.as_object().unwrap();
    assert_eq!(map.unknown_key(&["query", "limit"]), Some("verbose"));
    assert_eq!(
        map.unknown_key(&["query", "limit", "verbose", "extra"]),
        None
    );
    assert_eq!(map.unknown_key(&[]), Some("query"));
}

#[test]
fn builder() {
    let value = ObjectBuilder::new()
        .field("path", "a.rs")
        .field("lines", vec![1, 20])
        .field_opt("status", Some("A"))
        .field_opt("old_path", None::<String>)
        .field("lag_seconds", None::<u64>)
        .field_if(false, "cut", true)
        .field_if(true, "more", false)
        .field("path", "b.rs")
        .build();
    assert_eq!(
        value.to_string(),
        r#"{"path":"b.rs","lines":[1,20],"status":"A","lag_seconds":null,"more":false}"#
    );
    assert_eq!(ObjectBuilder::new().build().to_string(), "{}");
    assert_eq!(ObjectBuilder::new().field("a", 1).into_map().len(), 1);
}

#[test]
fn typed_fields() {
    let value = ok(r#"{"s":"x","b":true,"i":-3,"u":4,"f":1.5,"a":[1],"o":{"k":1},"n":null}"#);
    let map = value.as_object().unwrap();
    assert_eq!(map.req_str("s"), Ok("x"));
    assert_eq!(map.req_bool("b"), Ok(true));
    assert_eq!(map.req_i64("i"), Ok(-3));
    assert_eq!(map.req_i64("u"), Ok(4));
    assert_eq!(map.req_u64("u"), Ok(4));
    assert_eq!(map.req_f64("f"), Ok(1.5));
    assert_eq!(map.req_f64("i"), Ok(-3.0));
    assert_eq!(map.req_array("a").map(<[Value]>::len), Ok(1));
    assert_eq!(map.req_object("o").map(Map::len), Ok(1));
    assert_eq!(map.req("n"), Ok(&Value::Null));
    assert_eq!(map.opt_str("s"), Ok(Some("x")));
    assert_eq!(map.opt_str("missing"), Ok(None));
    assert_eq!(map.opt_str("n"), Ok(None));
    assert_eq!(map.opt_bool("n"), Ok(None));
    assert_eq!(map.opt_i64("missing"), Ok(None));
    assert_eq!(map.opt_u64("u"), Ok(Some(4)));
    assert_eq!(map.opt_f64("f"), Ok(Some(1.5)));
    assert!(map.opt_array("a").unwrap().is_some());
    assert!(map.opt_object("o").unwrap().is_some());
}

#[test]
fn typed_field_errors() {
    let value = ok(r#"{"s":"x","i":-3,"f":1.5,"n":null}"#);
    let map = value.as_object().unwrap();
    let missing = map.req_str("gone").unwrap_err();
    assert_eq!(
        missing,
        FieldError {
            field: "gone".to_string(),
            expected: "string",
            found: None
        }
    );
    assert_eq!(missing.to_string(), "missing field `gone`");
    let wrong = map.req_str("i").unwrap_err();
    assert_eq!(
        wrong.to_string(),
        "field `i`: expected string, found number"
    );
    assert_eq!(map.opt_bool("s").unwrap_err().found, Some("string"));
    assert_eq!(
        map.req_u64("i").unwrap_err().expected,
        "non-negative integer"
    );
    assert_eq!(map.req_i64("f").unwrap_err().expected, "integer");
    assert_eq!(
        map.req_str("n").unwrap_err().to_string(),
        "field `n`: expected string, found null"
    );
    assert_eq!(
        map.req("gone").unwrap_err().to_string(),
        "missing field `gone`"
    );
    assert!(
        map.req_array("s").is_err() && map.req_object("s").is_err() && map.req_bool("s").is_err()
    );
    assert!(map.req_f64("s").is_err());
}
