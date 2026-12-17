# Audit P0 check 0.12 run B (12b): fault-injection driver, commit 82c8c3f. Scratch tooling kept so the
# matrix in 12b-fault-matrix.tsv can be rerun. Run from a scratch directory holding copies of every
# 12b-driver-* file, with B=<exograph binary> and W=<that directory> exported:
#   bash 12b-driver-template.sh && bash 12b-driver-append.sh && bash 12b-driver-sync.sh
#   bash 12b-driver-hosted.sh; GAP=0 bash 12b-driver-abandon.sh
# Results go to $W/results.tsv and $W/results_sync.tsv. chmod is used only under $W/cases.
# 12b-driver-check.py <root>: cross-check notes, write logs and author records of every vault
import json, os, sys, re, glob
root = sys.argv[1]; probs = []
for vdir in glob.glob(os.path.join(root, 'vaults/*/*')) + glob.glob(os.path.join(root, 'vaults/org')):
    if not os.path.isdir(vdir) or vdir.endswith('/org') is False and os.path.basename(os.path.dirname(vdir)) not in ('person','team','agent'):
        continue
    vid = os.path.relpath(vdir, os.path.join(root, 'vaults'))
    logged = []
    for f in glob.glob(os.path.join(vdir, '.exograph/writes/*/*.jsonl')):
        for n, raw in enumerate(open(f, encoding='utf-8', errors='replace').read().split('\n')):
            if not raw.strip(): continue
            try: e = json.loads(raw)
            except Exception: probs.append(f'{vid}: unparsable log line {os.path.basename(f)}:{n+1}'); continue
            logged.append(e)
    authors = {os.path.basename(a)[:-3] for a in glob.glob(os.path.join(vdir, '.exograph/authors/*.md'))}
    lines_in_logs = set()
    for e in logged:
        note = os.path.join(vdir, e.get('note',''))
        body = open(note, encoding='utf-8').read() if os.path.isfile(note) else ''
        for l in e.get('lines', []):
            lines_in_logs.add((e.get('note'), l))
            if l not in body: probs.append(f'{vid}: log {e.get("id")} line missing from {e.get("note")}')
        if e.get('author') not in authors: probs.append(f'{vid}: log {e.get("id")} author {e.get("author")} has no record')
    for note in glob.glob(os.path.join(vdir, '**/*.md'), recursive=True):
        rel = os.path.relpath(note, vdir)
        if rel.startswith('.exograph'): continue
        for l in open(note, encoding='utf-8', errors='replace').read().split('\n'):
            m = re.search(r'\(by:[^@)]*@([0-9a-f]{8})', l)
            if m and (rel, l) not in lines_in_logs: probs.append(f'{vid}: line in {rel} has no log entry: {l[:60]}')
            if m and m.group(1) not in authors: probs.append(f'{vid}: line in {rel} author {m.group(1)} has no record')
print('consistent' if not probs else 'INCONSISTENT: ' + ' | '.join(probs))
