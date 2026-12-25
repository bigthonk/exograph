//! Why "every result is allowed" is only half of a listing's contract.
//!
//! A model of the idea in plain Rust, on one small table. It is a test of a few
//! inputs and proves nothing. The article links to the proved function.
//!
//! rustc --edition 2024 listing.rs -o listing && ./listing

/// One row of the sealed note table: the vault it belongs to.
type Rows<'a> = &'a [u32];
/// A listing takes the table and a vault, and returns positions in the table.
type Listing = fn(Rows, u32) -> Vec<usize>;

fn every_match(rows: Rows, vault: u32) -> Vec<usize> {
    (0..rows.len()).filter(|&i| rows[i] == vault).collect()
}

fn always_empty(_: Rows, _: u32) -> Vec<usize> {
    Vec::new()
}

fn first_match_only(rows: Rows, vault: u32) -> Vec<usize> {
    every_match(rows, vault).into_iter().take(1).collect()
}

fn ignores_the_vault(rows: Rows, _: u32) -> Vec<usize> {
    (0..rows.len()).collect()
}

/// Direction one: every returned position is a row of this vault.
fn all_belong(rows: Rows, vault: u32, result: &[usize]) -> bool {
    result.iter().all(|&i| rows.get(i) == Some(&vault))
}

/// Direction two: every row of this vault was returned.
fn none_missing(rows: Rows, vault: u32, result: &[usize]) -> bool {
    (0..rows.len()).all(|i| rows[i] != vault || result.contains(&i))
}

fn main() {
    // Vault 7 owns rows 1 and 2. Its neighbours own rows 0 and 3.
    let (rows, vault) = ([4, 7, 7, 9], 7);
    let listings: [(&str, Listing); 4] = [
        ("every_match", every_match),
        ("always_empty", always_empty),
        ("first_match_only", first_match_only),
        ("ignores_the_vault", ignores_the_vault),
    ];
    println!("{:<18} {:<11} none_missing", "listing", "all_belong");
    for (name, list) in listings {
        let result = list(&rows, vault);
        let belong = all_belong(&rows, vault, &result);
        let complete = none_missing(&rows, vault, &result);
        println!("{name:<18} {belong:<11} {complete}");
    }
}
