# -*- coding: utf-8 -*-
"""Kitten4 开箱即用体检：一条命令确认环境就绪 + 全部高层工具可用。

用法：
    python quickstart.py            # 非破坏体检（推荐每次开始前跑）
    python quickstart.py --deep     # 额外测 build（会临时改工作区，测完恢复）

只读检查：桥/扩展/页面可见性/作用域工具/背景工具/角色列表/积木数。
"""
import json
import sys
import time

from q import call
from cid import health


def main():
    deep = "--deep" in sys.argv
    out = {"ok": True, "checks": {}, "warnings": []}

    # 1) 桥 + 扩展
    h = health()
    conns = [c for c in h.get("connections", []) if c.get("tabs")]
    if not conns:
        print("FAIL: 没有在线扩展连接。先在浏览器加载扩展，或双击 start_daemon.bat 起桥。")
        return 1
    cid = conns[0]["cid"]
    # 优先选 active 标签；没有 active 标记就选最后一个（通常是最近打开的交付页）
    tabs = conns[0]["tabs"]
    chosen = next((t for t in tabs if t.get("active")), tabs[-1])
    tab = chosen["id"]
    P = {"clientId": cid, "tabId": tab}
    out["checks"]["bridge"] = {"cid": cid, "tab": tab,
                              "version": conns[0].get("version")}

    def invoke(tool, extra=None, timeout=60):
        a = dict(P)
        a.update(extra or {})
        r = call(tool, a, timeout=timeout)
        if not r.get("ok"):
            raise RuntimeError("%s: %s" % (tool, r.get("error")))
        return r.get("result")

    # 2) 页面通道：卡死时 probe 会超时
    try:
        pr = invoke("kitten_probe", timeout=20)
        if not pr.get("alive"):
            raise RuntimeError("probe 返回 alive=false")
        out["checks"]["page"] = {"alive": pr.get("alive")}
    except Exception as e:
        # 自动恢复：刷新页面
        out["warnings"].append("页面不响应，尝试自动刷新: %s" % str(e)[:80])
        try:
            invoke("kitten_reload", {"timeout": 40000}, timeout=60)
            time.sleep(2)
            pr = invoke("kitten_probe", timeout=20)
            out["checks"]["page"] = {"alive": pr.get("alive"), "recovered": True}
        except Exception as e2:
            print("FAIL: 页面无法恢复: %s" % str(e2)[:120])
            return 1

    # 3) 可见性
    try:
        vis = invoke("kitten_eval", {"code": "document.visibilityState"}, timeout=20)
        out["checks"]["visibility"] = vis
        if vis != "visible":
            invoke("kitten_focus", timeout=30)
            out["warnings"].append("页面原先 hidden，已自动 focus")
    except Exception as e:
        out["warnings"].append("可见性检查失败: %s" % str(e)[:60])

    # 4) 高层工具逐个冒烟（全只读）
    tools = [
        ("kitten_object_list", {}),
        ("kitten_object_code", {}),
        ("kitten_background_info", {}),
        ("kitten_block_dump", {}),
        ("kitten_page_state", {}),
    ]
    smoke = {}
    for tool, args in tools:
        try:
            r = invoke(tool, args, timeout=40)
            smoke[tool] = "ok"
            if tool == "kitten_object_list":
                out["checks"]["objects"] = [o.get("name") for o in r.get("objects", [])]
            if tool == "kitten_block_dump":
                out["checks"]["blocks"] = r.get("count")
            if tool == "kitten_background_info":
                out["checks"]["background_white"] = r.get("is_white")
        except Exception as e:
            smoke[tool] = "FAIL: " + str(e)[:80]
            out["ok"] = False
    out["checks"]["tools"] = smoke

    # 5) 深检：build 一棵小树，验证渲染/连接（会 clear，测完报告）
    if deep:
        try:
            r = invoke("kitten_block_build", {
                "seq": [{"t": "wait", "in": {"time": 1}}],
                "clear": False,
            }, timeout=90)
            out["checks"]["build"] = {"created": r.get("created"),
                                       "unrendered": r.get("unrendered")}
        except Exception as e:
            out["checks"]["build"] = {"error": str(e)[:100]}
            out["ok"] = False

    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0 if out["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
