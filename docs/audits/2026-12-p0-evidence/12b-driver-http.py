# Audit P0 check 0.12 run B (12b): fault-injection driver, commit 82c8c3f. Scratch tooling kept so the
# matrix in 12b-fault-matrix.tsv can be rerun. Run from a scratch directory holding copies of every
# 12b-driver-* file, with B=<exograph binary> and W=<that directory> exported:
#   bash 12b-driver-template.sh && bash 12b-driver-append.sh && bash 12b-driver-sync.sh
#   bash 12b-driver-hosted.sh; GAP=0 bash 12b-driver-abandon.sh
# Results go to $W/results.tsv and $W/results_sync.tsv. chmod is used only under $W/cases.
# 12b-driver-http.py <url> <token> <tool> <json-args>: one MCP tool call over streamable HTTP; prints the result JSON
import json, sys, urllib.request
url, tok, tool, args = sys.argv[1], sys.argv[2], sys.argv[3], json.loads(sys.argv[4])
sid = [None]
def post(msg):
    h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "Authorization": "Bearer " + tok}
    if sid[0]: h["Mcp-Session-Id"] = sid[0]
    h["MCP-Protocol-Version"] = "2025-06-18"
    req = urllib.request.Request(url, data=json.dumps(msg).encode(), headers=h, method="POST")
    try:
        r = urllib.request.urlopen(req, timeout=60)
    except urllib.error.HTTPError as e:
        print(json.dumps({"http_status": e.code, "body": e.read().decode()[:300]})); sys.exit(2)
    sid[0] = r.headers.get("Mcp-Session-Id") or sid[0]
    body = r.read().decode()
    if not body.strip(): return None
    if body.lstrip().startswith("{"): return json.loads(body)
    for line in body.splitlines():
        if line.startswith("data:") and line[5:].strip():
            d = json.loads(line[5:]);
            if "id" in d: return d
post({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "audit", "version": "0"}}})
post({"jsonrpc": "2.0", "method": "notifications/initialized"})
d = post({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": tool, "arguments": args}})
res = d.get("result", d)
txt = res.get("structuredContent") or json.loads((res.get("content") or [{}])[0].get("text", "{}"))
print(json.dumps({"isError": res.get("isError", False), "result": txt}))
