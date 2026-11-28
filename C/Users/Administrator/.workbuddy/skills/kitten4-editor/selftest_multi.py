"""多连接路由验证：真扩展 + 假扩展同时在线，验证 tabId / clientId 路由。

  python selftest_multi.py

前置：桥在跑（8765/8766），真扩展已连上。
不启新浏览器窗口 —— 假扩展是一条裸 WebSocket。
"""
from __future__ import annotations

import asyncio
import http.client
import json
import sys
import threading
import time

WS = "ws://127.0.0.1:8765/ws"
HTTP = 8766
FAKE_TAB_ID = 999_999
steps: list[dict] = []


def http_json(method: str, path: str, body: dict | None = None, timeout: float = 30) -> dict:
    c = http.client.HTTPConnection("127.0.0.1", HTTP, timeout=timeout)
    data = json.dumps(body).encode() if body is not None else None
    c.request(method, path, data, {"Content-Type": "application/json"} if data else {})
    r = c.getresponse()
    out = json.loads(r.read().decode())
    c.close()
    return out


def call(tool: str, args: dict | None = None) -> dict:
    return http_json("POST", "/call", {"tool": tool, "args": args or {}})


def step(name: str, ok: bool, detail=None) -> None:
    steps.append({"step": name, "ok": ok, "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + "  "
          + json.dumps(detail, ensure_ascii=False)[:280])


class FakeExt:
    """冒充第二个浏览器：上报一个独有的 tab，回带 from 标记的结果。"""

    def __init__(self, tab_id: int, tag: str) -> None:
        self.tab_id = tab_id
        self.tag = tag
        self.ready = threading.Event()
        self.stop = False
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self.thread.start()
        if not self.ready.wait(8):
            raise RuntimeError("假扩展没连上桥")

    def _run(self) -> None:
        asyncio.run(self._loop())

    async def _loop(self) -> None:
        from websockets.asyncio.client import connect
        try:
            async with connect(WS) as ws:
                await ws.send(json.dumps({
                    "type": "hello", "role": "extension", "version": "fake-9.9.9",
                    "ua": "fake-ext-for-routing-test",
                    "tabs": [{"id": self.tab_id, "url": "https://fake.example/", "active": True}],
                }))
                self.ready.set()
                # 用带超时的 recv，才能响应 stop 并真正关闭连接（async for 会一直阻塞）
                while not self.stop:
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=0.4)
                    except asyncio.TimeoutError:
                        continue
                    m = json.loads(raw)
                    if m.get("type") == "ping":
                        await ws.send(json.dumps({"type": "pong", "t": m.get("t")}))
                    elif m.get("type") == "call":
                        await ws.send(json.dumps({
                            "type": "result", "id": m["id"], "ok": True,
                            "result": {"from": self.tag, "tool": m["tool"],
                                       "got_args": m.get("args"),
                                       "_tab": {"id": self.tab_id, "url": "https://fake.example/"}},
                        }))
        except Exception:
            pass


def main() -> int:
    h0 = http_json("GET", "/health")
    n0 = h0.get("online", 0)
    step("桥可访问", h0.get("ok") is True, {"online": n0})

    real_cid = None
    for c in h0.get("connections") or []:
        if c.get("version", "").startswith("0.2"):
            real_cid = c["cid"]
    step("真扩展在线（0.2.x）", real_cid is not None,
         {"cid": real_cid, "connections": [c.get("cid") for c in h0.get("connections") or []]})

    fake = FakeExt(FAKE_TAB_ID, "FAKE")
    fake.start()
    time.sleep(0.6)

    h1 = http_json("GET", "/health")
    step("假扩展接入后 online +1", h1.get("online") == n0 + 1,
         {"before": n0, "after": h1.get("online"),
          "cids": [c.get("cid") for c in h1.get("connections") or []]})

    # 1) 按 tabId 路由到假扩展
    r1 = call("kitten_page_state", {"tabId": FAKE_TAB_ID})
    res1 = r1.get("result") or {}
    step("tabId 路由到假扩展", r1.get("ok") is True and res1.get("from") == "FAKE",
         {"from": res1.get("from"), "cid": r1.get("cid")})

    # 2) 按 clientId 路由到真扩展
    r2 = call("kitten_page_state", {"clientId": real_cid})
    res2 = r2.get("result") or {}
    step("clientId 路由到真扩展", r2.get("ok") is True and "kitten4.codemao.cn" in (res2.get("url") or ""),
         {"url": res2.get("url"), "cid": r2.get("cid")})

    # 3) 不给参数 -> 最近活跃（刚发过消息的假扩展）
    r3 = call("kitten_page_state")
    res3 = r3.get("result") or {}
    step("无参数走最近活跃", r3.get("ok") is True,
         {"from": res3.get("from"), "url": res3.get("url"), "cid": r3.get("cid")})

    # 4) 真扩展仍然可读积木（新桥没破坏原功能）
    r4 = call("kitten_blocks", {"source": "auto", "clientId": real_cid})
    res4 = r4.get("result") or {}
    step("真扩展读积木仍正常", r4.get("ok") is True and (res4.get("count") or 0) > 0,
         {"source": res4.get("source"), "count": res4.get("count")})

    # 5) 不存在的 clientId 要报错而不是乱发
    r5 = call("kitten_page_state", {"clientId": "nope"})
    step("非法 clientId 报错", r5.get("ok") is False and "clientId" in (r5.get("error") or ""),
         r5.get("error"))

    # 收尾：假扩展退出
    fake.stop = True
    time.sleep(0.8)
    h2 = http_json("GET", "/health")
    step("假扩展断开后 online 回落", h2.get("online") == n0,
         {"online": h2.get("online")})

    ok = sum(1 for s in steps if s["ok"])
    print(f"\n=== {ok}/{len(steps)} PASS ===")
    return 0 if ok == len(steps) else 1


if __name__ == "__main__":
    sys.exit(main())
