"""Kitten4 Agent Bridge
本机服务：给 Edge 扩展提供 WebSocket 下行，给任意 Agent 提供 HTTP 上行。

  python kitten_bridge.py            # 默认 127.0.0.1:8765(WS) / 8766(HTTP)
  python kitten_bridge.py --port 8765 --http 8766

HTTP:
  GET  /health                       -> {ok, extension, pending}
  GET  /tools                        -> 工具表
  POST /call  {"tool":..,"args":{}}  -> {ok, result|error, ms}
  GET  /screenshot?full=0            -> image/png
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import time
import uuid
from typing import Any

from aiohttp import web
from websockets.asyncio.server import serve

# ---------------------------------------------------------------- 工具表
# route: 下发给扩展的 tool 名。main.* -> MAIN world，cdp.* -> CDP，其余 -> content script
TOOLS: dict[str, dict[str, Any]] = {
    "kitten_status": dict(route="bridge.status",
                          desc="桥状态：在线浏览器连接列表（cid/tabs）、当前活跃连接、调用次数。多浏览器时用 cid 指定目标",
                          args={}),
    "kitten_open": dict(route="tab.open", desc="新开 Kitten4 标签页", args={"url": "可选，默认 https://kitten4.codemao.cn/"}),
    "kitten_tabs": dict(route="tab.list", desc="列出所有 Kitten4 标签页", args={}),
    "kitten_reload": dict(route="tab.reload", desc="刷新标签页并等待 content script 重新就绪。装/重载扩展后页面通道会断，用这个修",
                           args={"tabId": "可选，不填用当前目标标签", "hard": "true=绕过缓存", "wait": "默认 true，等页面加载完且 content script 能 ping 通", "timeout": "等待上限毫秒，默认 40000"}),
    "kitten_probe": dict(route="tab.probe", desc="探测标签页的 content script 是否还活着（不刷新、不改任何状态）",
                         args={"tabId": "可选，不填用当前目标标签"}),

    "kitten_page_state": dict(route="page.state", desc="页面概况：URL、积木数、画布位置、视口、DPR", args={}),
    "kitten_caps": dict(route="main.caps", desc="能力探测：Blockly 是否存在、workspace API、SVG 积木数、测试钩子", args={}),
    "kitten_blocks": dict(
        route="main.blockly.blocks",
        desc="读取积木。source=auto 优先走 workspace API，失败退回解析 SVG DOM；flyout 读积木栏里的积木",
        args={"source": "auto | dom | flyout"},
    ),
    "kitten_variables": dict(route="main.blockly.variables", desc="读取当前 workspace 的变量列表", args={}),
    "kitten_dom_query": dict(
        route="dom.query",
        desc="CSS 选择器查询，返回标签/class/文本/屏幕矩形",
        args={"selector": "CSS 选择器", "limit": "默认 30"},
    ),
    "kitten_stage_rect": dict(route="main.stage.rect", desc="舞台/画布的屏幕矩形与是否 canvas", args={}),
    "kitten_screenshot": dict(
        route="cdp.screenshot",
        desc="页面截图，返回 base64。full=true 截整页（需要 CDP）",
        args={"full": "bool", "format": "png|jpeg"},
    ),
    "kitten_project_capture": dict(
        route="main.project.captures",
        desc="取最近捕获的作品数据（hook 保存请求得到），index=0 为最新",
        args={"index": "默认 0"},
    ),
    "kitten_trigger_save": dict(route="main.project.triggerSave", desc="触发一次保存，用于让捕获钩子拿到完整作品 JSON", args={}),
    "kitten_netlog": dict(route="main.netlog", desc="最近的网络请求元信息（url/method/len）", args={}),

    "kitten_click": dict(
        route="dom.click",
        desc="合成事件点击（无提示条）。selector / text / x+y 三选一",
        args={"selector": "CSS", "text": "按钮文字精确匹配", "x": "像素", "y": "像素", "dbl": "双击"},
    ),
    "kitten_cdp_click": dict(
        route="cdp.click",
        desc="CDP 真实鼠标点击（isTrusted=true，最可靠；首次会弹调试提示条）",
        args={"x": "像素", "y": "像素", "dbl": "双击"},
    ),
    "kitten_drag": dict(route="dom.drag", desc="合成事件拖拽，from/to 为屏幕坐标", args={"from": "{x,y}", "to": "{x,y}", "steps": "默认 24"}),
    "kitten_cdp_drag": dict(
        route="cdp.drag",
        desc="CDP 真实拖拽（推荐用于拖积木）",
        args={"from": "{x,y}", "to": "{x,y}", "steps": "默认 25"},
    ),
    "kitten_type": dict(route="dom.type", desc="向输入框写值并派发 input/change", args={"text": "内容", "selector": "可选"}),
    "kitten_press": dict(route="dom.press", desc="按键", args={"key": "如 Enter", "ctrl": "bool", "shift": "bool"}),
    "kitten_wait_for": dict(route="dom.waitFor", desc="等待元素出现", args={"selector": "CSS", "timeout": "毫秒"}),
    "kitten_eval": dict(
        route="main.eval",
        desc="在页面上下文执行表达式并返回 JSON（兜底通道）",
        args={"code": "JS 表达式"},
    ),
    "kitten_cdp_eval": dict(
        route="cdp.eval",
        desc="用 CDP Runtime.evaluate 在页面执行（userGesture=true）",
        args={"code": "JS 表达式"},
    ),
}


class ExtConn:
    """一个浏览器扩展连接。同一台机器可以同时连多个浏览器（日常 Edge + 测试实例）。"""

    __slots__ = ("cid", "ws", "ua", "version", "connected_at", "last_seen", "tabs")

    def __init__(self, cid: str, ws, ua: str = "", version: str = "", tabs: list | None = None) -> None:
        self.cid = cid
        self.ws = ws
        self.ua = ua
        self.version = version
        self.connected_at = time.time()
        self.last_seen = time.time()
        self.tabs = tabs or []          # [{id, url, title, active}]

    @property
    def tab_ids(self) -> list[int]:
        return [t.get("id") for t in self.tabs if isinstance(t.get("id"), int)]

    def brief(self) -> dict:
        return {"cid": self.cid, "version": self.version,
                "ua": (self.ua or "")[:60],
                "connected_at": round(self.connected_at, 1),
                "idle_s": round(time.time() - self.last_seen, 1),
                "tabs": self.tabs[:12]}


class Bridge:
    def __init__(self) -> None:
        self.exts: dict[str, ExtConn] = {}
        self.active_cid: str | None = None
        self.pending: dict[str, asyncio.Future] = {}
        self.lock = asyncio.Lock()
        self.calls = 0

    # 兼容旧字段：任何仍读 bridge.ws 的地方拿到"最近活跃连接"
    @property
    def ws(self):
        c = self.exts.get(self.active_cid or "")
        return c.ws if c else None

    # ------------------------------------------------------------ 选连接
    def pick(self, args: dict) -> ExtConn:
        """clientId 优先；其次按 tabId 找到拥有该标签的连接；再退到唯一连接/最近活跃。"""
        if not self.exts:
            raise RuntimeError("没有浏览器连上桥：在 Edge 里启用 Kitten4 Agent Bridge 扩展")

        cid = args.get("clientId")
        if cid:
            if cid not in self.exts:
                raise RuntimeError(f"clientId 不存在: {cid}；在线: {list(self.exts)}")
            return self.exts[cid]

        tid = args.get("tabId")
        if isinstance(tid, int):
            for e in self.exts.values():
                if tid in e.tab_ids:
                    return e
            # tabId 指定了但没人认领：交给最近活跃的，让它自己报错更清楚
            if len(self.exts) == 1:
                return next(iter(self.exts.values()))

        if len(self.exts) == 1:
            return next(iter(self.exts.values()))
        if self.active_cid and self.active_cid in self.exts:
            return self.exts[self.active_cid]
        return max(self.exts.values(), key=lambda e: e.last_seen)

    # ------------------------------------------------------------ WS
    async def handler(self, ws) -> None:
        try:
            hello = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))
        except Exception:
            await ws.close()
            return
        role = hello.get("role")
        if role == "extension":
            cid = uuid.uuid4().hex[:8]
            conn = ExtConn(cid, ws, hello.get("ua", ""), str(hello.get("version", "")),
                           hello.get("tabs") or [])
            self.exts[cid] = conn
            self.active_cid = cid
            print(f"[bridge] extension connected cid={cid} tabs={len(conn.tabs)} "
                  f"{(hello.get('ua') or '')[:50]}  (online={len(self.exts)})", flush=True)
            try:
                async for raw in ws:
                    conn.last_seen = time.time()
                    self.active_cid = cid
                    self._on_ext_message(raw)
            except Exception:
                pass
            finally:
                self.exts.pop(cid, None)
                if self.active_cid == cid:
                    self.active_cid = next(iter(self.exts), None)
                print(f"[bridge] extension disconnected cid={cid} (online={len(self.exts)})", flush=True)
        else:
            # agent 走 WS：请求/响应直接在上面
            try:
                async for raw in ws:
                    msg = json.loads(raw)
                    res = await self.call(msg.get("tool", ""), msg.get("args") or {}, msg.get("timeout", 30))
                    await ws.send(json.dumps(res, ensure_ascii=False))
            except Exception:
                pass

    def _on_ext_message(self, raw: str) -> None:
        try:
            msg = json.loads(raw)
        except Exception:
            return
        t = msg.get("type")
        if t == "tabs":                      # 扩展主动上报标签变化
            c = self.exts.get(self.active_cid or "")
            if c:
                c.tabs = msg.get("tabs") or []
            return
        if t != "result":
            return
        fut = self.pending.pop(msg.get("id"), None)
        # 从执行结果里学习 tab 归属，让下次按 tabId 路由更准
        got = msg.get("result")
        if isinstance(got, dict) and isinstance(got.get("_tab"), dict):
            tid = got["_tab"].get("id")
            c = self.exts.get(self.active_cid or "")
            if c and isinstance(tid, int):
                if not any(x.get("id") == tid for x in c.tabs):
                    c.tabs.append({"id": tid, "url": got["_tab"].get("url", "")})
        if fut and not fut.done():
            if msg.get("ok"):
                fut.set_result(msg.get("result"))
            else:
                fut.set_exception(RuntimeError(msg.get("error") or "extension error"))

    # ------------------------------------------------------------ 调用
    async def call(self, tool: str, args: dict, timeout: float = 30) -> dict:
        t0 = time.time()
        if tool not in TOOLS:
            return {"ok": False, "error": f"unknown tool: {tool}", "ms": 0}
        if not self.exts:
            return {"ok": False, "error": "扩展未连接：先在 Edge 里加载并启用 Kitten4 Agent Bridge", "ms": 0}
        route = TOOLS[tool]["route"]
        if route == "bridge.status":
            return {"ok": True, "result": {
                "online": len(self.exts),
                "active": self.active_cid,
                "connections": [e.brief() for e in self.exts.values()],
                "calls": self.calls,
            }, "ms": 0}

        try:
            conn = self.pick(args)
        except RuntimeError as exc:
            return {"ok": False, "error": str(exc), "ms": int((time.time() - t0) * 1000)}

        fwd = {k: v for k, v in args.items() if k != "clientId"}

        async with self.lock:  # UI 操作串行化
            cid = uuid.uuid4().hex[:12]
            fut: asyncio.Future = asyncio.get_running_loop().create_future()
            self.pending[cid] = fut
            try:
                await conn.ws.send(json.dumps({"type": "call", "id": cid, "tool": route, "args": fwd}))
                result = await asyncio.wait_for(fut, timeout=timeout)
                self.calls += 1
                return {"ok": True, "result": result, "ms": int((time.time() - t0) * 1000), "cid": conn.cid}
            except asyncio.TimeoutError:
                self.pending.pop(cid, None)
                return {"ok": False, "error": f"timeout after {timeout}s", "ms": int((time.time() - t0) * 1000)}
            except Exception as exc:
                return {"ok": False, "error": str(exc), "ms": int((time.time() - t0) * 1000)}

    # ------------------------------------------------------------ 心跳
    async def heartbeat(self) -> None:
        while True:
            await asyncio.sleep(15)
            for cid, conn in list(self.exts.items()):
                try:
                    await conn.ws.send(json.dumps({"type": "ping", "t": time.time()}))
                except Exception:
                    self.exts.pop(cid, None)
                    if self.active_cid == cid:
                        self.active_cid = next(iter(self.exts), None)


# ---------------------------------------------------------------- HTTP
def make_app(bridge: Bridge) -> web.Application:
    def origin_ok(request: web.Request) -> bool:
        origin = request.headers.get("Origin")
        if not origin:
            return True
        return origin.startswith("chrome-extension://") or origin.startswith("http://127.0.0.1")

    @web.middleware
    async def guard(request: web.Request, handler):
        if request.method != "OPTIONS" and not origin_ok(request):
            return web.json_response({"ok": False, "error": "forbidden origin"}, status=403)
        resp = await handler(request)
        resp.headers["Access-Control-Allow-Origin"] = request.headers.get("Origin", "*")
        resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
        resp.headers["Access-Control-Allow-Methods"] = "GET,POST,OPTIONS"
        return resp

    app = web.Application(middlewares=[guard])

    async def health(_):
        return web.json_response({
            "ok": True,
            # 兼容旧脚本：仍有连接就算 true
            "extension": len(bridge.exts) > 0,
            "online": len(bridge.exts),
            "active": bridge.active_cid,
            "connections": [e.brief() for e in bridge.exts.values()],
            "pending": len(bridge.pending),
            "calls": bridge.calls,
        })

    async def tools(_):
        return web.json_response({"ok": True, "count": len(TOOLS),
                                  "tools": [{"name": k, **v} for k, v in TOOLS.items()]})

    async def call(request: web.Request):
        try:
            body = await request.json()
        except Exception:
            return web.json_response({"ok": False, "error": "invalid json"}, status=400)
        tool = body.get("tool") or ""
        args = body.get("args") or {}
        res = await bridge.call(tool, args, float(body.get("timeout", 30)))
        return web.json_response(res)

    async def shot(request: web.Request):
        full = request.query.get("full", "0") in ("1", "true", "yes")
        res = await bridge.call("kitten_screenshot", {"full": full}, 40)
        if not res.get("ok"):
            return web.json_response(res, status=502)
        raw = base64.b64decode(res["result"]["base64"])
        return web.Response(body=raw, content_type="image/png")

    app.router.add_get("/health", health)
    app.router.add_get("/tools", tools)
    app.router.add_post("/call", call)
    app.router.add_get("/screenshot", shot)
    app.router.add_route("OPTIONS", "/{tail:.*}", lambda r: web.json_response({"ok": True}))
    return app


async def amain(ws_port: int, http_port: int) -> None:
    bridge = Bridge()
    app = make_app(bridge)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", http_port)
    await site.start()
    asyncio.create_task(bridge.heartbeat())
    print(f"[bridge] http  http://127.0.0.1:{http_port}/health", flush=True)
    print(f"[bridge] ws    ws://127.0.0.1:{ws_port}/ws", flush=True)
    async with serve(bridge.handler, "127.0.0.1", ws_port, max_size=32 * 1024 * 1024):
        await asyncio.Future()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--http", type=int, default=8766)
    a = ap.parse_args()
    try:
        asyncio.run(amain(a.port, a.http))
    except KeyboardInterrupt:
        print("\n[bridge] bye")


if __name__ == "__main__":
    main()
