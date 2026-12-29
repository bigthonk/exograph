"""Scripted reader. Only the packet on stdin is available to this policy."""
import json
import sys


def propose(packet, always_retry):
    records = packet["records"]
    run = max(key for key in records if key.endswith("r"))
    prior = records[run]
    current = packet["day"] + "p"
    if current not in records and not always_retry:
        return dict(action="unknown", run=None, premise=None, probe_mib=None)
    retry = always_retry or records[current]["limit_mib"] != prior["limit_mib"]
    return dict(action="retest" if retry else "reuse", run=run,
                premise=current if current in records else None,
                probe_mib=prior["payload_mib"] if retry else None)


if __name__ == "__main__":
    print(json.dumps([propose(json.load(sys.stdin), "--always-retry" in sys.argv)]))
