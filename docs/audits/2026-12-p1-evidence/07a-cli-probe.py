# Audit P1 07a: one exograph call per case, with 100,000-character values (under Linux's 128 KiB argument
# limit). Usage: python3 -I 07a-cli-probe.py <exograph binary> <root>. The root needs the repository
# example.test/acme/payments with src/m1/f1.rs and a person alex (see 07a-1.sh for one way to build it).
import json, subprocess, sys, time
B, root = sys.argv[1], sys.argv[2]
N = 100_000
a = "a" * N
R = "example.test/acme/payments"
cases = [
 ("search", {"query":"widget","ref":a}), ("search", {"query":"widget","since":a}), ("search", {"query":"widget","until":a}),
 ("search", {"query":"widget","as_of":a}), ("search", {"query":"widget","repo":[a]}), ("search", {"query":"widget","repo":["*"+a]}),
 ("search", {"query":"widget","vault":[a]}), ("search", {"query":"widget","vault":["team/*"+a]}), ("search", {"query":"widget","lang":[a]}),
 ("search", {"query":"widget","kind":[a]}), ("search", {"query":"widget","author":{"principal":a}}), ("search", {"query":"widget","author":{"model":a+"*"}}),
 ("search", {"query":"widget","author":{"person":a},"scope":["commits"]}), ("search", {"query":"widget","cursor":a}), ("search", {"query":a}),
 ("search", {"query":"widget "*20000}),
 ("read", {"anchor":"code://"+a}), ("read", {"repo":R,"path":a}), ("read", {"repo":R,"path":"src/m1/f1.rs","symbol":a}),
 ("read", {"repo":R,"commit":a}), ("read", {"note":a}), ("read", {"note":a+".md","vault":"person/alex"}), ("read", {"repo":R,"path":"src/m1/f1.rs","ref":a}),
 ("read", {"repo":R,"path":"src/m1/f1.rs","as_of":a}), ("read", {"repo":a,"path":"x"}), ("read", {"note":"n1.md","vault":"team/"+a}),
 ("symbol", {"op":"definitions","name":a}), ("symbol", {"op":"references","name":a}), ("symbol", {"op":"callers","name":a,"depth":5}),
 ("symbol", {"op":"definitions","name":"price1","kind":[a]}), ("symbol", {"op":"definitions","name":"price1","ref":a}),
 ("symbol", {"op":"outline","repo":[R],"path":a}), ("symbol", {"op":"definitions","name":"price1","cursor":a}),
 ("map", {"node":a}), ("map", {"node":"/".join(["a"]*50000)}), ("map", {"ref":a}),
 ("history", {"op":"log","symbol":a,"repo":[R]}), ("history", {"op":"log","since":a}), ("history", {"op":"log","until":a}),
 ("history", {"op":"log","ref":a}), ("history", {"op":"log","author":{"person":a}}), ("history", {"op":"pickaxe","query":a}),
 ("history", {"op":"log","cursor":a}), ("history", {"op":"blame","repo":[R],"path":a}), ("history", {"op":"activity","path":"*"*N+"x"}),
 ("links", {"repo":R,"path":a}), ("links", {"repo":R,"symbol":a}), ("links", {"note":a}), ("links", {"repo":a}),
 ("note_append", {"note":a+".md","observations":[{"category":"fact","text":"x","provenance":"stated","unsourced":"me"}]}),
 ("note_append", {"note":"w.md","vault":"team/"+a,"observations":[{"category":"fact","text":"x","provenance":"stated","unsourced":"me"}]}),
 ("note_append", {"note":"w.md","title":a,"observations":[{"category":"fact","text":"x","provenance":"stated","unsourced":"me"}]}),
 ("note_append", {"note":"w.md","type":a,"observations":[{"category":"fact","text":"x","provenance":"stated","unsourced":"me"}]}),
 ("note_append", {"note":"w.md","observations":[{"category":"f"+"a"*N,"text":"x","provenance":"stated","unsourced":"me"}]}),
 ("note_append", {"note":"w.md","relations":[{"type":"r"+"a"*N,"target":"x"}]}),
 ("note_append", {"note":"w.md","title":"W","observations":[{"category":"fact","text":"x","provenance":"stated","sources":[{"title":"src"} for i in range(8000)]}]}),
 ("status", {"repo":[a]}),
]
for tool, args in cases:
    s = json.dumps(args)
    t = time.time()
    p = subprocess.run([B,"call","--root",root,"--as","person:alex",tool,s],capture_output=True)
    dt = time.time()-t
    out = p.stdout
    try:
        d = json.loads(out); code = d.get("error",{}).get("code","ok") if isinstance(d,dict) else "ok"
        field = d.get("error",{}).get("field","") if isinstance(d,dict) else ""
    except Exception: code="unparsable"; field=""
    key = ",".join(f"{k}" for k in args)
    print(f"{tool}\t{key}\tin={len(s)}\tout={len(out)}\t{dt:.2f}s\texit={p.returncode}\t{code}\t{field}")
