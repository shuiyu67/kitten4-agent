"""强制重载扩展：通过 CDP browser endpoint 找到扩展的 service worker 并执行 chrome.runtime.reload()。
用法：python reload_ext.py [debug_port]
"""
import asyncio, json, sys, urllib.request

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 9222


def http_json(path):
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return json.loads(opener.open(req, timeout=5).read().decode())


async def main():
    import websockets
    ver = http_json("/json/version")
    ws_url = ver["webSocketDebuggerUrl"]
    print("browser:", ws_url)
    async with websockets.connect(ws_url, max_size=8 << 20) as ws:
        seq = 0
        async def cmd(method, params=None, session=None):
            nonlocal seq
            seq += 1
            msg = {"id": seq, "method": method, "params": params or {}}
            if session:
                msg["sessionId"] = session
            await ws.send(json.dumps(msg))
            while True:
                r = json.loads(await ws.recv())
                if r.get("id") == seq:
                    return r

        targets = (await cmd("Target.getTargets"))["result"]["targetInfos"]
        sw = [t for t in targets if t["type"] in ("service_worker", "background_page")]
        print("targets:", [(t["type"], t["url"][:70]) for t in sw])
        if not sw:
            print("没找到扩展 service worker")
            return
        for t in sw:
            att = await cmd("Target.attachToTarget", {"targetId": t["targetId"], "flatten": True})
            sid = att["result"]["sessionId"]
            r = await cmd("Runtime.evaluate", {"expression": "chrome.runtime.reload()", "awaitPromise": False}, sid)
            print("reload ->", json.dumps(r.get("result", {}))[:200], "err:", r.get("error"))

        if "--page" in sys.argv:
            await asyncio.sleep(2.5)
            targets = (await cmd("Target.getTargets"))["result"]["targetInfos"]
            pages = [t for t in targets if t["type"] == "page" and "kitten4.codemao.cn" in t["url"]]
            print("pages:", len(pages))
            for pg in pages:
                att = await cmd("Target.attachToTarget", {"targetId": pg["targetId"], "flatten": True})
                sid = att["result"]["sessionId"]
                r = await cmd("Page.reload", {"ignoreCache": False}, sid)
                print("page.reload ->", json.dumps(r.get("result", {}))[:120], "err:", r.get("error"))


asyncio.run(main())
