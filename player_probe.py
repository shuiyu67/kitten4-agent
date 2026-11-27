"""探测 Kitten4 作品播放页结构（player.codemao.cn）。

  python player_probe.py [workId]

回答三个问题：
  1. 播放页有没有 iframe、跨到什么域
  2. 页内还是 iframe 里有 Blockly / 舞台 canvas / __KITTEN_TEST__
  3. 现有扩展的匹配规则能不能注入进去
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from browser import attach  # noqa: E402

WORK_ID = sys.argv[1] if len(sys.argv) > 1 else "174831295"
URL = f"https://player.codemao.cn/new/{WORK_ID}"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "probe")


PROBE_JS = r"""
(() => {
  const r = {url: location.href, domain: document.domain, origin: location.origin,
             title: document.title,
             canvas: document.querySelectorAll('canvas').length,
             svgBlock: document.querySelectorAll('g.blocklyDraggable').length,
             hasBlockly: typeof window.Blockly !== 'undefined',
             blocklyKeys: window.Blockly ? Object.keys(window.Blockly).slice(0, 20) : null,
             hasKittenTest: typeof window.__KITTEN_TEST__ !== 'undefined',
             iframes: [...document.querySelectorAll('iframe')].map(f => ({src: f.src, id: f.id, w: f.clientWidth, h: f.clientHeight})),
             bodySize: {w: document.body.clientWidth, h: document.body.clientHeight}};
  return r;
})()
"""


def main() -> int:
    os.makedirs(OUT, exist_ok=True)
    pw, browser, page = attach()
    result: dict = {"target": URL, "frames": []}
    try:
        p = page.context.new_page()
        try:
            p.goto(URL, wait_until="domcontentloaded", timeout=60000)
        except Exception as exc:
            print(f"goto 失败: {exc}")
        p.wait_for_timeout(6000)

        print(f"=== 主页面 === {p.url}")
        try:
            result["main"] = p.evaluate(PROBE_JS)
            print(json.dumps(result["main"], ensure_ascii=False, indent=2)[:1500])
        except Exception as exc:
            result["main_error"] = str(exc)
            print("主页面探测失败:", exc)

        print(f"\n=== 所有 frame（共 {len(p.frames)}） ===")
        for i, f in enumerate(p.frames):
            info = {"i": i, "url": f.url, "name": f.name}
            try:
                info["probe"] = f.evaluate(PROBE_JS)
            except Exception as exc:
                info["error"] = str(exc)[:120]
            result["frames"].append(info)
            pr = info.get("probe") or {}
            print(f"[{i}] {f.url[:90]}")
            if pr:
                print(f"     domain={pr.get('domain')} canvas={pr.get('canvas')} "
                      f"svgBlock={pr.get('svgBlock')} Blockly={pr.get('hasBlockly')} "
                      f"__KITTEN_TEST__={pr.get('hasKittenTest')} iframes={len(pr.get('iframes') or [])}")
                if pr.get("hasBlockly"):
                    print(f"     Blockly keys: {pr.get('blocklyKeys')}")
                for fw in (pr.get("iframes") or [])[:6]:
                    print(f"     -> iframe {fw.get('src','')[:100]} {fw.get('w')}x{fw.get('h')}")
            else:
                print(f"     error={info.get('error')}")

        shot = os.path.join(OUT, "player_shot.png")
        p.screenshot(path=shot)
        result["screenshot"] = shot
        print(f"\n截图 {shot}")

        # 顺带看扩展是否注入了（content script 会往 document 上留标记？没有则用 chrome.runtime 判断）
        try:
            has_ext = p.evaluate("typeof chrome !== 'undefined' && !!chrome.runtime && !!chrome.runtime.id")
            result["content_script_injected"] = has_ext
            print(f"content script 注入: {has_ext}")
        except Exception as exc:
            print("注入检查失败:", exc)

        p.close()
    finally:
        pw.stop()

    with open(os.path.join(OUT, "player_result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)
    print("\nsaved probe/player_result.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
