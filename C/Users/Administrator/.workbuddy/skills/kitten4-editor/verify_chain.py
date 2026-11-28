"""全链路验收：桥 -> 扩展 -> 页面，以及 MCP stdio。

  python verify_chain.py

前置：常驻 Edge 已启动且扩展已加载（python browser.py start），桥已在跑。
不需要 Playwright —— 纯 HTTP/MCP，就是 Agent 视角。
"""
from __future__ import annotations

import http.client
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
HTTP_PORT = 8766
steps: list[dict] = []


def hp(method: str, path: str, body: dict | None = None, port: int = HTTP_PORT, timeout: float = 30):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    data = json.dumps(body).encode() if body is not None else None
    c.request(method, path, data, {"Content-Type": "application/json"} if data else {})
    r = c.getresponse()
    raw = r.read().decode("utf-8", "replace")
    c.close()
    return json.loads(raw)


def step(name: str, ok: bool, detail=None) -> None:
    steps.append({"step": name, "ok": ok, "detail": detail})
    d = json.dumps(detail, ensure_ascii=False) if not isinstance(detail, str) else detail
    print(("PASS " if ok else "FAIL ") + name + "  " + (d or "")[:300])


def call(tool: str, args: dict | None = None, timeout: float = 30) -> dict:
    return hp("POST", "/call", {"tool": tool, "args": args or {}, "timeout": timeout})


def mcp_session(cmds: list[dict], timeout: float = 30) -> list[dict]:
    """起一个 MCP stdio 子进程，按行发请求，收响应。"""
    p = subprocess.Popen([sys.executable, os.path.join(HERE, "bridge", "mcp_server.py")],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         text=True, encoding="utf-8")
    out = []
    try:
        for c in cmds:
            p.stdin.write(json.dumps(c) + "\n")
            p.stdin.flush()
            line = p.stdout.readline()
            out.append(json.loads(line) if line.strip() else {"error": "empty"})
    finally:
        try:
            p.stdin.close()
            p.wait(timeout=5)
        except Exception:
            p.kill()
    return out


def main() -> int:
    # 1. 桥活着
    h = hp("GET", "/health")
    step("bridge /health", h.get("ok") is True, h)
    step("扩展已连接桥", h.get("extension") is True, {"extension": h.get("extension")})

    # 2. 工具表
    t = hp("GET", "/tools")
    names = [x["name"] for x in t.get("tools", [])]
    step("工具表", t.get("count", 0) >= 22, {"count": t.get("count"), "first6": names[:6]})

    # 3. 页面状态（走 content script）
    ps = call("kitten_page_state")
    step("kitten_page_state（bridge->扩展->content）", ps.get("ok") is True,
         ps.get("result") or ps.get("error"))

    # 4. MAIN world：Blockly 能力
    caps = call("kitten_caps")
    r = caps.get("result") or {}
    step("kitten_caps（MAIN world 注入）", caps.get("ok") is True,
         {"hasBlockly": r.get("hasBlockly") or r.get("blockly"),
          "svgBlocks": r.get("svgBlocks") or r.get("svg_block_count"),
          "keys": (r.get("blocklyKeys") or [])[:6]})
    step("kitten_caps 原始返回", caps.get("ok") is True, r)

    # 5. 读积木（语义层）
    bl = call("kitten_blocks", {"source": "auto"})
    res = bl.get("result") or {}
    blocks = res.get("blocks") or []
    step("kitten_blocks 读积木", bl.get("ok") is True and len(blocks) > 0,
         {"source": res.get("source"), "count": len(blocks),
          "sample": blocks[0] if blocks else None})

    # 6. 截图（走 CDP，返回 base64）
    sh = call("kitten_screenshot", {"full": False}, timeout=45)
    sz = len((sh.get("result") or {}).get("base64") or "")
    step("kitten_screenshot（CDP）", sh.get("ok") is True and sz > 10000, {"base64_len": sz})

    # 7. MCP stdio：任意支持 MCP 的 Agent 的入口
    resps = mcp_session([
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "verify"}}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
         "params": {"name": "kitten_blocks", "arguments": {"source": "auto"}}},
    ])
    step("MCP initialize", resps[0].get("result", {}).get("serverInfo", {}).get("name") == "kitten4-agent",
         resps[0].get("result", {}).get("serverInfo"))
    n_tools = len(resps[1].get("result", {}).get("tools", []))
    step("MCP tools/list", n_tools >= 22, {"tools": n_tools})
    txt = (resps[2].get("result", {}).get("content") or [{}])[0].get("text", "")
    step("MCP tools/call 真实读积木", '"ok": false' not in txt and len(txt) > 20,
         txt[:220])

    ok = sum(1 for s in steps if s["ok"])
    print(f"\n=== {ok}/{len(steps)} PASS ===")
    with open(os.path.join(HERE, "probe", "verify_chain.json"), "w", encoding="utf-8") as fh:
        json.dump({"steps": steps, "at": time.strftime("%Y-%m-%d %H:%M:%S")}, fh, ensure_ascii=False, indent=2)
    return 0 if ok == len(steps) else 1


if __name__ == "__main__":
    sys.exit(main())
