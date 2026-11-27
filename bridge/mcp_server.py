"""Kitten4 Agent Bridge - MCP server (stdio)
任何支持 MCP 的 Agent（Claude Code / Cursor / Cline / WorkBuddy ...）都能直接用。

  python mcp_server.py

MCP 客户端配置示例：
  {
    "mcpServers": {
      "kitten4": {
        "command": "python",
        "args": ["<绝对路径>/bridge/mcp_server.py"]
      }
    }
  }
"""
from __future__ import annotations

import http.client
import json
import os
import sys
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from kitten_bridge import TOOLS  # noqa: E402

HTTP_BASE = os.environ.get("K4_BRIDGE_HTTP", "http://127.0.0.1:8766")
SHOT_DIR = os.path.join(HERE, "_shots")

# 注意：绝不能用 urllib/requests 打 127.0.0.1 ——
# 本机若配了 HTTP_PROXY，回环请求会被送去代理导致必定超时。统一走 http.client 直连。
_HOST, _PORT = "127.0.0.1", 8766
if HTTP_BASE.startswith("http://"):
    _hp = HTTP_BASE[len("http://"):].split("/")[0]
    _HOST, _, _PORT_S = _hp.partition(":")
    _PORT = int(_PORT_S or 8766)

NUM = {"x", "y", "steps", "index", "limit", "timeout", "frameId", "tabId"}
BOOL = {"full", "dbl", "ctrl", "shift", "alt", "meta"}
OBJ = {"from", "to"}


def schema_for(name: str) -> dict:
    args = TOOLS[name]["args"]
    props: dict[str, dict] = {}
    for k, desc in args.items():
        t = "number" if k in NUM else "boolean" if k in BOOL else "object" if k in OBJ else "string"
        props[k] = {"type": t, "description": desc}
    return {"type": "object", "properties": props, "additionalProperties": True}


def tool_list() -> list[dict]:
    return [
        {"name": n, "description": t["desc"], "inputSchema": schema_for(n)}
        for n, t in TOOLS.items()
    ]


def _request(method: str, path: str, body: bytes | None, timeout: float) -> tuple[int, bytes]:
    conn = http.client.HTTPConnection(_HOST, _PORT, timeout=timeout)
    headers = {"Content-Type": "application/json"} if body else {}
    try:
        conn.request(method, path, body, headers)
        resp = conn.getresponse()
        return resp.status, resp.read()
    finally:
        try:
            conn.close()
        except Exception:
            pass


def post(path: str, payload: dict, timeout: float = 60) -> dict:
    try:
        status, raw = _request("POST", path, json.dumps(payload).encode(), timeout)
        return json.loads(raw.decode("utf-8", "replace"))
    except Exception as exc:
        return {"ok": False, "error": f"桥未启动或不可达 ({_HOST}:{_PORT}): {exc}"}


def get_bytes(path: str, timeout: float = 60) -> tuple[bool, bytes | str]:
    try:
        status, raw = _request("GET", path, None, timeout)
        if status >= 400:
            return False, raw.decode("utf-8", "replace")
        return True, raw
    except Exception as exc:
        return False, f"桥未启动或不可达: {exc}"


def call_tool(name: str, args: dict) -> tuple[str, bool]:
    if name == "kitten_screenshot":
        full = bool(args.get("full"))
        ok, body = get_bytes(f"/screenshot?full={1 if full else 0}")
        if not ok:
            return str(body)[:500], True
        os.makedirs(SHOT_DIR, exist_ok=True)
        fp = os.path.join(SHOT_DIR, f"shot_{int(time.time()*1000)}.png")
        with open(fp, "wb") as fh:
            fh.write(body)
        return f"截图已保存：{fp}（{len(body)} 字节）\n可直接用你的图片读取工具打开这个路径。", False

    if name == "kitten_caps" or name == "kitten_page_state":
        res = post("/call", {"tool": name, "args": args})
        if res.get("ok") and "result" in res and res["result"] is not None:
            return json.dumps(res["result"], ensure_ascii=False, indent=2), False
        return json.dumps(res, ensure_ascii=False), True

    res = post("/call", {"tool": name, "args": args, "timeout": args.get("timeout", 30)})
    if not res.get("ok"):
        return json.dumps(res, ensure_ascii=False), True
    out = res.get("result")
    text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)
    if len(text) > 60000:
        text = text[:60000] + f"\n…已截断（原始 {len(text)} 字符）"
    return f"{text}\n[{res.get('ms')}ms]", False


def send(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def handle(req: dict) -> None:
    mid = req.get("id")
    method = req.get("method")
    params = req.get("params") or {}

    if mid is None:  # notification
        return

    if method == "initialize":
        send({"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": params.get("protocolVersion", "2025-03-26"),
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "kitten4-agent", "version": "0.2.0"},
        }})
        return

    if method == "tools/list":
        send({"jsonrpc": "2.0", "id": mid, "result": {"tools": tool_list()}})
        return

    if method == "tools/call":
        name = params.get("name") or ""
        args = params.get("arguments") or {}
        if name not in TOOLS:
            send({"jsonrpc": "2.0", "id": mid,
                  "result": {"content": [{"type": "text", "text": f"未知工具: {name}"}], "isError": True}})
            return
        text, is_err = call_tool(name, args)
        send({"jsonrpc": "2.0", "id": mid,
              "result": {"content": [{"type": "text", "text": text}], "isError": is_err}})
        return

    if method == "ping":
        send({"jsonrpc": "2.0", "id": mid, "result": {}})
        return

    send({"jsonrpc": "2.0", "id": mid,
          "error": {"code": -32601, "message": f"method not found: {method}"}})


def main() -> None:
    sys.stderr.write("[kitten4-mcp] ready (stdio)\n")
    sys.stderr.flush()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        try:
            handle(req)
        except Exception as exc:  # 永不因单条请求崩溃
            mid = req.get("id")
            if mid is not None:
                send({"jsonrpc": "2.0", "id": mid,
                      "error": {"code": -32603, "message": str(exc)}})


if __name__ == "__main__":
    main()
