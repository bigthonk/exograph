# Audit P0 check 0.12 run B (12b): fault-injection driver, commit 82c8c3f. Scratch tooling kept so the
# matrix in 12b-fault-matrix.tsv can be rerun. Run from a scratch directory holding copies of every
# 12b-driver-* file, with B=<exograph binary> and W=<that directory> exported:
#   bash 12b-driver-template.sh && bash 12b-driver-append.sh && bash 12b-driver-sync.sh
#   bash 12b-driver-hosted.sh; GAP=0 bash 12b-driver-abandon.sh
# Results go to $W/results.tsv and $W/results_sync.tsv. chmod is used only under $W/cases.
set -e
. ./12b-driver-lib.sh
rm -rf "$W/tpl"; ./12b-driver-setup.sh "$W/tpl" >/dev/null; R="$W/tpl/root"
"$B" sync --root "$R" >/dev/null
call note_append "{\"note\":\"projects/p.md\",\"title\":\"P\",\"observations\":[$(obs 'alpha zebra one')]}" >/dev/null
"$B" sync --root "$R" --no-fetch >/dev/null
