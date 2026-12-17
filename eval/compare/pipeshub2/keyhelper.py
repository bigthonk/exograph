# Runs INSIDE a throwaway container that received ANTHROPIC_API_KEY via --env-file.
# Posts the LLM provider config to PipesHub; prints the response with the key redacted.
import json, os, sys, urllib.request
key = os.environ["ANTHROPIC_API_KEY"]
jwt = open("/run/admin.jwt").read().strip()
body = {"modelType": "llm", "provider": "anthropic",
        "configuration": {"model": "claude-haiku-5-5", "apiKey": key},
        "isMultimodal": False, "isReasoning": False, "isDefault": True}
req = urllib.request.Request("http://pipeshub-ai:3000/api/v1/configurationManager/ai-models/providers",
    data=json.dumps(body).encode(), method="POST",
    headers={"Content-Type": "application/json", "Authorization": "Bearer " + jwt})
try:
    r = urllib.request.urlopen(req, timeout=120); out = r.read().decode(); code = r.status
except urllib.error.HTTPError as e:
    out = e.read().decode(); code = e.code
print(code, out.replace(key, "REDACTED")[:1500])
