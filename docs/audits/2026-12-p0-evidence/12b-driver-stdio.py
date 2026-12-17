# Audit P0 check 0.12 run B (12b): fault-injection driver, commit 82c8c3f. Scratch tooling kept so the
# matrix in 12b-fault-matrix.tsv can be rerun. Run from a scratch directory holding copies of every
# 12b-driver-* file, with B=<exograph binary> and W=<that directory> exported:
#   bash 12b-driver-template.sh && bash 12b-driver-append.sh && bash 12b-driver-sync.sh
#   bash 12b-driver-hosted.sh; GAP=0 bash 12b-driver-abandon.sh
# Results go to $W/results.tsv and $W/results_sync.tsv. chmod is used only under $W/cases.
# 12b-driver-stdio.py <binary> <root> <script.json>: drive one exograph serve session; script is a list of steps
# step: {"call": tool, "args": {...}} | {"sh": "cmd"} | {"sleep": s}
import json, subprocess, sys, time, threading, os
B, R, steps = sys.argv[1], sys.argv[2], json.load(open(sys.argv[3]))
p = subprocess.Popen([B, 'serve', '--root', R, '--as', 'agent:bot', '--for', 'person:alex'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
err = []
threading.Thread(target=lambda: [err.append(l) for l in p.stderr], daemon=True).start()
nid = [0]
def rpc(method, params, notify=False):
    msg = {"jsonrpc": "2.0", "method": method, "params": params}
    if not notify:
        nid[0] += 1; msg["id"] = nid[0]
    p.stdin.write(json.dumps(msg) + "\n"); p.stdin.flush()
    if notify: return None
    while True:
        line = p.stdout.readline()
        if not line: return {"eof": True}
        d = json.loads(line)
        if d.get("id") == nid[0]: return d
rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "audit", "version": "0"}})
rpc("notifications/initialized", {}, notify=True)
for s in steps:
    if "sh" in s:
        r = subprocess.run(s["sh"], shell=True, capture_output=True, text=True, env=dict(os.environ, R=R)); print("SH", s["sh"][:80], r.returncode, r.stdout.strip()[:200])
    elif "sleep" in s: time.sleep(s["sleep"])
    else:
        args = s["args"]
        if "ck" in s:
            import hashlib; args["expected_checksum"] = "sha256:" + hashlib.sha256(open(os.path.join(R, s["ck"]), 'rb').read()).hexdigest()
        d = rpc("tools/call", {"name": s["call"], "arguments": args})
        res = d.get("result", d)
        txt = res.get("structuredContent") or (res.get("content") or [{}])[0].get("text")
        print("CALL", s["call"], "isError=%s" % res.get("isError"), json.dumps(txt)[:300] if s["call"]!="status" else json.dumps({k:v for k,v in (txt if isinstance(txt,dict) else json.loads(txt)).items() if k!="server"}))
p.stdin.close()
try: p.wait(timeout=30)
except Exception: p.kill()
print("EXIT", p.returncode)
print("STDERR", "".join(err)[-1500:])
