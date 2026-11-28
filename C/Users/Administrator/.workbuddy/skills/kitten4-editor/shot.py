import http.client, json, base64, sys, time, os
name = sys.argv[1] if len(sys.argv)>1 else 'shot'
full = len(sys.argv)>2 and sys.argv[2]=='full'
body = json.dumps({"tool":"kitten_screenshot","args":{"full":full,"clientId":"f118505b"}})
c = http.client.HTTPConnection("127.0.0.1",8766,timeout=120); c.request("POST","/call",body,{"Content-Type":"application/json"})
r = json.loads(c.getresponse().read().decode())
b64 = r.get("result",{}).get("base64") or ""
os.makedirs("probe",exist_ok=True)
p = os.path.abspath(os.path.join("probe", name+".png"))
open(p,"wb").write(base64.b64decode(b64))
print(p, os.path.getsize(p))
