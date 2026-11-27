"""真实浏览器验证：启动可控 Edge -> 加载扩展 -> 打开 Kitten4 -> 探测 DOM/Blockly。
    python e2e_probe.py
产出：probe/e2e_result.json + probe/e2e_shot.png
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
EXT = os.path.join(HERE, "extension")
PROBE_DIR = os.path.join(HERE, "probe")
UD = os.path.join(PROBE_DIR, "edge_profile")
PY = sys.executable
BASE = "http://127.0.0.1:18766"
HTTP_PORT = 8766
# 本机回环用 http.client 直连：系统里配了 HTTP_PROXY，urllib 会把 127.0.0.1 也送去代理
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

PROBE_JS = r"""
(() => {
  const q = (s) => document.querySelectorAll(s).length;
  const B = window.Blockly;
  const ws = B && (B.mainWorkspace || (B.getMainWorkspace && B.getMainWorkspace()));
  const canvas = document.querySelector('canvas');
  const stageEl = document.querySelector('[class*="stage-container"], [class*="content_stage"]');
  const flyout = document.querySelector('.blocklyFlyout');
  const anyBlock = document.querySelector('g.blocklyDraggable');
  const texts = [...document.querySelectorAll('g.blocklyDraggable text.blocklyText')]
      .slice(0, 25).map(t => (t.textContent || '').trim()).filter(Boolean);
  return {
    url: location.href,
    ready: document.readyState,
    hasBlockly: !!B,
    blocklyKeys: B ? Object.keys(B).slice(0, 40) : [],
    hasWorkspace: !!ws,
    wsKeys: ws ? Object.keys(ws).slice(0, 40) : [],
    wsBlockCount: ws && ws.getAllBlocks ? ws.getAllBlocks().length : null,
    counts: {
      blocklyDraggable: q('g.blocklyDraggable'),
      blocklyText: q('text.blocklyText'),
      blocklyBlockCanvas: q('g.blocklyBlockCanvas'),
      blocklySvg: q('svg.blocklySvg'),
      canvas: q('canvas'),
      iframes: q('iframe'),
      root: q('#root'),
      kittenSvg: q('#kitten_svg')
    },
    flyout: !!flyout,
    stageRect: stageEl ? (r => ({x:Math.round(r.left),y:Math.round(r.top),w:Math.round(r.width),h:Math.round(r.height)}))(stageEl.getBoundingClientRect()) : null,
    canvasRect: canvas ? (r => ({x:Math.round(r.left),y:Math.round(r.top),w:Math.round(r.width),h:Math.round(r.height)}))(canvas.getBoundingClientRect()) : null,
    firstBlockHtml: anyBlock ? anyBlock.outerHTML.slice(0, 600) : null,
    sampleTexts: texts,
    testHook: window.__KITTEN_TEST__ ? Object.keys(window.__KITTEN_TEST__) : null,
    mainInjected: !!window.__K4_MAIN__
  };
})()
"""


def health() -> dict:
    import http.client
    try:
        c = http.client.HTTPConnection("127.0.0.1", HTTP_PORT, timeout=3)
        c.request("GET", "/health")
        return json.loads(c.getresponse().read().decode())
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def call(tool: str, args: dict | None = None, timeout: float = 25) -> dict:
    import http.client
    c = http.client.HTTPConnection("127.0.0.1", HTTP_PORT, timeout=timeout)
    c.request("POST", "/call", json.dumps({"tool": tool, "args": args or {}}),
              {"Content-Type": "application/json"})
    return json.loads(c.getresponse().read().decode())


def main() -> int:
    os.makedirs(PROBE_DIR, exist_ok=True)
    blog = open(os.path.join(PROBE_DIR, "bridge_e2e.log"), "w", encoding="utf-8")
    bridge = subprocess.Popen([PY, os.path.join(HERE, "bridge", "kitten_bridge.py"),
                               "--port", "8765", "--http", "8766"],
                              stdout=blog, stderr=subprocess.STDOUT, text=True)
    result: dict = {"steps": []}

    def step(name: str, ok: bool, detail=None):
        result["steps"].append({"step": name, "ok": ok, "detail": detail})
        print(("PASS " if ok else "FAIL ") + name + ("  " + json.dumps(detail, ensure_ascii=False)[:300] if detail is not None else ""))

    ctx = None
    try:
        h0 = {}
        for _ in range(40):
            h0 = health()
            if h0.get("ok"):
                break
            time.sleep(0.4)
        step("bridge up", h0.get("ok") is True, h0)
        if not h0.get("ok"):
            blog.flush()
            print("--- bridge log ---")
            print(open(os.path.join(PROBE_DIR, "bridge_e2e.log"), encoding="utf-8", errors="replace").read()[:800])

        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        ctx = pw.chromium.launch_persistent_context(
            UD, channel="msedge", headless=False,
            args=[f"--disable-extensions-except={EXT}", f"--load-extension={EXT}",
                  "--no-first-run", "--no-default-browser-check",
                  "--disable-blink-features=AutomationControlled"],
            viewport={"width": 1600, "height": 900},
        )
        step("edge launched", True)

        # 等扩展 SW 起来
        sw = []
        for _ in range(30):
            sw = [w for w in ctx.service_workers]
            if sw:
                break
            time.sleep(0.5)
        step("extension service worker", bool(sw), [w.url for w in sw])

        # 扩展是否连上桥（最硬的证据）
        h = {}
        for _ in range(40):
            h = health()
            if h.get("extension"):
                break
            time.sleep(0.5)
        step("extension -> bridge ws", h.get("extension") is True, h)

        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://kitten4.codemao.cn/", wait_until="domcontentloaded", timeout=60000)
        step("kitten4 opened", True, page.url)

        # 等编辑器渲染出积木
        blocks = 0
        for i in range(60):
            time.sleep(1)
            try:
                blocks = page.evaluate("document.querySelectorAll('g.blocklyDraggable').length")
            except Exception:
                blocks = -1
            if blocks and blocks > 0:
                break
        step("blocks rendered", bool(blocks and blocks > 0), {"count": blocks, "waited_s": i + 1})

        probe = page.evaluate(PROBE_JS)
        result["probe"] = probe
        step("window.Blockly", probe.get("hasBlockly") is True, {"wsKeys": probe.get("wsKeys")})
        step("main world injected", probe.get("mainInjected") is True)
        step("blockly svg blocks", probe["counts"]["blocklyDraggable"] > 0, probe["counts"])
        step("canvas found", probe["counts"]["canvas"] > 0, {"canvasRect": probe.get("canvasRect")})

        shot = os.path.join(PROBE_DIR, "e2e_shot.png")
        page.screenshot(path=shot)
        step("screenshot", os.path.exists(shot), {"path": shot, "bytes": os.path.getsize(shot)})

        # 关掉新手引导弹窗（这是操控前必须清掉的遮挡）
        dismissed = page.evaluate(r"""
        (() => {
          const b = [...document.querySelectorAll('div,span,button,i,svg')]
            .find(e => e.offsetParent && /^(×|✕|x|X)$/.test((e.innerText || e.textContent || '').trim()) && e.getBoundingClientRect().width < 60);
          if (b) { b.click(); return {closed: true, tag: b.tagName, cls: String(b.className && b.className.baseVal !== undefined ? b.className.baseVal : b.className).slice(0,60)}; }
          const img = document.querySelector('[class*="close"]');
          if (img) { img.click(); return {closed: true, tag: img.tagName, cls: 'by-class'}; }
          return {closed: false};
        })()
        """)
        time.sleep(1.2)
        page.screenshot(path=os.path.join(PROBE_DIR, "e2e_shot_clean.png"))
        step("dismiss guide popup", True, dismissed)

        probe2 = page.evaluate(PROBE_JS)
        result["probe_clean"] = probe2
        step("blocks after dismiss", probe2["counts"]["blocklyDraggable"] > 0,
             {"blocks": probe2["counts"]["blocklyDraggable"], "texts": probe2.get("sampleTexts")[:12]})

        # 通过桥调一次真实工具（走完整链路：HTTP -> 桥 -> 扩展 SW -> content -> MAIN）
        try:
            res = call("kitten_page_state")
            result["bridge_call"] = res
            step("bridge -> extension -> page", res.get("ok") is True, res.get("result"))
        except Exception as exc:
            step("bridge -> extension -> page", False, str(exc))

        # 再调一次 caps（MAIN world）
        try:
            res = call("kitten_caps")
            result["caps"] = res
            step("main.caps via bridge", res.get("ok") is True, res.get("result") or res.get("error"))
        except Exception as exc:
            step("main.caps via bridge", False, str(exc))

    except Exception as exc:
        step("fatal", False, f"{type(exc).__name__}: {exc}")
    finally:
        try:
            if ctx:
                ctx.close()
        except Exception:
            pass
        bridge.terminate()
        try:
            bridge.communicate(timeout=5)
        except Exception:
            bridge.kill()

    with open(os.path.join(PROBE_DIR, "e2e_result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)
    ok = sum(1 for s in result["steps"] if s["ok"])
    print(f"\n=== {ok}/{len(result['steps'])} PASS ===")
    return 0 if ok == len(result["steps"]) else 1


if __name__ == "__main__":
    sys.exit(main())
