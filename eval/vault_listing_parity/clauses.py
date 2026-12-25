"""What is proved of a vault listing, and what of it the Cargo binary shows.

The proof is about the native `Gate::notes` (rattle/rt/crates/exo_notes_gate). The Cargo
binary is built from another implementation, rattle/rust, which has no proof. So each
clause below says what is proved of the first, which public operation of the second
shows the same property on an example, and what no public operation shows.

`check_sources` looks for each quoted text in the checkout. When one of them has changed, the
run stops until this file is read again. Nothing else is compared: not the definitions
these use in turn, and no proof body.
"""

from dataclasses import dataclass

GATE = "rattle/rt/crates/exo_notes_gate"
INVENTORY = "rattle/assurance/README.md"

# (file, text that must stand there exactly once)
QUOTED = (
    (INVENTORY, """closed #429. It proves that `Gate::notes` lists every matching row for a
single admitted vault in the sealed snapshot. Search completeness remains separate."""),
    ("rattle/assurance/report.py",
     "Assumes the caller supplied the right snapshot and reach. Authentication is outside this claim."),
    (f"{GATE}/src/gate.rt", """\
    /// The notes of a vault, in id order (path order: the index is sealed).
    pub fn notes(&self, vault: VVault) -> Vec<VNote>
        ensures { specs.all (λ x. specs.NoteOf self.now x.id vault.v) result }
        ensures complete {
            specs.Visible self.now vault.v →
            result ≡ specs.notes_from vault.v 0 (specs.parts self.now).notes
        }
        ensures member {
            (id : ℕ) → specs.NoteOf self.now id vault.v → specs.In result (record { id = id })
        }
    {
"""),
    (f"{GATE}/specs/Lib.antt", """\
abbrev pub all : {A : Type 0} → (A → Type 0) → List A → Type 0
all _ [] = ⊤
all f (x ∷ xs) = f x × all f xs
"""),
    (f"{GATE}/specs/Lib.antt", """\
abbrev pub admits : List VaultId → List ℕ → Bool
admits [] _ = false
admits (v ∷ vs) text = eq_bytes (vault_text v) text || admits vs text
"""),
    (f"{GATE}/specs/Lib.antt", """\
abbrev pub Visible : Gate → ℕ → Type 0
Visible g v = (r : VaultRow) × HasAt (parts g).vaults v r × (admits g.read (string (parts g) r.name) ≡ true)
"""),
    (f"{GATE}/specs/Lib.antt", """\
abbrev pub In : {A : Type 0} → List A → A → Type 0
In xs x = (i : ℕ) × HasAt xs i x
"""),
    (f"{GATE}/specs/Lib.antt", """\
abbrev pub NoteOf : Gate → ℕ → ℕ → Type 0
NoteOf g id v = (r : NoteRow) × HasAt (parts g).notes id r × (r.vault ≡ v) × Visible g v
"""),
    (f"{GATE}/specs/Lib.antt", """\
abbrev pub notes_from : ℕ → ℕ → List NoteRow → List types.gate-VNote
notes_from _ _ [] = []
notes_from v i (r ∷ rs) =
    cond (eqb r.vault v) [ record { id = i } ] [] ++ notes_from v (i + 1) rs
"""),
    (f"{GATE}/proofs/Invariants.antt", "abbrev pub gate-impl-Gate-notes {𝓁} : gate-impl-Gate-notes-given {𝓁, _}"),
    (f"{GATE}/proofs/Facts.antt", "pub notes-member : (v start : ℕ) (rows : List NoteRow) (j : ℕ) (r : NoteRow)"),
    (f"{GATE}/proofs/Lib.antt",
     "pub gate-impl-Gate-notes-returns-clause-member {𝓁} : needs.gate-impl-Gate-notes-returns-clause-member-goal {𝓁}"),
)

OPERATIONS = {
    "listing": "`GET /api/graph?vault=V`, every page",
    "overview": "the counts of `GET /api/graph`",
    "search": "`search` with no vault named, every page",
}


@dataclass(frozen=True)
class Clause:
    id: str
    proved: str  # of the native Gate::notes
    shown_by: tuple  # of OPERATIONS, of the Cargo binary. Empty: nothing public shows it
    gap: str
    # Whether an empty listing is an example of it. Of the other clauses it is a trivial one.
    empty: bool = False

    @property
    def operation(self):
        return "; ".join(OPERATIONS[o] for o in self.shown_by) or "none"


CLAUSES = (
    Clause("unnamed: `HasAt … notes id r`",
           "Every returned id is a row of the snapshot's note table",
           ("listing", "search"),
           "The fixture's files stand for the rows. That the table holds what the files say "
           "is outside the proof"),
    Clause("unnamed: `r.vault ≡ v`",
           "That row belongs to the vault asked for",
           ("listing", "search"),
           "`search` names no vault, so it shows only a row of a vault that is not the "
           "caller's, and not whether this clause or the next let it out"),
    Clause("unnamed: `Visible g v`",
           "If a row is returned, the read list admits the vault asked for. An empty result says "
           "nothing of the vault",
           ("listing", "search"),
           "Only `search` can show it, and it adds matching and ranking of its own. "
           "`GET /api/graph` refuses the vault's name with `404` before it asks the gate. In "
           "`rattle/rust` the gate decides when it gives the handle, not again in `notes`"),
    Clause("`complete`: which rows",
           "For an admitted vault, the result is exactly the rows of that vault, each once",
           ("listing", "overview", "search"),
           "The route splits, groups and pages the list. No clause covers that code", empty=True),
    Clause("`complete`: their order",
           "For an admitted vault, the rows are in table order", ("listing", "search"),
           "The clause is about one vault. That table order is path order comes from sealing. "
           "`GET /api/graph` does not show the order between two folders of a page, or between "
           "a source and a derived note. `search` shows it on this fixture only: every hit has "
           "the same score, and such hits keep the order of the scan"),
    Clause("`member`",
           "Every row of an admitted vault is somewhere in the result",
           ("listing", "search"),
           "Follows from `complete`; the same examples show both"),
    Clause("ids",
           "The clauses speak of row ids", (),
           "**Not observable.** No answer carries a row id. A note is known by vault, path "
           "and title"),
    Clause("a handle the gate does not admit",
           "By the unnamed clause, the result is then empty", (),
           "**Not observable.** No public operation passes a vault handle to a gate that did "
           "not make it"),
)

ASSUMPTIONS = (
    ("The snapshot is the right one: a sealed index of the vault's files",
     "Files to answer, on these roots only"),
    ("The read list is the caller's reach. Credentials, identities and teams are outside",
     "Readers written by hand from contract 7.3, for these callers only"),
    ("The caller has a handle for the vault. That `Gate::vault` gives one for every admitted "
     "vault is not proved",
     "Every readable vault was asked for by name, and `search` walks them all"),
    ("Rattle, AnTT and the target model are right",
     "Nothing"),
    ("The code that runs is the native `Gate::notes`. **It is not, in a Cargo binary**: "
     "`rattle/rust` finds a vault's rows by offsets and has no proof",
     "This run, and the native crate's differential tests"),
)

# The proved build and tests of the native gate, run for this evaluation. `sources` is
# git's id of rattle/rt/crates, so a later checkout can tell whether it holds the same.
PROOF = {
    "exograph": "188423be6488a0b1f36d14a17a066e4c5f6a0908",
    "sources": "452f55c32028c1b8bf26c1176efd7e94cb5fbd6b",
    "rattle": "3237c1496bb7566637d2bacf51c67d8c984d4e56",
    "targets": (f"//{GATE.removeprefix('rattle/')}:exo_notes_gate_rt",
                f"//{GATE.removeprefix('rattle/')}:exo_notes_gate_rt_test"),
}


def check_sources(repo):
    """Every quoted text that no longer stands in the checkout exactly once."""
    problems = []
    for name, text in QUOTED:
        found = (repo / name).read_text(encoding="utf-8").count(text)
        if found != 1:
            problems.append(f"{name}: found {found} times: {text.strip().splitlines()[0]}")
    return problems
