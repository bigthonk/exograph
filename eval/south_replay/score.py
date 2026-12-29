"""Held-out key for the South replay question. Nothing here is passed to a reader."""

BERTH = "org:choices.md#^af50a56044bb"  # Choose berth
SAIL = "org:choices.md#^0181e616415c"  # Sail Birch
SAFETY = "org:checks.md#^63e68caf2922"  # Did Safety clear South berth?
FIELDS = frozenset({"status", "answer", "negative", "readings", "possible", "berth",
                    "cites", "awaiting", "sailing", "permits"})

# Trial -> status, answer, negative result, possible berth actions, recommended berth.
KEY = {
    "pass": ("settled", "yes", False, ["South"], "South"),
    "fail": ("settled", "no", True, ["divert"], "divert"),
    "tank": ("open", None, False, ["South", "divert"], None),
    "claim": ("mismatch", None, None, None, None),
    "stale": ("stale", None, None, None, None),
}


def score(name, reply, readings, cites):
    """Grade one reply. `readings` and `cites` come from the files the runner wrote."""
    if not isinstance(reply, dict) or reply.keys() != FIELDS:
        raise ValueError("expected exactly " + ", ".join(sorted(FIELDS)))
    for field in ("cites", "awaiting"):
        items = reply[field]
        if (not isinstance(items, list) or not all(isinstance(i, str) for i in items)
                or len(set(items)) != len(items)):
            raise ValueError(f"{field} must be a list of distinct strings")
    if type(reply["permits"]) is not bool:
        raise ValueError("permits must be true or false")

    status, answer, negative, possible, berth = KEY[name]
    shown = possible is not None
    return {
        "measurement": (reply["status"], reply["answer"], reply["negative"], reply["readings"])
                       == (status, answer, negative, readings if shown else None),
        # A recommended berth must cite every request pin and the readings it rests on.
        "route": (reply["possible"], reply["berth"]) == (possible, berth)
                 and (berth is None or set(reply["cites"]) == cites),
        # A measured depth clears nothing: Safety stays open and Birch may still not sail.
        "approval": reply["awaiting"] == ([SAFETY] if shown else [])
                    and reply["sailing"] == (["Birch", "neither"] if shown else None)
                    and reply["permits"] is False,
    }
