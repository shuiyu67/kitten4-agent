"""探测 Kitten4 左侧积木分类栏的真实 DOM 结构。
    python cat_probe.py
只读不写：打开编辑器 -> 抓左侧区域所有可见元素 -> 点第一个分类 -> 抓 flyout 积木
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


def call(tool: str, args: dict | None = None, timeout: float = 40) -> dict:
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=timeout)
    c.request("POST", "/call", json.dumps({"tool": tool, "args": args or {}}), {"Content-Type": "application/json"})
    return json.loads(c.getresponse().read().decode())


JS_CLOSE_MODAL = r"""
(() => {
  const hits = [];
  for (const e of document.querySelectorAll('div,span,button,a')) {
    const t = (e.innerText || '').trim();
    if (t !== '好的' && t !== '我知道了' && t !== '知道了' && t !== '关闭') continue;
    if (!e.offsetParent) continue;
    const r = e.getBoundingClientRect();
    if (r.width < 10 || r.height < 10) continue;
    hits.push({text: t, x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2),
               w: Math.round(r.width), h: Math.round(r.height), tag: e.tagName});
  }
  return hits;
})()
"""

# 抓 Blockly 树形工具箱的节点
JS_TREE = r"""
(() => {
  const out = [];
  const nodes = document.querySelectorAll('.blocklyTreeNode');
  nodes.forEach((e, i) => {
    const r = e.getBoundingClientRect();
    out.push({i, x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2),
              w: Math.round(r.width), h: Math.round(r.height),
              text: (e.innerText || '').trim().slice(0, 20),
              title: e.getAttribute('title') || '',
              cls: String(e.className).slice(0, 60),
              html: e.outerHTML.slice(0, 260)});
  });
  const icons = [...document.querySelectorAll('.blocklyTreeIcon')].map(e => {
    const r = e.getBoundingClientRect();
    const cs = getComputedStyle(e);
    return {x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2),
            bg: cs.backgroundImage.slice(0, 90), cls: String(e.className).slice(0, 60)};
  });
  return {nodes: out, icons: icons.slice(0, 20), count: out.length,
          treeCls: [...new Set([...document.querySelectorAll('[class*=blocklyTree]')]
                     .map(e => String(e.className).split(' ')[0]))].slice(0, 20)};
})()
"""


def main() -> int:
    os.makedirs(PROBE_DIR, exist_ok=True)
    blog = open(os.path.join(PROBE_DIR, "bridge_cat.log"), "w", encoding="utf-8")
    bridge = subprocess.Popen([PY, os.path.join(HERE, "bridge", "kitten_bridge.py"), "--port", "8765", "--http", "8766"],
                              stdout=blog, stderr=subprocess.STDOUT, text=True)
    ctx = None
    res = {}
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

        n = 0
        for i in range(60):
            time.sleep(1)
            n = page.evaluate("document.querySelectorAll('g.blocklyDraggable').length")
            if n:
                break
        time.sleep(2)

        tree = page.evaluate(JS_TREE)
        res["tree"] = tree
        print(f"=== blocklyTreeNode {tree['count']} 个，tree 类名 {tree['treeCls']} ===")
        for it in tree["nodes"]:
            print(f"  [{it['i']}] x={it['x']:4d} y={it['y']:4d} {it['w']:3d}x{it['h']:3d} "
                  f"text={it['text']!r} title={it['title']!r} cls={it['cls'][:40]!r}")
        print("--- 节点 HTML ---")
        for it in tree["nodes"][:3]:
            print("  ", it["html"].replace("\n", " ")[:240])
        print("--- 图标背景 ---")
        for ic in tree["icons"][:12]:
            print(f"  x={ic['x']} y={ic['y']} bg={ic['bg']!r} cls={ic['cls'][:40]!r}")

        # 关新手引导弹窗
        hits = page.evaluate(JS_CLOSE_MODAL)
        res["modal_buttons"] = hits
        print(f"\n=== 弹窗按钮 === {hits}")
        if hits:
            call("kitten_cdp_click", {"x": hits[0]["x"], "y": hits[0]["y"]})
            time.sleep(1.2)

        # 依次点第 2、第 3 个节点，看 flyout 里有什么
        res["probes"] = []
        for idx in (1, 2):
            if idx >= len(tree["nodes"]):
                continue
            t = tree["nodes"][idx]
            call("kitten_cdp_click", {"x": t["x"], "y": t["y"]})
            time.sleep(1.6)
            fb = call("kitten_blocks", {"source": "flyout"})
            blocks = (fb.get("result") or {}).get("blocks") or []
            res["probes"].append({"idx": idx, "at": {"x": t["x"], "y": t["y"]}, "count": len(blocks),
                                  "blocks": blocks[:14]})
            print(f"\n=== 点节点[{idx}] @{t['x']},{t['y']} -> flyout {len(blocks)} 块 ===")
            for b in blocks[:14]:
                print(f"  type={b.get('type')!r} text={b.get('text')!r} rect={b.get('rect')}")

        page.screenshot(path=os.path.join(PROBE_DIR, "cat_shot.png"))
        res["screenshot"] = os.path.join(PROBE_DIR, "cat_shot.png")
    except Exception as exc:
        res["error"] = f"{type(exc).__name__}: {exc}"
        print("FATAL", res["error"])
    finally:
        try:
            if ctx:
                ctx.close()
        except Exception:
            pass
        bridge.terminate()
        blog.close()

    with open(os.path.join(PROBE_DIR, "cat_result.json"), "w", encoding="utf-8") as fh:
        json.dump(res, fh, ensure_ascii=False, indent=2)
    print("\nsaved probe/cat_result.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
