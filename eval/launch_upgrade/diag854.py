"""How far the first index is when a write that was answered, or sent, is cut off. Never merged."""
import concurrent.futures, json, pathlib, sys, tempfile, time, argparse
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import run, clients, home as made
from home import VAULT, FERRY

def measure(base, old, new, rounds):
    d = run.Drill(base, old, new); d.before(); d.upgrade()
    rows = []
    for n in range(rounds):
        d.home.load("installed")
        t0 = time.monotonic()
        s = made.Session(*d.launched("claude-code")); t1 = time.monotonic()
        seen = s.get("read", vault=VAULT, note=FERRY)["loc"]["checksum"]; t2 = time.monotonic()
        w = dict(vault=VAULT, note=FERRY, expected_checksum=seen, observations=[run.remark("Told while it was indexing")])
        s.get("note_append", **w); t3 = time.monotonic()
        s.kill(); s.end()
        rows.append("open %.0f read %.0f write %.0f ms: %s" % ((t1-t0)*1e3, (t2-t1)*1e3, (t3-t2)*1e3, d.words()))
    # how long a whole first index takes here
    for _ in range(3):
        d.home.load("installed"); t0 = time.monotonic(); p = d.start_indexing(True)
        while not (d.root / "index/rattle-v1/vault/stamp").exists(): time.sleep(0.0005)
        rows.append("whole first index of a server: %.0f ms" % ((time.monotonic()-t0)*1e3)); made.kill(p); p.stdin.close()
    return rows

ap = argparse.ArgumentParser(); ap.add_argument("--release", type=pathlib.Path); ap.add_argument("--name"); ap.add_argument("--original", type=pathlib.Path)

if __name__ == "__main__":
    a = ap.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        base = pathlib.Path(tmp).resolve(); old, new = run.releases(base, a)
        for label, side in ("alone", 1), ("five at a time", 5):
            with concurrent.futures.ProcessPoolExecutor(side) as pool:
                done = [pool.submit(measure, base / (label[0] + str(n)), old, new, 30) for n in range(side)]
                for f in done:
                    rows = f.result(); late = sum("stamp" in r for r in rows)
                    print("== %s: %d of 30 whole before the kill" % (label, late)); print("\n".join(rows if side == 1 else [r for r in rows if "stamp" in r or "whole" in r]))
