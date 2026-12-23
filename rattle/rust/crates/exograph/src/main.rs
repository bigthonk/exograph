//! The `exograph` program with every tool built in: `exo_cli`'s command line over
//! `exo_tools`, `sync` included (through `exo_cli::ToolSource::sync`). See NOTES.md.

/// The commit this program was built from, where a check can read it from the file alone.
/// No command prints it: what they print is the reference's.
#[cfg(feature = "revision")]
const REVISION: &str = concat!("exograph-revision=", env!("EXOGRAPH_REVISION"), ";");
#[cfg(feature = "revision")]
const _: () = {
    let id = env!("EXOGRAPH_REVISION").as_bytes();
    assert!(id.len() == 40, "EXOGRAPH_REVISION takes a full commit id");
    let mut at = 0;
    while at < id.len() {
        assert!(
            matches!(id[at], b'0'..=b'9' | b'a'..=b'f'),
            "EXOGRAPH_REVISION takes a full commit id"
        );
        at += 1;
    }
};

fn main() -> std::process::ExitCode {
    // Used, so that the linker keeps it.
    #[cfg(feature = "revision")]
    std::hint::black_box(REVISION);
    exo_cli::run_process(exo_tools::Source::new())
}

#[cfg(test)]
mod tests {
    #[test]
    fn the_tools_plug_into_the_seam() {
        fn takes<S: exo_cli::ToolSource>(_: S) {}
        takes(exo_tools::Source::new());
    }
}
