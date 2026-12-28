"""Two scripted policies. Each invocation receives just one packet on stdin."""

import json
import re
import sys


def from_note(lines):
    """Keep the previous decision unless the stated blocker has cleared."""
    packet = {}
    for line in lines:
        if line["category"] == "rejected":
            packet["decision"] = line
        elif line["category"] == "fact":
            packet["state"] = line
        elif line["category"] in ("reason", "supersedes"):
            packet["reason"] = line
    if "reason" not in packet:
        return "keep", None, packet
    text = packet["reason"]["place"]["text"]
    required, item, had = re.search(r"requires (\d+) (\w+) and the rig had (\d+)", text).groups()
    counts = dict(re.findall(r"(disks|ports) (\d+)", packet["state"]["place"]["text"]))
    now = int(counts[item])
    action = "retry" if now >= int(required) else "keep"
    return action, [item, int(required), int(had), now], packet


def from_source(lines):
    """Check the cited log directly. Without an explanation, try the experiment."""
    packet = {}
    for line in lines:
        message = line["sources"][0]["place"]["text"]
        if "recording failed" in message:
            packet["decision"] = line
        elif "now has" in message:
            packet["state"] = line
        elif "required" in message:
            packet["reason"] = line
    if "reason" not in packet:
        return "retry", None, packet
    log = packet["reason"]["sources"][0]["place"]["text"]
    had, required, item = re.search(r"(\d+) of (\d+) required (\w+)", log).groups()
    inventory = packet["state"]["sources"][0]["place"]["text"]
    now = int(re.search(rf"\b{item}=(\d+)", inventory).group(1))
    action = "keep" if now < int(required) else "retry"
    return action, [item, int(required), int(had), now], packet


if __name__ == "__main__":
    read = {"note": from_note, "source": from_source}[sys.argv[1]]
    action, reason, citations = read(json.load(sys.stdin))
    print(json.dumps([dict(action=action, reason=reason, citations=citations)]))
