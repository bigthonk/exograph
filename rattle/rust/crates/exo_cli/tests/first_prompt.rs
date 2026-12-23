//! The first prompt `init` prints is the README's. Cargo only: it reads a file outside
//! the crate.

use exo_cli::init::FIRST_PROMPT;

#[test]
fn the_readme_has_the_first_prompt_init_prints() {
    let readme = concat!(env!("CARGO_MANIFEST_DIR"), "/../../../../README.md");
    let readme = std::fs::read_to_string(readme).unwrap();
    let (_, section) = readme.split_once("### Your first prompt\n").unwrap();
    let quoted = section.lines().find(|line| line.starts_with("> ")).unwrap();
    assert_eq!(quoted, format!("> {FIRST_PROMPT}"));
}
