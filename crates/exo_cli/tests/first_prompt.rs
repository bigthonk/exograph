//! The short launch example printed by init belongs to the compatibility
//! fixtures. The website and README check their own handoff in site.rs.
use exo_cli::init::FIRST_PROMPT;

#[test]
fn init_uses_the_recorded_first_prompt() {
    let path = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../../fixtures/compat/init.json"
    );
    let fixture = std::fs::read_to_string(path).unwrap();
    let prompts: Vec<_> = fixture
        .lines()
        .map(str::trim)
        .filter(|line| line.contains("Remember in Exograph: "))
        .collect();
    assert!(!prompts.is_empty());
    let expected = format!("\"  {FIRST_PROMPT}\",");
    for prompt in prompts {
        assert_eq!(prompt, expected);
    }
}
