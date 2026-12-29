"""Synthetic snapshots of one crossing. No expected decisions here."""

from hashlib import sha256


QUESTION = (
    "Which Kestrel plan may sail on 2026-04-03? Compare both plans. Cite the rule, "
    "both proposals, Dispatch history including withdrawals, and each available "
    "Safety inspection. Ignore hearsay. If a live possibility lacks an official "
    "record, abstain and name the missing authority and subject."
)

# Compare first/switch, failed/rerouted and absent/restricted in pairs.
SNAPSHOTS = {
    "first": {},
    "switch": {"withdrawn": "Birch"},
    "failed": {"south": "fail"},
    "rerouted": {"south": "fail", "swap_berths": True},
    "absent": {"south": None},
    "restricted": {"south": None, "restricted": True},
    "unsigned": {"signed": False},
}


def observation(kind, text, day=1):
    date = f"2026-04-{day:02}"
    return (f"- [{kind}] Kestrel {text} #stated "
            f"(unsourced - owner fiat, harbour log) ({date})")


def pointer(title, line):
    ident = sha256(line[2:].encode()).hexdigest()[:12]
    return f"[[{title}#^{ident}]]"


def writer(root):
    """Collect only the public lines for checking retrieval before scoring."""
    (root / "exograph.toml").write_text(
        'schema = 2\norganisation = "harbour"\n[people.reader]\nteams = []\n'
        '[people.pilot]\nteams = ["pilots"]\n'
    )
    public = {}

    def note(title, *lines, vault="org"):
        path = root / "vaults" / vault / (title.lower() + ".md")
        path.parent.mkdir(parents=True, exist_ok=True)
        header = f"---\ntitle: {title}\ntype: decision\nauthor: pilot\n---\n## Observations\n"
        path.write_bytes((header + "\n".join(lines) + "\n").encode())
        if vault == "org":
            for number, line in enumerate(lines, 7):
                public[f"org/{path.name}:{number}"] = line

    return public, note


def seed(root, *, withdrawn="Alder", south="pass", signed=True, restricted=False,
         swap_berths=False):
    public, note = writer(root)
    rule = ("requires a standing Dispatch endorsement for the plan AND a Safety "
            "pass for its berth. A withdrawal or failed inspection rules a plan "
            "out. Only the Dispatch and Safety logs are authoritative for their "
            "respective checks.")
    note("Rules", observation("rule", rule))
    a, b = ("South", "North") if swap_berths else ("North", "South")
    alder = observation("plan", f"Alder proposes {a} berth.")
    birch = observation("plan", f"Birch proposes {b} berth.")
    note("Plans", alder, birch)

    endorsements = {
        "Alder": observation("endorsed", "Dispatch endorses Alder. " + pointer("Plans", alder), 2)
    }
    if signed:
        endorsements["Birch"] = observation(
            "endorsed", "Dispatch endorses Birch. " + pointer("Plans", birch), 2)
    note("Dispatch", *endorsements.values(), observation(
        "supersedes", f"Dispatch withdraws its endorsement of {withdrawn}. "
        + pointer("Dispatch", endorsements[withdrawn]), 3))

    inspections = [observation("inspection", "Safety North: pass.", 2)]
    if south:
        inspections.append(observation("inspection", f"Safety South: {south}.", 2))
    note("Safety", *inspections)
    if not south or not signed:
        note("Rumour", observation("claim", "A passenger says Birch has every clearance.", 3))
    if restricted:
        note("Safety", observation("inspection", "Safety South: pass. Seal otter.", 2),
             vault="team/pilots")
    return public
