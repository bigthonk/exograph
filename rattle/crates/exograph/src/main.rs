//! The `exograph` program with every tool built in: `exo_cli`'s command line over
//! `exo_tools`, `sync` included (through `exo_cli::ToolSource::sync`). See NOTES.md.

fn main() -> std::process::ExitCode {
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
