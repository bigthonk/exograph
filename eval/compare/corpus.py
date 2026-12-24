#!/usr/bin/env python3
"""Fetches the eight public repositories as they were when a question set was made.

    python3 eval/compare/corpus.py <corpus dir> [--questions FILE] [--from PREFIX]

Clones each repository named in the set's `heads` (default sets/set2-questions.json) over
https, side by side, and puts it at the recorded commit. What came after that commit is
taken out, since a question such as "the most recent commit" is about the recorded head:
the remote-tracking branches, and every tag on a later commit. The invented organisation
depends on the tags too (orggen.py samples them), so without this step check.py fails on a
corpus fetched after the next release of any of the eight. Then

    python3 eval/compare/check.py <corpus dir> <run dir>

recomputes every answer of the set from it. --from names another place than
https://github.com/ holding <owner>/<name>; the origin is recorded as github.com in any
case. Needs git and, without --from, the network. No model. Standard library only.
"""
import argparse, concurrent.futures, json, os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
OWNERS = {"memchr": "BurntSushi", "aho-corasick": "BurntSushi", "click": "pallets", "pflag": "spf13", "cobra": "spf13",
          "ky": "sindresorhus", "gson": "google", "cJSON": "DaveGamble"}
GITHUB = "https://github.com/"


def git(where, *args):
    return subprocess.run(["git", "-C", where] + list(args), check=True, capture_output=True, text=True).stdout


def fetch(corpus, name, head, prefix=GITHUB):
    """The checkout of `name` at `head`, with nothing later in it."""
    path = os.path.join(corpus, name)
    source = "%s/%s" % (OWNERS[name], name)
    git(corpus, "clone", "-q", "--no-checkout", prefix + source, name)
    git(path, "checkout", "-q", "-B", "eval", head)
    for ref in git(path, "for-each-ref", "--format=%(refname)", "refs/remotes", "refs/heads").split():
        if ref != "refs/heads/eval":
            git(path, "update-ref", "--no-deref", "-d", ref)
    later = [t for t in git(path, "tag", "--contains", head).split() if git(path, "rev-parse", t + "^{commit}").strip() != head]
    for tag in later:
        git(path, "tag", "-d", tag)
    git(path, "remote", "set-url", "origin", GITHUB + source)
    return later


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("corpus")
    ap.add_argument("--questions", default=os.path.join(HERE, "sets", "set2-questions.json"))
    ap.add_argument("--from", dest="prefix", default=GITHUB)
    a = ap.parse_args()
    with open(a.questions) as f:
        heads = json.load(f)["heads"]
    unknown = sorted(set(heads) - set(OWNERS))
    if unknown:
        sys.exit("no address known for: " + ", ".join(unknown))
    os.makedirs(a.corpus, exist_ok=True)
    if os.listdir(a.corpus):
        sys.exit("%s is not empty" % a.corpus)
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        got = {n: pool.submit(fetch, a.corpus, n, h, a.prefix) for n, h in heads.items()}
        for n in sorted(got):
            later = got[n].result()
            print("%-14s %s%s" % (n, heads[n], "  without the later tags " + ", ".join(later) if later else ""), flush=True)


if __name__ == "__main__":
    main()
