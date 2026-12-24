//! The table that every implementation of "the words notes are searched for" is held to
//! (contract 3.1): this one, the marks of the web UI, and the example client in Python.
//! The native twin is compared with this one in its own tests.

use exo_json::Value;
use exo_text::plan::sentence_words;

#[test]
fn the_words_of_a_question_are_those_of_the_shared_table() {
    let path = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../../../../fixtures/note-words.json"
    );
    let table = exo_json::parse(&std::fs::read_to_string(path).unwrap()).unwrap();
    let rows = table.as_array().unwrap();
    assert!(rows.len() > 10);
    for row in rows {
        let query = row.pointer("/0").and_then(Value::as_str).unwrap();
        let words: Vec<&str> = row
            .pointer("/1")
            .and_then(Value::as_array)
            .unwrap()
            .iter()
            .map(|word| word.as_str().unwrap())
            .collect();
        assert_eq!(sentence_words(query), words, "{query:?}");
    }
}
