# Audit P0 check 0.12 run B (12b): fault-injection driver, commit 82c8c3f. Scratch tooling kept so the
# matrix in 12b-fault-matrix.tsv can be rerun. Run from a scratch directory holding copies of every
# 12b-driver-* file, with B=<exograph binary> and W=<that directory> exported:
#   bash 12b-driver-template.sh && bash 12b-driver-append.sh && bash 12b-driver-sync.sh
#   bash 12b-driver-hosted.sh; GAP=0 bash 12b-driver-abandon.sh
# Results go to $W/results.tsv and $W/results_sync.tsv. chmod is used only under $W/cases.
# shared helpers; source with B and W set
export GIT_CONFIG_GLOBAL=/dev/null GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.test GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.test
obs() { printf '{"category":"fact","text":"%s","provenance":"stated","unsourced":"agent"}' "$1"; }
call() { "$B" call --root "$R" --as agent:bot --for person:alex "$@"; }
callself() { "$B" call --root "$R" --as agent:bot "$@"; }
manifest() { (cd "$1" && find . -type f -not -path './mirrors/*/objects/*' | sort | while read -r f; do printf '%s\t%s\t%s\n' "$f" "$(stat -f %z "$f")" "$(shasum -a 256 "$f" | cut -c1-16)"; done); }
fresh() { # fresh <case>: copy template into case dir, set R and S
  C="$W/cases/${1//\//__}"; chmod -R u+w "$C" 2>/dev/null; rm -rf "$C"; mkdir -p "$W/cases"; cp -R "$W/tpl" "$C"
  sed -i '' "s#file://.*/src\"#file://$C/src\"#" "$C/root/exograph.toml"
  R="$C/root"; S="$C/src"
}
cks() { shasum -a 256 "$1" | awk '{print "sha256:"$1}'; }
