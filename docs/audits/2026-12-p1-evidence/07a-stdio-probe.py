# Audit P1 07a: one exograph serve (stdio) process per case; prints wall seconds, the child's CPU
# seconds, the answer size and its start. Usage: python3 -I 07a-stdio-probe.py <exograph binary> <root> <cases.py>,
# where cases.py defines cases = [(label, tool, arguments), ...].
import json, subprocess, sys, time, resource
# usage: stdio_multi.py BIN ROOT CASES.py ; CASES.py defines list `cases` of (label, tool, args)
b, root, casefile = sys.argv[1:4]
ns = {}
exec(open(casefile).read(), ns)
cases = ns["cases"]
prev_cpu = 0.0
for label, tool, args in cases:
    p = subprocess.Popen([b, "serve", "--root", root, "--as", "person:alex"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    def send(m):
        p.stdin.write((json.dumps(m, separators=(",", ":")) + "\n").encode()); p.stdin.flush()
    def recv():
        while True:
            line = p.stdout.readline()
            if not line: return None
            m = json.loads(line)
            if "id" in m: return m
    send({"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"probe","version":"0"}}})
    recv()
    send({"jsonrpc":"2.0","method":"notifications/initialized"})
    body = json.dumps(args, separators=(",", ":"))
    t = time.time()
    send({"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":tool,"arguments":args}})
    r = recv()
    dt = time.time() - t
    p.stdin.close(); p.wait()
    ru = resource.getrusage(resource.RUSAGE_CHILDREN)
    cpu = ru.ru_utime + ru.ru_stime - prev_cpu; prev_cpu = ru.ru_utime + ru.ru_stime
    res = (r or {}).get("result", {})
    sc = res.get("structuredContent")
    txt = json.dumps(sc, separators=(",", ":")) if sc is not None else ""
    summary = ""
    try:
        t0 = res["content"][0]["text"]; summary = t0[:160].replace("\n", " ")
    except Exception:
        summary = json.dumps(r)[:160]
    print(f"{label}\t{tool}\targs_bytes={len(body)}\tsecs={dt:.2f}\tcpu={cpu:.2f}\tmaxrss_all={ru.ru_maxrss}\tstructured_bytes={len(txt)}\tisError={res.get('isError')}\t{summary}", flush=True)
