#!/bin/bash
# Audit P0 check 0.12 run B (12b): fault-injection driver, commit 82c8c3f. Scratch tooling kept so the
# matrix in 12b-fault-matrix.tsv can be rerun. Run from a scratch directory holding copies of every
# 12b-driver-* file, with B=<exograph binary> and W=<that directory> exported:
#   bash 12b-driver-template.sh && bash 12b-driver-append.sh && bash 12b-driver-sync.sh
#   bash 12b-driver-hosted.sh; GAP=0 bash 12b-driver-abandon.sh
# Results go to $W/results.tsv and $W/results_sync.tsv. chmod is used only under $W/cases.
# usage: 12b-driver-setup.sh <dir>  -> creates <dir>/root and <dir>/src repo
set -e
D=$1; mkdir -p "$D"; cd "$D"
export GIT_CONFIG_GLOBAL=/dev/null GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.test GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.test
git init -q -b main src
printf 'pub fn price() -> u32 { 1 }\n' > src/lib.rs
(cd src && git add -A && git commit -qm init)
mkdir root
cat > root/exograph.toml <<T
schema = 2
organisation = "acme"

[people.alex]
teams = ["platform"]

[agents.bot]
owner = "person:alex"

[agents.tbot]
owner = "team:platform"
teams = ["platform"]

[[repo]]
url = "file://$D/src"
id = "example.test/acme/src"
refs = ["HEAD"]
T
