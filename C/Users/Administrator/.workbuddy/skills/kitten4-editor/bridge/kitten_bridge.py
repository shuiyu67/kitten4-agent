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
    "kitten_close": dict(route="tab.close",
                         desc="关闭 Kitten4 标签页（只允许 kitten4.codemao.cn，其它域会被拒绝）",
                         args={"tabIds": "数组，可一次关多个", "tabId": "单个，二选一"}),
    "kitten_diagnose": dict(route="bridge.diagnose",
                            desc="30 秒体检一个页面：可见性 / Blockly / 变量列表余量(10+10上限) / 角色数；"
                                 "value_test=True 额外实测值输入通道是否 undefined（警告：会覆盖工作区积木）",
                            args={"value_test": "bool，默认 False；True 会清空工作区搭测试积木并运行"}),
    "kitten_save_verified": dict(route="bridge.saveVerified",
                                 desc="可靠保存：CDP 真点保存按钮 → 等待「已保存到云端」toast → 返回作品 ID。"
                                      "kitten_trigger_save 会被覆盖层挡住且无验证，别再用它",
                                 args={}),
    "kitten_object_list": dict(
        route="bridge.objectList",
        desc="列出所有对象（角色+背景/场景）：uuid、名称、类型、是否当前选中。"
             "注意：Kitten4 代码按对象作用域，切对象后代码区变空≠代码丢了",
        args={}),
    "kitten_object_select": dict(
        route="bridge.objectSelect",
        desc="切换当前编辑对象（角色或背景）。真触发 Redux current_entity，不是改 DOM class。"
             "切完用 kitten_object_code 验证作用域",
        args={"name": "对象名（优先）", "uuid": "对象 uuid（可选）", "kind": "actor | scene | style（可选）"}),
    "kitten_object_code": dict(
        route="bridge.objectCode",
        desc="代码作用域体检：当前选中对象 uuid/名字 + 当前对象积木数 + 全局块数 + "
             "可见 SVG 积木数。区分『当前对象代码』与『mainWorkspace 全局和』，防止把切对象误判成代码丢失",
        args={}),
    "kitten_background_info": dict(
        route="bridge.backgroundInfo",
        desc="读当前背景：名称、cdn_url（含『白色背景』即为纯白）、造型 uuid。判断是否需要新建背景",
        args={}),
    "kitten_background_new": dict(
        route="bridge.backgroundNew",
        desc="确保当前场景使用纯白背景。已纯白则直接返回（幂等）；否则用素材库『白色背景』。"
             "注意：Kitten4 默认场景背景通常已是纯白，先调 background_info 确认",
        args={"name": "可选，新背景名称"}),
    "kitten_actor_add": dict(route="bridge.actorAdd",
                             desc="新建角色。mode=random（随机一个）/ upload（电脑上传，需后续配合文件选择）",
                             args={"mode": "random | upload | asset"}),
    "kitten_actor_remove": dict(route="bridge.actorRemove",
                                desc="删除角色（默认最后一个）。hover 出左上角删除图标后点击，自动处理确认",
                                args={"name": "按名字删（可选）", "index": "按序号删，0 起（可选）"}),
    "kitten_actor_rename": dict(route="bridge.actorRename",
                                desc="给当前选中实体改名（选中角色后写属性面板名字框）",
                                args={"name": "新名字"}),
    "kitten_extension_enable": dict(route="bridge.extEnable",
                                    desc="从「积木实验室」启用扩展（如 认知AI / GameAI），并验证工具箱出现新分类",
                                    args={"name": "扩展名"}),
    "kitten_publish_probe": dict(route="bridge.publishProbe",
                                 desc="打开发布对话框并返回其字段结构（作品名/简介/封面…），不真发布",
                                 args={}),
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

    # ---------------- 0.4.0：高层语义工具 ----------------
    "kitten_ui_find": dict(
        route="main.ui.find",
        desc="定位可见 UI 元素，返回中心坐标与尺寸。按文本或选择器，永不依赖硬编码坐标",
        args={"text": "精确文本（忽略空白）", "selector": "CSS 选择器", "scope": "限定容器选择器",
              "tags": "自定义候选标签串", "limit": "默认 8"},
    ),
    "kitten_ui_click": dict(
        route="bg.uiClick",
        desc="按文本/选择器做真实事件点击（pointer+mouse 全序列），返回命中元素与坐标",
        args={"text": "精确文本", "selector": "CSS", "tags": "候选标签串"},
    ),
    "kitten_ui_texts": dict(
        route="main.ui.texts",
        desc="读取页面上可见的气泡/提示文本（角色“说”的输出、toast、tooltip）",
        args={"selector": "可选，覆盖默认匹配"},
    ),
    "kitten_ui_fill": dict(
        route="main.ui.fill",
        desc="写入输入框（React 受控组件兼容），返回写入后的实际值",
        args={"selector": "CSS，默认 input", "text": "内容"},
    ),
    "kitten_var_add": dict(
        route="bg.varAdd",
        desc="新建变量或列表：自动定位分类→+按钮→弹窗→输入→确定，返回是否成功",
        args={"name": "变量名", "kind": "var（默认）| list"},
    ),
    "kitten_var_list": dict(
        route="main.var.list",
        desc="列出已有变量或列表（名字 + id），建块时用名字引用即可",
        args={"kind": "var（默认）| list"},
    ),
    "kitten_block_build": dict(
        route="main.blockly.build",
        desc="一次渲染整棵积木树。node 语法：{t:类型,f:{字段},in:{值输入},st:{语句输入}}；数字/字符串自动包成 math_number/text；{$v:名} 取变量；{$l:名} 取列表",
        args={"seq": "[node] 顺序语句（接成 next 链）", "tree": "单个 node（无 seq 时用）",
              "into": "start=接到开始块之后 | 块 id | 省略=作为顶层块",
              "clear": "true 先清空", "keepStart": "默认 true", "x": "顶层块位移", "y": "顶层块位移"},
    ),
    "kitten_block_dump": dict(
        route="main.blockly.dump",
        desc="结构化导出积木树：type/字段/值输入/语句输入/next，可直接回灌给 kitten_block_build",
        args={"id": "只导出某块及其后续"},
    ),
    "kitten_block_sig": dict(
        route="main.block.sig",
        desc="积木签名查询：给定类型返回输入名(in/st)/字段名+当前值+可选值(f)/连接能力(next/prev/output)。搭积木前先查这个，不要猜输入名",
        args={"types": "[积木类型] 省略则导出全部"},
    ),
    "kitten_block_clear": dict(
        route="main.blockly.clear",
        desc="清空画布（默认保留「当开始被点击」）",
        args={"keepStart": "默认 true"},
    ),
    "kitten_ui_anim": dict(
        route="main.ui.anim",
        desc="关/开页面所有 CSS 动画（等价 Playwright reducedMotion）。窗口不可见时也要打开，状态才能瞬时到位",
        args={"on": "true 注入（默认）| false 移除"},
    ),
    "kitten_ui_point": dict(
        route="main.ui.point",
        desc="求一个「真的点得到」的坐标：在元素矩形内网格扫描，跳过被浮层压住的位置",
        args={"selector": "CSS", "text": "按文本精确匹配", "scope": "限定在某个容器内"},
    ),
    "kitten_focus": dict(
        route="bg.focus",
        desc="把受控标签页拉到前台并恢复窗口（页面 hidden 时 CSS 过渡不跑，所有 UI 动画都会失败）",
        args={},
    ),
    "kitten_run": dict(
        route="bg.run",
        desc="点运行或停止",
        args={"action": "start（默认）| stop"},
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
                    res = await self.call(msg.get("tool", ""), msg.get("args") or {}, msg.get("timeout", 60))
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

    # ------------------------------------------------------------ 体检
    async def diagnose(self, args: dict, timeout: float) -> dict:
        """非破坏性体检 + 可选值输入实测。终结"搭完才发现是空壳"的问题。"""
        t0 = time.time()
        out: dict = {"ok": True, "checks": {}, "warnings": [], "verdict": ""}
        pa = {k: v for k, v in args.items() if k in ("clientId", "tabId")}

        async def ec(js: str) -> str:
            r = await self.call("kitten_eval", dict(pa, code=js), timeout)
            if not r.get("ok"):
                raise RuntimeError(str(r.get("error")))
            return r.get("result")

        try:
            env = json.loads(await ec(
                "(function(){var ws=window.Blockly&&window.Blockly.mainWorkspace;"
                "var cv=Array.prototype.map.call(document.querySelectorAll('canvas'),"
                "function(c){var r=c.getBoundingClientRect();return [Math.round(r.width),Math.round(r.height)];});"
                "return JSON.stringify({vis:document.visibilityState,ws:!!ws,"
                "blocks:ws?ws.get_all_blocks().length:-1,"
                "actors:document.querySelectorAll('[class*=\"actor_item\"]').length,"
                "canvas:cv});})()"))
            out["checks"]["env"] = env
        except Exception as e:
            out["checks"]["env"] = {"error": str(e)}

        for kind in ("var", "list"):
            r = await self.call("kitten_var_list", dict(pa, kind=kind), timeout)
            items = (r.get("result") or {}).get("items") or []
            out["checks"][kind + "s"] = {"count": len(items), "quota": 10,
                                         "free": max(0, 10 - len(items)),
                                         "names": [i.get("name") for i in items]}

        if args.get("value_test"):
            vt: dict = {}
            try:
                names = out["checks"]["vars"]["names"]
                if not names:
                    vt = {"ok": False, "why": "变量表为空，无法测值输入"}
                else:
                    vn = names[0]
                    r = await self.call("kitten_block_dump", dict(pa), timeout)
                    before = (r.get("result") or {}).get("count")
                    out["warnings"].append(
                        f"值输入测试覆盖了工作区（原 {before} 块），需重建请跑生成器脚本")
                    await ec(
                        "(function(){if(!window.__K4_DRAWN__){window.__K4_DRAWN__=[];"
                        "var P=CanvasRenderingContext2D.prototype;if(!P.__ft){P.__ft=P.fillText;"
                        "P.fillText=function(t,x,y){try{if(window.__K4_DRAWN__.length>2000)"
                        "window.__K4_DRAWN__.splice(0,1000);window.__K4_DRAWN__.push(String(t));}"
                        "catch(e){}return P.__ft.call(this,t,x,y);};}}"
                        "window.__K4_DRAWN__.length=0;return 'ok';})()")
                    r = await self.call("kitten_block_build", dict(pa, seq=[
                        {"t": "show_hide_variable", "f": {"FUNC": "show", "VAR": vn}},
                        {"t": "variables_set", "f": {"VAR": vn},
                         "in": {"VALUE": {"t": "math_number", "f": {"NUM": 42}}}},
                        {"t": "wait", "in": {"time": 5}},
                    ], clear=True), timeout)
                    await self.call("kitten_run", dict(pa, action="start"), timeout)
                    await asyncio.sleep(1.5)
                    drawn = await ec("(function(){return JSON.stringify(window.__K4_DRAWN__||[]);})()")
                    try:
                        await self.call("kitten_run", dict(pa, action="stop"), timeout)
                    except Exception:
                        pass
                    arr = json.loads(drawn)
                    ok = any(s.strip() == "42" for s in arr)
                    vt = {"ok": True, "runtime_value_ok": ok,
                          "drawn_sample": arr[:20],
                          "note": "看到 42 → 值输入通道正常" if ok
                          else "没看到 42 → 值输入 undefined（预览 runtime 已知限制，发布 runtime 未测）"}
            except Exception as e:
                vt = {"ok": False, "error": str(e)}
            out["checks"]["value_test"] = vt

        c = out["checks"]
        env = c.get("env", {})
        if env.get("vis") != "visible":
            out["warnings"].append("页面不可见：先 kitten_focus，否则截图/求值会超时")
        if not env.get("ws"):
            out["verdict"] = "无 Blockly workspace（可能不是编辑器页）"
        else:
            parts = [f"{env.get('blocks')} 块 / {env.get('actors')} 角色",
                     f"变量余量 {c['vars']['free']}/10、列表余量 {c['lists']['free']}/10"]
            vt = c.get("value_test")
            if vt and vt.get("ok"):
                parts.append("值输入: " + ("正常" if vt.get("runtime_value_ok")
                                          else "undefined（预览限制）"))
            out["verdict"] = "; ".join(parts)
        out["ms"] = int((time.time() - t0) * 1000)
        return {"ok": True, "result": out, "ms": out["ms"]}

    # ------------------------------------------------------------ 调用
    async def call(self, tool: str, args: dict, timeout: float = 60) -> dict:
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
        if route == "bridge.diagnose":
            return await self.diagnose(args, timeout)
        if route.startswith("bridge."):
            return await self._ui_combo(route, args, timeout)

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
                self.pending.pop(cid, None)
                return {"ok": False, "error": str(exc),
                        "stack": str(getattr(exc, "stack", "") or "")[:1500],
                        "ms": int((time.time() - t0) * 1000)}

    async def _eval_json(self, pa: dict, js: str, timeout: float):
        r = await self.call("kitten_eval", dict(pa, code=js), timeout)
        if not r.get("ok"):
            raise RuntimeError(str(r.get("error")))
        raw = r.get("result") if isinstance(r, dict) else r
        if raw is None:
            return None
        raw = str(raw).strip()
        if not raw:
            return None
        try:
            return json.loads(raw)
        except Exception:
            return raw  # 非 JSON（如 location.hash）原样返回

    async def _click_text(self, pa: dict, text: str, timeout: float, within=None, synthetic=False):
        """按精确文本找按钮并点击。
        synthetic=False 用 CDP 真点击（保存按钮等有效）；
        synthetic=True 用 elementFromPoint+合成事件（实测「添加角色」及其菜单只吃这个：
        CDP Input.dispatchMouseEvent 对这些 React 按钮无效，点击文字节点也无效，
        必须命中按钮内的 SVG 图标让事件冒泡到 React 委托层）。"""
        if not synthetic:
            js = (r"""(function(){var t=""" + json.dumps(text) +
                  r""";var root=""" + json.dumps(within) + r"""==='null'?document:(document.querySelector(""" +
                  json.dumps(within) + r""")||document);
                  var e=[];root.querySelectorAll('button,div,span').forEach(function(x){
                    if (x.closest('[class*="lab_dialog"]') && !x.closest('[class*="lab_dialog_footer"]') && """ +
                  json.dumps(text) + r"""!=='确认添加') return;
                    var s=(x.textContent||'').trim();
                    if (s===t && x.children.length<=2){var r=x.getBoundingClientRect();
                      if(r.width>16&&r.height>12&&r.top>=0&&r.left>=0)e.push([Math.round(r.left+r.width/2),Math.round(r.top+r.height/2)]);}});
                  return JSON.stringify(e[0]||null);})()""")
            pos = await self._eval_json(pa, js, timeout)
            if not pos:
                raise RuntimeError(f"找不到按钮「{text}」")
            await self.call("kitten_cdp_click", dict(pa, x=pos[0], y=pos[1]), timeout)
            return pos
        js = (r"""(function(){var t=""" + json.dumps(text) + r""";
          var els = [];
          document.querySelectorAll('div,button,span').forEach(function(x){
            var s = (x.textContent||'').trim();
            if (s === t && x.children.length <= 3) {
              var cs = getComputedStyle(x);
              var r = x.getBoundingClientRect();
              if (r.width > 10 && r.height > 8 && r.top >= 0 && r.left >= 0 && cs.visibility === 'visible') els.push(r);
            }
          });
          if (!els.length) return 'notfound';
          var r = els[0];
          var cx = Math.round(r.left + r.width/2);
          var cy = Math.round(r.top + r.height/2);
          var b = document.elementFromPoint(cx, cy);
          if (!b) return 'no-el';
          // 实测：必须命中按钮内 SVG（不是文字节点），事件才能冒泡到 React 委托层
          b.dispatchEvent(new MouseEvent('mousedown', {bubbles: true}));
          b.dispatchEvent(new MouseEvent('mouseup', {bubbles: true}));
          b.dispatchEvent(new MouseEvent('click', {bubbles: true}));
          return 'ok';})()""")
        res = await self._eval_json(pa, js, timeout)
        if res == "notfound":
            raise RuntimeError(f"找不到按钮「{text}」")
        return res

    # MAIN-world JS：从 React fiber 取 Redux store（幂等，缓存到 window.__STORE__）
    _STORE_JS = r"""(function(){
      if (window.__STORE__ && window.__STORE__.getState) return window.__STORE__;
      var root=document.querySelector('#root')||document.body;
      var key=null, ks=Object.keys(root);
      for (var i=0;i<ks.length;i++){
        if (ks[i].indexOf('__reactContainer')===0||ks[i].indexOf('__reactFiber')===0){key=ks[i];break;}
      }
      if (!key) return null;
      var f=root[key]; if (f && f.current) f=f.current;
      var seen=new Set(), stack=[f], store=null, guard=0;
      while (stack.length && !store && guard++ < 4000) {
        var n=stack.pop();
        if(!n||typeof n!=='object'||seen.has(n))continue; seen.add(n);
        var cands=[n.stateNode, n.memoizedProps, n.memoizedState];
        for (var j=0;j<cands.length && !store;j++){
          var o=cands[j]; if(!o||typeof o!=='object')continue;
          if (typeof o.dispatch==='function' && typeof o.getState==='function') store=o;
          else if (o.store && typeof o.store.getState==='function') store=o.store;
        }
        if(n.child)stack.push(n.child);
        if(n.sibling)stack.push(n.sibling);
      }
      window.__STORE__=store;
      return store;
    })()"""

    async def _ui_combo(self, route: str, args: dict, timeout: float) -> dict:
        t0 = time.time()
        pa = {k: v for k, v in args.items() if k in ("clientId", "tabId")}
        try:
            # ---------------- P0：对象作用域 ----------------
            if route in ("bridge.objectList", "bridge.objectCode"):
                js = r"""(function(){
                  var store=(%s);
                  if(!store) return JSON.stringify({error:'no store'});
                  var th=store.getState().theatre_state||{};
                  function ent(id, kind){
                    var bag=(kind==='actor')?th.actors:(kind==='scene'?th.scenes:th.styles);
                    var o=(bag||{})[id];
                    if(!o)return {id:id, kind:kind};
                    var nm=o.name||o.title||o.work_name||'';
                    return {id:id, kind:kind, name:String(nm).slice(0,24)};
                  }
                  var out={current_entity:th.current_entity||null, current_scene:th.current_scene||null,
                           objects:[]};
                  Object.keys(th.actors||{}).forEach(function(id){out.objects.push(ent(id,'actor'));});
                  Object.keys(th.scenes||{}).forEach(function(id){out.objects.push(ent(id,'scene'));});
                  Object.keys(th.styles||{}).forEach(function(id){out.objects.push(ent(id,'style'));});
                  out.objects.forEach(function(o){
                    o.selected=(o.id===th.current_entity||o.id===th.current_scene);
                  });
                  return JSON.stringify(out);
                })()""" % self._STORE_JS
                data = await self._eval_json(pa, js, timeout)
                if route == "bridge.objectList":
                    return {"ok": True, "result": data,
                            "ms": int((time.time() - t0) * 1000)}
                # objectCode：加全局/可见块数（两个独立 eval，避免一个失败拖垮全部）
                extra = await self._eval_json(pa, r"""(function(){
                  var ws=window.Blockly&&window.Blockly.mainWorkspace;
                  var vis=0;
                  document.querySelectorAll('g.blocklyDraggable').forEach(function(g){
                    var r=g.getBoundingClientRect(); if(r.width>4&&r.height>4)vis++;
                  });
                  return JSON.stringify({global_blocks:ws?ws.get_all_blocks().length:-1,
                                         visible_svg_blocks:vis});
                })()""", timeout)
                data.update(extra)
                # current_entity / current_scene 会同时有值，必须分开暴露，不能只取第一个 selected
                eid = data.get("current_entity")
                sid = data.get("current_scene")
                cur = next((o for o in data.get("objects", [])
                            if o.get("id") == eid and o.get("kind") == "actor"), None)
                if not cur:
                    cur = next((o for o in data.get("objects", [])
                                if o.get("id") == sid and o.get("kind") == "scene"), None)
                data["current"] = cur
                data["active_entity"] = next(
                    (o for o in data.get("objects", []) if o.get("id") == eid), None)
                data["active_scene"] = next(
                    (o for o in data.get("objects", []) if o.get("id") == sid), None)
                if cur:
                    data["hint"] = ("当前对象「%s」；global_blocks 是全部对象的总和，"
                                    "不等于当前对象的代码数。切对象后代码区变空≠代码丢失。"
                                    % cur.get("name", cur.get("id", "")))
                else:
                    data["hint"] = "没有选中对象；global_blocks 是全部对象的总和。"
                return {"ok": True, "result": data,
                        "ms": int((time.time() - t0) * 1000)}

            if route == "bridge.objectSelect":
                want = args.get("name") or args.get("uuid") or ""
                kind = (args.get("kind") or "").lower()
                if not want:
                    raise RuntimeError("objectSelect 需要 name 或 uuid")
                js = r"""(function(){
                  var store=(%s);
                  if(!store) return JSON.stringify({error:'no store'});
                  var want=%s, kind=%s;
                  var th=store.getState().theatre_state||{};
                  var bags=[['actor',th.actors],['scene',th.scenes],['style',th.styles]];
                  var found=null;
                  for(var i=0;i<bags.length && !found;i++){
                    if(kind && bags[i][0]!==kind) continue;
                    var bag=bags[i][1]||{};
                    for(var id in bag){
                      var o=bag[id]; if(!o)continue;
                      var nm=String(o.name||o.title||o.work_name||'');
                      if(id===want || nm===want){
                        found={id:id, kind:bags[i][0], name:nm};
                        break;
                      }
                    }
                  }
                  if(!found) return JSON.stringify({ok:false, error:'对象未找到', want:want});
                  // 真触发 Redux：dispatch 切换 current_entity / current_scene
                  try {
                    var act={type:'SET_CURRENT_ENTITY', payload:found.id};
                    if(found.kind==='scene') act={type:'SET_CURRENT_SCENE', payload:found.id};
                    store.dispatch(act);
                  } catch(e) {
                    return JSON.stringify({ok:false, error:'dispatch 失败: '+e.message, obj:found});
                  }
                  return JSON.stringify({ok:true, obj:found});
                })()""" % (self._STORE_JS, json.dumps(want), json.dumps(kind))
                data = await self._eval_json(pa, js, timeout)
                await asyncio.sleep(0.6)
                after = await self._eval_json(pa, r"""(function(){
                  var store=window.__STORE__;
                  var th=store?store.getState().theatre_state||{}:{};
                  return JSON.stringify({current_entity:th.current_entity||null,
                                         current_scene:th.current_scene||null});
                })()""", timeout)
                data["after"] = after
                data["ok"] = bool(data.get("ok")) and (
                    after.get("current_entity") == data.get("obj", {}).get("id")
                    or after.get("current_scene") == data.get("obj", {}).get("id"))
                return {"ok": data["ok"], "result": data,
                        "ms": int((time.time() - t0) * 1000)}

            # ---------------- P1：背景 ----------------
            if route in ("bridge.backgroundInfo", "bridge.backgroundNew"):
                info = await self._eval_json(pa, r"""(function(){
                  var store=(%s);
                  if(!store) return JSON.stringify({error:'no store'});
                  var th=store.getState().theatre_state||{};
                  var sc=(th.scenes||{})[th.current_scene]||{};
                  var sid=sc.current_style_id||((sc.styles||[])[0]);
                  var st=(th.styles||{})[sid]||{};
                  var cdn=String(st.cdn_url||'');
                  var decoded=(function(){try{return decodeURIComponent(cdn);}catch(e){return cdn;}})();
                  // cdn_url 为空 = 没有背景图 = 编辑器默认白底（实测舞台像素绝大多数为纯白）
                  var noImage = !cdn || cdn.trim().length === 0;
                  var whiteByName = /白色背景|white.?background|white_bg/i.test(decoded);
                  return JSON.stringify({scene_id:th.current_scene, scene_name:sc.name||'',
                    style_id:sid, style_name:st.name||'', cdn_url:cdn,
                    is_white: noImage || whiteByName,
                    white_source: noImage ? 'default_no_image' : (whiteByName ? 'white_asset' : 'no'),
                    style_count:(sc.styles||[]).length});
                })()""" % self._STORE_JS, timeout)
                if route == "bridge.backgroundInfo":
                    return {"ok": True, "result": info, "ms": int((time.time()-t0)*1000)}
                # backgroundNew：已白则幂等返回
                if info.get("is_white"):
                    return {"ok": True, "result": dict(info, action="already_white"),
                            "ms": int((time.time()-t0)*1000)}
                # 非白：尝试通过素材库设白色背景（保守：返回指引，不盲点）
                return {"ok": False, "result": dict(info,
                    action="need_manual", hint="当前背景非纯白；需在素材库选『白色背景』，"
                    "本工具暂不自动操作素材库以免误改作品"),
                    "ms": int((time.time()-t0)*1000)}

            if route == "bridge.saveVerified":
                pos = await self._click_text(pa, "保存", timeout)
                toast = None
                for _ in range(8):
                    await asyncio.sleep(0.6)
                    toast = await self._eval_json(pa, r"""(function(){
                      var t=[];document.querySelectorAll('[class*="snackbar"],[class*="toast"]').forEach(function(e){
                        var s=(e.textContent||'').trim(); if(s) t.push(s.slice(0,20));});
                      return JSON.stringify(t);})()""", timeout)
                    if any("已保存" in s for s in toast):
                        break
                wid = await self._eval_json(pa, "location.hash", timeout)
                ok = bool(toast and any("已保存" in s for s in toast))
                return {"ok": ok, "result": {"toast": toast, "workId": wid, "btn": pos},
                        "ms": int((time.time() - t0) * 1000)}

            if route == "bridge.actorAdd":
                mode = args.get("mode", "random")
                n0 = await self._eval_json(pa,
                    "document.querySelectorAll('[class*=\"actor_item\"]').length", timeout)
                label = {"random": "随机一个", "upload": "电脑上传", "asset": "挑素材",
                         "draw": "自己画"}.get(mode)
                if not label:
                    raise RuntimeError(f"未知 mode: {mode}")
                # 1) 点「添加角色」（该按钮只吃合成事件，且必须经 elementFromPoint 命中 SVG）
                opened = False
                for _ in range(4):
                    try:
                        await self._click_text(pa, "添加角色", timeout, synthetic=True)
                    except RuntimeError:
                        raise RuntimeError("找不到「添加角色」按钮")
                    await asyncio.sleep(0.8)
                    vis = await self._eval_json(pa, r"""(function(){
                      var n = 0;
                      document.querySelectorAll('[class*="page_btn_item"]').forEach(function(e){
                        if (getComputedStyle(e).visibility === 'visible') n++; });
                      return n;})()""", timeout)
                    if vis >= 3:
                        opened = True
                        break
                if not opened:
                    raise RuntimeError("点了「添加角色」但菜单没弹出")
                # 2) 点菜单项（同样只吃合成事件）
                await self._click_text(pa, label, timeout, synthetic=True)
                new_name = None
                n1 = n0
                for _ in range(12):
                    await asyncio.sleep(0.7)
                    n1 = await self._eval_json(pa,
                        "document.querySelectorAll('[class*=\"actor_item\"]').length", timeout)
                    if n1 > n0:
                        new_name = await self._eval_json(pa, r"""(function(){
                          var a = document.querySelectorAll('[class*="actor_item"]');
                          var l = a[a.length-1];
                          var i = l.querySelector('input');
                          return i ? i.value : (l.textContent||'').trim().slice(0,16);
                        })()""", timeout)
                        break
                # draw 模式不会立即 +1（进画板），单独判定
                if mode == "draw":
                    painter = await self._eval_json(pa,
                        "!!document.querySelector('[class*=\"Painter-module\"]')", timeout)
                    return {"ok": painter, "result": {"mode": mode, "painterOpen": painter,
                            "note": "画板已打开。画完点右下「确认添加」关闭。警告：画板期间工作区查询会变 0，曾观测到积木丢失，慎用"},
                            "ms": int((time.time() - t0) * 1000)}
                return {"ok": new_name is not None,
                        "result": {"mode": mode, "before": n0, "after": n1, "newName": new_name},
                        "ms": int((time.time() - t0) * 1000)}

            if route == "bridge.actorRemove":
                items = await self._eval_json(pa, r"""
(function(){
  return JSON.stringify(
    Array.prototype.map.call(
      document.querySelectorAll('[class*="actor_item"]'),
      function(e, i) {
        var r = e.getBoundingClientRect();
        var inp = e.querySelector('input');
        return { i: i, name: inp ? inp.value : (e.textContent || '').trim().slice(0, 16),
                 x: Math.round(r.left), y: Math.round(r.top),
                 w: Math.round(r.width), h: Math.round(r.height) };
      }
    )
  );
})()
""", timeout)
                if not items:
                    return {"ok": False, "error": "没有角色可删", "ms": int((time.time()-t0)*1000)}
                target = None
                if args.get("name"):
                    target = next((it for it in items if it["name"] == args["name"]), None)
                elif args.get("index") is not None:
                    target = items[int(args["index"])] if int(args["index"]) < len(items) else None
                else:
                    target = items[-1]
                if not target:
                    return {"ok": False, "error": "目标角色不存在", "ms": int((time.time()-t0)*1000)}
                # hover 触发删除图标
                await self.call("kitten_cdp_drag", dict(pa,
                    **{"from": {"x": target["x"] + target["w"]//2, "y": target["y"] + target["h"]//2},
                       "to": {"x": target["x"] + target["w"]//2, "y": target["y"] + target["h"]//2},
                       "steps": 2}), timeout)
                await asyncio.sleep(0.5)
                icon = await self._eval_json(pa, r"""(function(){
                  var items = document.querySelectorAll('[class*="actor_item"]');
                  var del = document.querySelectorAll('[class*="delete_icon"]');
                  var e = del[del.length-1];
                  if (!e) return 'null';
                  var r = e.getBoundingClientRect();
                  return JSON.stringify([Math.round(r.left+r.width/2), Math.round(r.top+r.height/2)]);
                })()""", timeout)
                if not icon:
                    return {"ok": False, "error": "删除图标没出现（hover 失败）", "ms": int((time.time()-t0)*1000)}
                await self.call("kitten_cdp_click", dict(pa, x=icon[0], y=icon[1]), timeout)
                await asyncio.sleep(0.6)
                # 确认弹窗：按钮文本是 i18n key（sprites/delete/delete），不能用中文文本定位。
                # 实测用 [class*=confirm_btn_text] 定位，右侧那个是删除（左侧是取消）。
                confirmed = False
                dlg = await self._eval_json(pa, r"""(function(){
                  var st=window.__STORE__&&window.__STORE__.getState&&window.__STORE__.getState();
                  return (st && st.dialog_state && st.dialog_state.display &&
                          st.dialog_state.display.confirm) ? 'open' : 'none';
                })()""", timeout)
                if dlg == 'open':
                    pos = await self._eval_json(pa, r"""(function(){
                      var b=[].slice.call(document.querySelectorAll('[class*="confirm_btn_text"]'));
                      if(!b.length) return 'null';
                      var e=b[b.length-1], r=e.getBoundingClientRect();
                      return JSON.stringify([Math.round(r.left+r.width/2), Math.round(r.top+r.height/2)]);
                    })()""", timeout)
                    if pos:
                        await self.call("kitten_cdp_click", dict(pa, x=pos[0], y=pos[1]), timeout)
                        confirmed = True
                await asyncio.sleep(0.8)
                n_after = await self._eval_json(pa,
                    "document.querySelectorAll('[class*=\"actor_item\"]').length", timeout)
                names = await self._eval_json(pa, r"""(function(){
                  var o=[];document.querySelectorAll('[class*="actor_item"] input').forEach(function(i){
                    o.push(i.value);});return o;})()""", timeout)
                removed = target["name"] not in (names or [])
                return {"ok": removed, "result": {"removed": target["name"], "left": n_after,
                        "names": names, "confirmed": confirmed},
                        "ms": int((time.time()-t0)*1000)}

            if route == "bridge.actorRename":
                name = args.get("name") or ""
                if not name:
                    return {"ok": False, "error": "缺 name", "ms": 0}
                await self.call("kitten_type", dict(pa,
                    selector="[class*='properties_panel'] input", text=name), timeout)
                got = await self._eval_json(pa, r"""(function(){
                  var p = document.querySelector('[class*="properties_panel"]');
                  var i = p ? p.querySelector('input') : null;
                  return i ? i.value : 'null';
                })()""", timeout)
                return {"ok": got == name, "result": {"got": got, "want": name},
                        "ms": int((time.time()-t0)*1000)}

            if route == "bridge.extEnable":
                name = args.get("name") or ""
                if not name:
                    return {"ok": False, "error": "缺 name", "ms": 0}
                cats_before = await self._eval_json(pa, r"""(function(){
                  var a=[];document.querySelectorAll('.blocklyTreeLabel').forEach(function(e){
                    a.push((e.textContent||'').trim());});
                  return JSON.stringify(a);})()""", timeout)
                # 工具箱底部按钮 → 打开积木实验室
                btn = await self._eval_json(pa, r"""(function(){
                  var els = document.querySelectorAll('[class*="icon_container_in_code_book"]');
                  for (var i=0;i<els.length;i++){ var r = els[i].getBoundingClientRect();
                    if (r.top > 400) return JSON.stringify([Math.round(r.left+r.width/2), Math.round(r.top+r.height/2)]); }
                  return 'null';})()""", timeout)
                if not btn:
                    raise RuntimeError("找不到积木实验室入口按钮")
                await self.call("kitten_cdp_click", dict(pa, x=btn[0], y=btn[1]), timeout)
                for _ in range(8):
                    await asyncio.sleep(0.5)
                    try:
                        await self._click_text(pa, name, timeout)
                        break
                    except RuntimeError:
                        continue
                else:
                    raise RuntimeError(f"扩展面板里没找到「{name}」")
                await asyncio.sleep(0.6)
                await self._click_text(pa, "确认添加", timeout)
                new_cats = None
                for _ in range(10):
                    await asyncio.sleep(0.6)
                    cats_now = await self._eval_json(pa, r"""(function(){
                      var a=[];document.querySelectorAll('.blocklyTreeLabel').forEach(function(e){
                        a.push((e.textContent||'').trim());});
                      return JSON.stringify(a);})()""", timeout)
                    added = [c for c in cats_now if c not in cats_before]
                    if added:
                        new_cats = added
                        break
                return {"ok": bool(new_cats),
                        "result": {"before": cats_before, "added": new_cats},
                        "ms": int((time.time()-t0)*1000)}

            if route == "bridge.publishProbe":
                pos = await self._click_text(pa, "发布", timeout)
                fields = None
                for _ in range(8):
                    await asyncio.sleep(0.5)
                    fields = await self._eval_json(pa, r"""(function(){
                      var dlg = null;
                      document.querySelectorAll('div').forEach(function(e){
                        var r = e.getBoundingClientRect();
                        if (r.width > 400 && r.height > 200 && /publish|dialog|modal/i.test(String(e.className))) dlg = e;
                      });
                      if (!dlg) return 'null';
                      var inputs = [];
                      dlg.querySelectorAll('input,textarea').forEach(function(i){
                        var r = i.getBoundingClientRect();
                        inputs.push({tag: i.tagName, ph: i.placeholder||'', v: (i.value||'').slice(0,20),
                                     cls: String(i.className).slice(0,30)});
                      });
                      var btns = [];
                      dlg.querySelectorAll('button').forEach(function(b){
                        var s = (b.textContent||'').trim().slice(0,10); if (s) btns.push(s);
                      });
                      return JSON.stringify({inputs: inputs.slice(0,8), buttons: btns.slice(0,8)});
                    })()""", timeout)
                    if fields:
                        break
                # 关闭对话框（Esc 两连，多数弹窗吃这个）
                await self.call("kitten_press", dict(pa, key="Escape"), timeout)
                await asyncio.sleep(0.4)
                await self.call("kitten_press", dict(pa, key="Escape"), timeout)
                return {"ok": fields is not None, "result": {"fields": fields},
                        "ms": int((time.time()-t0)*1000)}

            return {"ok": False, "error": f"未实现的组合工具: {route}", "ms": int((time.time()-t0)*1000)}
        except Exception as e:
            return {"ok": False, "error": f"{route}: {e}", "ms": int((time.time()-t0)*1000)}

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
        res = await bridge.call(tool, args, float(body.get("timeout", 60)))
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
