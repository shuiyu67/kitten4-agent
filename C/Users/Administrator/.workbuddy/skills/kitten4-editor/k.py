#!/usr/bin/env python
"""极简 CLI：python k.py <tool> [json_args]  -> 直达本地桥 HTTP 8766"""
import http.client, json, sys

def call(tool, args=None, timeout=120):
    body = json.dumps({"tool": tool, "args": args or {}})
    c = http.client.HTTPConnection("127.0.0.1", 8766, timeout=timeout)
    c.request("POST", "/call", body, {"Content-Type": "application/json"})
    r = c.getresponse()
    return json.loads(r.read().decode("utf-8"))

if __name__ == "__main__":
    tool = sys.argv[1]
    args = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
    out = call(tool, args)
    print(json.dumps(out, ensure_ascii=False, indent=1)[:6000])
