"""功能验证：不只是读，而是通过工具改变页面状态。
    python func_probe.py
验证链：kitten_blocks 读取 -> 点击工具分类展开 flyout -> CDP 拖积木到画布 -> 积木数增加
"""
from __future__ import annotations

import http.client
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
EXT = os.path.join(HERE, "extension")
PROBE_DIR = os.path.join(HERE, "probe")
UD = os.path.join(PROBE_DIR, "edge_profile")
PY = sys.executable
PORT = 8766
out: dict = {"steps": []}


def call(tool: str, args: dict | None = None, timeout: float = 40) -> dict:
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=timeout)
    c.request("POST", "/call", json.dumps({"tool": tool, "args": args or {}}), {"Content-Type": "application/json"})
    return json.loads(c.getresponse().read().decode())


def step(name: str, ok: bool, detail=None):
    out["steps"].append({"step": name, "ok": ok, "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + "  " + json.dumps(detail, ensure_ascii=False)[:400])


def main() -> int:
    os.makedirs(PROBE_DIR, exist_ok=True)
    blog = open(os.path.join(PROBE_DIR, "bridge_func.log"), "w", encoding="utf-8")
    bridge = subprocess.Popen([PY, os.path.join(HERE, "bridge", "kitten_bridge.py"), "--port", "8765", "--http", "8766"],
                              stdout=blog, stderr=subprocess.STDOUT, text=True)
    ctx = None
    try:
        for _ in range(30):
            try:
                call("kitten_status", timeout=2)
                break
            except Exception:
                time.sleep(0.4)

        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        ctx = pw.chromium.launch_persistent_context(
            UD, channel="msedge", headless=False,
            args=[f"--disable-extensions-except={EXT}", f"--load-extension={EXT}",
                  "--no-first-run", "--no-default-browser-check"],
            viewport={"width": 1600, "height": 900})
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://kitten4.codemao.cn/", wait_until="domcontentloaded", timeout=60000)

        for i in range(60):
            time.sleep(1)
            n = page.evaluate("document.querySelectorAll('g.blocklyDraggable').length")
            if n:
                break
        step("editor ready", n > 0, {"blocks": n, "waited_s": i + 1})

        # 1) 读积木（auto：优先 API）
        r = call("kitten_blocks", {"source": "auto"})
        res = r.get("result") or {}
        step("kitten_blocks(auto)", r.get("ok") is True,
             {"source": res.get("source"), "count": res.get("count") or len(res.get("blocks") or []),
              "first": (res.get("blocks") or [None])[0]})

        # 2) 找左侧工具分类
        cat = call("kitten_dom_query", {"selector": "[class*='category']", "limit": 12})
        step("category query", cat.get("ok") is True, {"total": (cat.get("result") or {}).get("total")})

        # 3) 找左侧分类图标（文字为「事件/控制/动作…」），用 CDP 真实点击展开 flyout
        before = page.evaluate("document.querySelectorAll('.blocklyFlyout g.blocklyDraggable').length")
        clicked = page.evaluate(r"""
        (() => {
          const names = ['事件','控制','动作','外观','声音'];
          const all = [...document.querySelectorAll('div,li,span,a,button')];
          const cands = all.filter(e => {
            if (!e.offsetParent) return false;
            const t = (e.innerText || '').trim();
            const r = e.getBoundingClientRect();
            return names.includes(t) && r.width > 4 && r.width < 160 && r.height < 90;
          });
          if (!cands.length) return {n: 0};
          const el = cands[0], r = el.getBoundingClientRect();
          return {n: cands.length, x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2),
                  tag: el.tagName, cls: String(el.className && el.className.baseVal !== undefined ? el.className.baseVal : el.className).slice(0, 80),
                  text: (el.innerText || '').trim()};
        })()
        """)
        if clicked.get("n"):
            c = call("kitten_cdp_click", {"x": clicked["x"], "y": clicked["y"]})
            clicked["cdp"] = c.get("ok")
        time.sleep(1.8)
        after = page.evaluate("document.querySelectorAll('.blocklyFlyout g.blocklyDraggable').length")
        step("click category -> flyout", after > before, {"before": before, "after": after, "clicked": clicked})

        # 4) 用桥的 CDP 拖拽，把 flyout 里第一个积木拖到画布空白
        fly = call("kitten_blocks", {"source": "flyout"})
        fblocks = (fly.get("result") or {}).get("blocks") or []
        step("kitten_blocks(flyout)", len(fblocks) > 0, {"count": len(fblocks), "first": fblocks[0] if fblocks else None})

        dragged = None
        if fblocks:
            src = fblocks[0].get("rect")
            # 画布右侧空白处
            dst = {"x": src["x"] + 520, "y": src["y"] + 260}
            n_before = page.evaluate("document.querySelectorAll('.blocklyWorkspace g.blocklyDraggable').length")
            d = call("kitten_cdp_drag", {"from": {"x": src["x"] + 12, "y": src["y"] + 12}, "to": dst, "steps": 28})
            time.sleep(1.2)
            n_after = page.evaluate("document.querySelectorAll('.blocklyWorkspace g.blocklyDraggable').length")
            dragged = {"ok": d.get("ok"), "before": n_before, "after": n_after, "from": src, "to": dst}
            step("cdp drag block into canvas", d.get("ok") is True and n_after > n_before, dragged)

        page.screenshot(path=os.path.join(PROBE_DIR, "func_shot.png"))
        step("screenshot", True, {"path": os.path.join(PROBE_DIR, "func_shot.png")})

        # 5) 再读一次积木，确认新增
        r2 = call("kitten_blocks", {"source": "dom"})
        step("blocks after drag", r2.get("ok") is True,
             {"count": len((r2.get("result") or {}).get("blocks") or [])})

        # 6) 舞台截图（内建钩子）
        st = call("kitten_stage_rect")
        step("stage rect", st.get("ok") is True, st.get("result"))

    except Exception as exc:
        step("fatal", False, f"{type(exc).__name__}: {exc}")
    finally:
        try:
            if ctx:
                ctx.close()
        except Exception:
            pass
        bridge.terminate()
        blog.close()

    with open(os.path.join(PROBE_DIR, "func_result.json"), "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=2)
    ok = sum(1 for s in out["steps"] if s["ok"])
    print(f"\n=== {ok}/{len(out['steps'])} PASS ===")
    return 0 if ok == len(out["steps"]) else 1


if __name__ == "__main__":
    sys.exit(main())
