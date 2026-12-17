#!/usr/bin/env python3 -I
"""Configure the local embedding model (bundled embedding server, sentence-transformers provider)."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ph import req, secret
MODEL = sys.argv[1] if len(sys.argv) > 1 else "sentence-transformers/all-MiniLM-L6-v2"
admin = secret("admin.jwt")
code, body = req("POST", "/api/v1/configurationManager/ai-models/providers",
                 {"modelType": "embedding", "provider": "sentenceTransformers",
                  "configuration": {"model": MODEL}, "isMultimodal": False, "isDefault": True}, admin, timeout=900)
print(code, json.dumps(body)[:1500])
print(*req("GET", "/api/v1/configurationManager/ai-models", token=admin))
