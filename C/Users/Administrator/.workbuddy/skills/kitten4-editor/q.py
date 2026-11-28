import http.client, json, sys
from cid import cid
def ev(code, c=None):
    body = json.dumps({"tool":"kitten_cdp_eval","args":{"code":code,"clientId":c or cid()}})
    h = http.client.HTTPConnection("127.0.0.1",8766,timeout=180); h.request("POST","/call",body,{"Content-Type":"application/json"})
    r = json.loads(h.getresponse().read().decode())
    if not r.get("ok"): return "TOOL_ERR "+json.dumps(r,ensure_ascii=False)
    return r["result"]["value"]
def call(tool,args,timeout=180):
    """调用桥工具。timeout 同时传给 HTTP socket 和桥内部等待，大树 build 要调到 300+。"""
    body=json.dumps({"tool":tool,"args":dict(args,clientId=cid()),
                     "timeout":float(timeout)})
    h=http.client.HTTPConnection("127.0.0.1",8766,timeout=timeout+10)
    h.request("POST","/call",body,{"Content-Type":"application/json"})
    return json.loads(h.getresponse().read().decode())
if __name__=="__main__":
    src = sys.stdin.read() if len(sys.argv)<2 else open(sys.argv[1],encoding="utf-8").read()
    out = ev(src)
    try: print(json.dumps(json.loads(out), ensure_ascii=False, indent=1)[:6000])
    except Exception: print(out[:4000])
