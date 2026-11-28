"""端到端自检：起桥 -> 假扩展回环 -> MCP stdio 往返。
    python selftest.py
不依赖真实 Edge 环境，验证协议层是否闭合。
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
WS_PORT, HTTP_PORT = 18765, 18766
BASE = f"http://127.0.0.1:{HTTP_PORT}"
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}")


def http_json(path: str, payload: dict | None = None, timeout: float = 10) -> dict:
    if payload is None:
        req = urllib.request.Request(BASE + path)
    else:
        req = urllib.request.Request(BASE + path, data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def wait_up(deadline: float = 15) -> bool:
    t0 = time.time()
    while time.time() - t0 < deadline:
        try:
            return http_json("/health", timeout=1).get("ok") is True
        except Exception:
            time.sleep(0.2)
    return False


def start_fake_extension() -> tuple:
    """模拟 Edge 扩展：hello 后按桥下发的 call 回 result。跑在独立线程的事件循环里。"""
    import threading

    stop = threading.Event()

    def runner() -> None:
        from websockets.asyncio.client import connect

        async def run() -> None:
            async with connect(f"ws://127.0.0.1:{WS_PORT}/ws") as ws:
                await ws.send(json.dumps({"type": "hello", "role": "extension",
                                          "version": "selftest", "ua": "fake"}))
                while not stop.is_set():
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=0.3)
                    except asyncio.TimeoutError:
                        continue
                    except Exception:
                        return
                    msg = json.loads(raw)
                    if msg.get("type") == "call":
                        await ws.send(json.dumps({"type": "result", "id": msg["id"], "ok": True,
                                                  "result": {"route": msg["tool"], "args": msg.get("args")}}))
                    elif msg.get("type") == "ping":
                        await ws.send(json.dumps({"type": "pong", "t": msg.get("t")}))

        asyncio.run(run())

    th = threading.Thread(target=runner, daemon=True)
    th.start()
    return th, stop


def mcp_roundtrip() -> None:
    env = dict(os.environ, K4_BRIDGE_HTTP=BASE)
    p = subprocess.Popen([PY, os.path.join(HERE, "bridge", "mcp_server.py")],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, encoding="utf-8", env=env)

    def rpc(obj: dict) -> dict:
        p.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
        p.stdin.flush()
        line = p.stdout.readline()
        return json.loads(line)

    try:
        r = rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                 "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                            "clientInfo": {"name": "selftest", "version": "0"}}})
        check("mcp initialize", r.get("result", {}).get("serverInfo", {}).get("name") == "kitten4-agent",
              json.dumps(r.get("result", {}).get("serverInfo", {}), ensure_ascii=False))

        r = rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tools = r.get("result", {}).get("tools", [])
        has_caps = any(t["name"] == "kitten_caps" for t in tools)
        check("mcp tools/list", len(tools) >= 20 and has_caps, f"{len(tools)} tools")

        r = rpc({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                 "params": {"name": "kitten_page_state", "arguments": {}}})
        txt = r.get("result", {}).get("content", [{}])[0].get("text", "")
        check("mcp tools/call -> bridge", '"route": "page.state"' in txt, txt[:120].replace("\n", " "))
    finally:
        p.terminate()
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()


def main() -> int:
    bridge = subprocess.Popen([PY, os.path.join(HERE, "bridge", "kitten_bridge.py"),
                               "--port", str(WS_PORT), "--http", str(HTTP_PORT)],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        check("bridge 启动", wait_up(), BASE)
        if not any(ok for _, ok, _ in results):
            print("桥起不来，后续跳过")
            return 1

        h = http_json("/health")
        check("health 无扩展时 extension=false", h.get("extension") is False, json.dumps(h))

        t = http_json("/tools")
        check("tools 列表", t.get("count", 0) >= 20, f"{t.get('count')} 个")

        # 未连接时的错误路径必须清晰
        r = http_json("/call", {"tool": "kitten_page_state", "args": {}})
        check("无扩展时返回明确错误", r.get("ok") is False and "扩展未连接" in str(r.get("error")), str(r.get("error"))[:60])

        # 起假扩展，验证完整往返
        _th, stop = start_fake_extension()
        time.sleep(1.2)
        if True:
            h2 = http_json("/health")
            check("扩展连接后 extension=true", h2.get("extension") is True, json.dumps(h2))

            r2 = http_json("/call", {"tool": "kitten_page_state", "args": {"a": 1}})
            ok = r2.get("ok") and r2.get("result", {}).get("route") == "page.state"
            check("call 往返 route 正确", bool(ok), json.dumps(r2)[:140])

            r3 = http_json("/call", {"tool": "kitten_blocks", "args": {"source": "flyout"}})
            check("args 透传", r3.get("result", {}).get("args", {}).get("source") == "flyout", json.dumps(r3)[:140])

            r4 = http_json("/call", {"tool": "no_such_tool", "args": {}})
            check("未知工具报错", r4.get("ok") is False and "unknown tool" in str(r4.get("error")), str(r4.get("error")))

            r5 = http_json("/call", {"tool": "kitten_click", "args": {"x": 1, "y": 2}})
            check("kitten_click 路由到 dom.click", r5.get("result", {}).get("route") == "dom.click", json.dumps(r5)[:120])

        mcp_roundtrip()

        time.sleep(0.4)
        stop.set()
        time.sleep(1.0)
        h3 = http_json("/health")
        check("扩展断开后 extension=false", h3.get("extension") is False, json.dumps(h3))
    finally:
        bridge.terminate()
        try:
            out, _ = bridge.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            bridge.kill()
            out = ""
        if out:
            print("--- bridge log ---")
            print(out.strip()[:1200])

    passed = sum(1 for _, ok, _ in results if ok)
    print(f"\n=== {passed}/{len(results)} PASS ===")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
