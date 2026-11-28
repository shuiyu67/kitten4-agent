import http.client, json
def health():
    c=http.client.HTTPConnection("127.0.0.1",8766,timeout=5); c.request("GET","/health")
    return json.loads(c.getresponse().read().decode())
def cid():
    h=health()
    return h.get("active")
