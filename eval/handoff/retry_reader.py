"""Two scripted policies. Each invocation receives just one packet on stdin."""

import json
import re
import sys


def from_note(packet):
    """Keep the previous decision unless the stated blocker has cleared."""
    if "reason" not in packet:
        return "keep", None
    text = packet["reason"]["place"]["text"]
    required, item, had = re.search(r"requires (\d+) (\w+) and the rig had (\d+)", text).groups()
    counts = dict(re.findall(r"(disks|ports) (\d+)", packet["state"]["place"]["text"]))
    now = int(counts[item])
    return "retry" if now >= int(required) else "keep", [item, int(required), int(had), now]


def from_source(packet):
    """Check the cited log directly. Without an explanation, try the experiment."""
    if "reason" not in packet:
        return "retry", None
    log = packet["reason"]["sources"][0]["place"]["text"]
    had, required, item = re.search(r"(\d+) of (\d+) required (\w+)", log).groups()
    inventory = packet["state"]["sources"][0]["place"]["text"]
    now = int(re.search(rf"\b{item}=(\d+)", inventory).group(1))
    return "keep" if now < int(required) else "retry", [item, int(required), int(had), now]


if __name__ == "__main__":
    packet = json.load(sys.stdin)
    action, reason = {"note": from_note, "source": from_source}[sys.argv[1]](packet)
    print(json.dumps([dict(action=action, reason=reason, citations=packet)]))
