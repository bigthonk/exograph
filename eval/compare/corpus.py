#!/usr/bin/env python3
"""Fetches the eight public repositories as they were when a question set was made.

    python3 eval/compare/corpus.py <corpus dir> [--questions FILE] [--tags FILE] [--from PREFIX]

Each repository named in the set's `heads` (default sets/set2-questions.json) is fetched
over https, side by side: the recorded commit with its history, and the tags listed in
sets/set2-tags.json, each held to the object recorded there. Nothing else is asked for, so
no later commit, branch or tag is in the result, in whatever state upstream is by then: a
question such as "the most recent commit" is about the recorded head, and the invented
organisation is sampled from the tags too (orggen.py). A tag that has moved or gone is an
error. Then

    python3 eval/compare/check.py <corpus dir> <run dir>

recomputes every answer of the set from it. git runs without the user's or the system's
configuration and keeps no reflog, so the checkouts name neither who made them nor from
where; the origin is recorded as github.com. --from names another place than
https://github.com/ holding <owner>/<name>. Needs git and, without --from, the network.
No model. Standard library only.
"""
import argparse, concurrent.futures, json, os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
OWNERS = {"memchr": "BurntSushi", "aho-corasick": "BurntSushi", "click": "pallets", "pflag": "spf13", "cobra": "spf13",
          "ky": "sindresorhus", "gson": "google", "cJSON": "DaveGamble"}
GITHUB = "https://github.com/"


def git(where, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0")
    return subprocess.run(["git", "-C", where, "-c", "core.logAllRefUpdates=false", "-c", "advice.detachedHead=false"] + list(args),
                          check=True, capture_output=True, text=True, env=env).stdout


def fetch(corpus, name, head, tags, prefix=GITHUB):
    """The checkout of `name` at `head`, with `tags` ({name: object}) and nothing later."""
    path = os.path.join(corpus, name)
    source = "%s/%s" % (OWNERS[name], name)
    git(corpus, "init", "-q", "-b", "eval", "--template=", name)
    refs = ["refs/tags/%s:refs/tags/%s" % (t, t) for t in sorted(tags)]
    git(path, "fetch", "-q", "--no-tags", "--no-write-fetch-head", prefix + source, head + ":refs/heads/fetched", *refs)
    got = dict(line.split(" ") for line in git(path, "for-each-ref", "--format=%(refname:strip=2) %(objectname)", "refs/tags").splitlines())
    moved = sorted(t for t in tags if got.get(t) != tags[t])
    if moved:
        raise SystemExit("%s: not the tags the set was made with: %s" % (name, ", ".join(moved)))
    git(path, "checkout", "-q", "-B", "eval", head)
    git(path, "branch", "-q", "-D", "fetched")
    git(path, "remote", "add", "origin", GITHUB + source)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("corpus")
    ap.add_argument("--questions", default=os.path.join(HERE, "sets", "set2-questions.json"))
    ap.add_argument("--tags", default=os.path.join(HERE, "sets", "set2-tags.json"))
    ap.add_argument("--from", dest="prefix", default=GITHUB)
    a = ap.parse_args()
    with open(a.questions) as f:
        heads = json.load(f)["heads"]
    with open(a.tags) as f:
        tags = json.load(f)["tags"]
    unknown = sorted(n for n in heads if n not in OWNERS or n not in tags)
    if unknown:
        sys.exit("no address or no tags known for: " + ", ".join(unknown))
    os.makedirs(a.corpus, exist_ok=True)
    if os.listdir(a.corpus):
        sys.exit("%s is not empty" % a.corpus)
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        got = {n: pool.submit(fetch, a.corpus, n, h, tags[n], a.prefix) for n, h in heads.items()}
        for n in sorted(got):
            got[n].result()
            print("%-14s %s  %d tags" % (n, heads[n], len(tags[n])), flush=True)


if __name__ == "__main__":
    main()
