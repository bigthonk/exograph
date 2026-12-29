"""A stand-in for a language model, for the tests. It keeps what it was given, then does as told.

    stub_model.py <file for the request> <what to do>
"""

import json
import os
import subprocess
import sys
import time

kept, act = sys.argv[1:]
if act in ("deaf", "closed"):   # it takes one byte of the request, or none, and answers as if it had read it
    if act == "deaf":
        os.read(0, 1)
    os.close(0)
    open(kept + ".closed", "w").close()
    print(json.dumps({"inferences": [{"text": "This may follow from E1.", "cites": ["E1"], "confidence": "low"}],
                      "uncertainty": "Only the lines given were seen."}))
    sys.exit()
raw = sys.stdin.buffer.read()
with open(kept, "ab") as file:
    file.write(raw + b"\n")
with open(kept + ".env", "w", encoding="utf-8") as file:
    json.dump({"env": sorted(os.environ), "files": os.listdir(".")}, file)
first = json.loads(raw)["evidence"][0]["id"]
one = {"text": "This may follow from %s." % first, "cites": [first], "confidence": "low"}
reply = {"inferences": [one], "uncertainty": "Only the lines given were seen."}
if act == "invented":
    one["cites"] = [first, "E99"]
elif act == "invented_in_text":
    one["text"] = "As E99 shows, this follows."
elif act == "invented_link":
    reply["uncertainty"] = "See [[Secret plan]]."
elif act == "no_citation":
    one["cites"] = []
elif act == "action":
    reply["note_append"] = {"note": "org/desk.md", "observations": ["The model was here"]}
elif act == "certain":
    reply["uncertainty"] = " "
elif act == "fail":
    print("private diagnostic", file=sys.stderr)
    sys.exit(3)
elif act == "hang":
    # A child that keeps the output open must not outlive the time limit either.
    subprocess.Popen([sys.executable, "-c", "import time; time.sleep(2); open(%r, 'w')" % (kept + ".late")])
    time.sleep(60)
elif act == "endless":
    while True:
        sys.stdout.write("x" * 65536)
print("not JSON" if act == "junk" else json.dumps(reply))
