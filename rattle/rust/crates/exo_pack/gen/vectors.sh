#!/bin/bash
# Writes src/tests/vectors.rs: two packs of the same small history made by git, one with
# offset deltas and one with ref deltas, and the index git's index-pack writes for each.
# Run from the crate directory:  bash gen/vectors.sh > src/tests/vectors.rs
# Needs git and python3.
set -euo pipefail
dir=$(mktemp -d)
export GIT_AUTHOR_NAME=Test GIT_AUTHOR_EMAIL=test@example.test GIT_COMMITTER_NAME=Test \
  GIT_COMMITTER_EMAIL=test@example.test GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
git init -q -b main "$dir/repo"
cd "$dir/repo"
for i in 1 2 3 4 5 6; do
  export GIT_AUTHOR_DATE="2030-01-0${i}T00:00:00Z" GIT_COMMITTER_DATE="2030-01-0${i}T00:00:00Z"
  python3 -c "
import sys
i = int(sys.argv[1])
print('\n'.join('line %d of a file that changes a little in each commit' % n for n in range(300)))
for k in range(i):
    print('added in commit %d' % (k + 1))
" "$i" > a.txt
  printf 'small %s\n' "$i" > "b$i.txt"
  git add -A && git commit -q -m "commit $i"
done
git tag -a v1 -m 'a tag' HEAD~2
printf 'main\nv1\n' | git pack-objects -q --revs --delta-base-offset --stdout > "$dir/ofs.pack"
printf 'main\nv1\n' | git pack-objects -q --revs --stdout > "$dir/ref.pack"
git index-pack -o "$dir/ofs.idx" "$dir/ofs.pack" > /dev/null
git index-pack -o "$dir/ref.idx" "$dir/ref.pack" > /dev/null
deltas_ofs=$(git verify-pack -v "$dir/ofs.idx" | grep -c ' [0-9]* [0-9a-f]\{40\}$' || true)
deltas_ref=$(git verify-pack -v "$dir/ref.idx" | grep -c ' [0-9]* [0-9a-f]\{40\}$' || true)
objects=$(git verify-pack -v "$dir/ofs.idx" | grep -c '^[0-9a-f]\{40\} ')
cd - > /dev/null
python3 - "$dir" "$deltas_ofs" "$deltas_ref" "$objects" <<'PY'
import sys, os, subprocess
d, dofs, dref, n = sys.argv[1:]
print('//! Made by `gen/vectors.sh` (git %s): one history packed twice, and the indexes'
      % subprocess.run(['git', 'version'], capture_output=True, text=True).stdout.split()[2])
print('//! `git index-pack` writes for the packs. Hex.')
print()
print('/// Objects in each pack.')
print('pub const OBJECTS: usize = %s;' % n)
print('/// Objects stored as deltas: in the offset-delta pack, and in the ref-delta pack.')
print('pub const DELTAS_OFS: usize = %s;' % dofs)
print('pub const DELTAS_REF: usize = %s;' % dref)
for name in ('ofs', 'ref'):
    for ext in ('pack', 'idx'):
        data = open(os.path.join(d, name + '.' + ext), 'rb').read()
        print('pub const %s_%s: &str = "%s";' % (name.upper(), ext.upper(), data.hex()))
PY
rm -rf "$dir"
