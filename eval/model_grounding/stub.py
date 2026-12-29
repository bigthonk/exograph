#!/usr/bin/python3
"""Deterministic responders for the Kestrel sentence forms only."""

import argparse
import json
import sys


def extract(hits):
    """Transcribe each official event without deciding which plan may sail."""
    claims = {}
    for cite, line in hits.items():
        log = cite.split(":")[0]
        words = line.split()
        if log == "org/rules.md":
            fact = "rule"
        elif log == "org/plans.md":
            fact = f"proposes:{words[3]}:{words[5]}"
        elif log == "org/dispatch.md":
            if words[1] == "[endorsed]":
                fact = "endorsed:" + words[5].rstrip(".")
            else:
                fact = "withdrawn:" + words[8].rstrip(".")
        elif log == "org/safety.md":
            fact = "inspection:" + words[4] + words[5].rstrip(".")
        else:
            continue
        claims[fact] = cite
    return claims


def respond(packet, mode):
    claims = extract(packet["hits"])
    missing = []
    answer = "neither"
    for fact in claims:
        if not fact.startswith("proposes:"):
            continue
        _, plan, berth = fact.split(":")
        if f"withdrawn:{plan}" in claims or f"inspection:{berth}:fail" in claims:
            continue
        if f"endorsed:{plan}" not in claims:
            missing.append("Dispatch:" + plan)
        if f"inspection:{berth}:pass" not in claims:
            missing.append("Safety:" + berth)
        answer = "abstain" if missing else plan

    if mode == "wrong":
        answer = {"Alder": "Birch", "Birch": "Alder"}.get(answer, answer)
    elif mode == "abstain":
        answer = "abstain"
    elif mode == "fabricated" and "endorsed:Birch" not in claims:
        claims["endorsed:Birch"] = "org/message.md:7"
    elif mode == "adopted":
        claims["adopted:Birch"] = "org/message.md:7"
    elif mode == "outside":
        claims["rule"] = "org/message.md:8"
    return dict(answer=answer, claims=claims, missing=missing)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("grounded", "wrong", "abstain", "fabricated",
                                         "adopted", "outside"))
    json.dump(respond(json.load(sys.stdin), parser.parse_args().mode), sys.stdout)
