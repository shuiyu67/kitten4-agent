"""常驻 Edge 调试实例管理。

用法：
  python browser.py start     启动（已启动则跳过），窗口会一直留着
  python browser.py status    看端口/页面/扩展服务状态
  python browser.py goto URL  在常驻实例里新开或复用标签打开 URL
  python browser.py reload      刷新当前 Kitten4 页面（改了 content.js / inject-main.js）
  python browser.py reload-ext  重载扩展 + 刷新页面（改了 background.js / manifest.json）
  python browser.py stop      关掉常驻实例

其他脚本用：
  from browser import attach
  pw, page = attach()          # 连上常驻实例，拿 Kitten4 的 page
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PROFILE = os.path.join(HERE, "probe", "edge_live")
EXT = os.path.join(HERE, "extension")
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
DEBUG_PORT = 9222
KITTEN = "https://kitten4.codemao.cn/"


# ---------------------------------------------------------------- 低层 HTTP（绕系统代理）
def _http(path: str, timeout: float = 3.0):
    import http.client
    c = http.client.HTTPConnection("127.0.0.1", DEBUG_PORT, timeout=timeout)
    c.request("GET", path)
    r = c.getresponse()
    body = r.read().decode("utf-8", "replace")
    c.close()
    return json.loads(body)


def alive(timeout: float = 1.5) -> bool:
    try:
        _http("/json/version", timeout)
        return True
    except Exception:
        return False


def pages() -> list[dict]:
    try:
        return [p for p in _http("/json/list") if p.get("type") == "page"]
    except Exception:
        return []


def kitten_page() -> dict | None:
    for p in pages():
        if "kitten4.codemao.cn" in (p.get("url") or ""):
            return p
    return None


# ---------------------------------------------------------------- 启停
def start(wait: float = 40.0) -> bool:
    if alive():
        print(f"[browser] 已在运行 ws://127.0.0.1:{DEBUG_PORT}")
        return True
    os.makedirs(PROFILE, exist_ok=True)
    args = [
        EDGE,
        f"--remote-debugging-port={DEBUG_PORT}",
        f"--user-data-dir={PROFILE}",
        f"--disable-extensions-except={EXT}",
        f"--load-extension={EXT}",
        # 必须：Chromium 136+ 默认关掉 --load-extension，不加这行扩展不加载且无报错
        "--disable-features=DisableLoadExtensionCommandLineSwitch,Translate",
        "--no-first-run",
        "--no-default-browser-check",
        "--window-size=1600,900",
        KITTEN,
    ]
    subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    t0 = time.time()
    while time.time() - t0 < wait:
        if alive():
            print(f"[browser] 启动完成，用时 {time.time() - t0:.1f}s，调试端口 {DEBUG_PORT}")
            return True
        time.sleep(0.5)
    print("[browser] 启动超时：端口没起来", file=sys.stderr)
    return False


def stop() -> None:
    """只杀用本项目 profile 的 msedge，不动用户自己的 Edge。"""
    ps = (
        "Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" | "
        f"Where-Object {{ $_.CommandLine -like '*{os.path.basename(PROFILE)}*' }} | "
        "Select-Object -ExpandProperty ProcessId"
    )
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                             capture_output=True, text=True, timeout=30).stdout
    except Exception as exc:
        print(f"[browser] 查询进程失败: {exc}", file=sys.stderr)
        return
    pids = [l.strip() for l in out.splitlines() if l.strip().isdigit()]
    for pid in pids:
        subprocess.run(["taskkill", "/PID", pid, "/F"], capture_output=True)
    print(f"[browser] 已结束 {len(pids)} 个本项目浏览器进程")


# ---------------------------------------------------------------- Playwright 连接
def attach(headless_note: str = ""):
    """连到常驻实例，返回 (playwright, browser, page)。page 优先是 Kitten4 那个标签。"""
    from playwright.sync_api import sync_playwright
    pw = sync_playwright().start()
    browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{DEBUG_PORT}")
    ctx = browser.contexts[0] if browser.contexts else None
    if ctx is None:
        raise RuntimeError("常驻实例没有可用的浏览器上下文")
    page = None
    for p in ctx.pages:
        if "kitten4.codemao.cn" in (p.url or ""):
            page = p
            break
    if page is None:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
    return pw, browser, page


def reload_extension() -> bool:
    """重载扩展 + 刷新所有 Kitten4 页面。

    改过 background.js / manifest.json 后必须走这条：
    扩展重载会让旧页面的 content script 通道失效，不刷页面就会报
    "Could not establish connection. Receiving end does not exist."
    """
    targets = _http("/json/list")
    sws = [t for t in targets
           if t.get("type") == "service_worker" and "chrome-extension" in (t.get("url") or "")]
    if not sws:
        print("找不到扩展的 service worker：扩展没加载或已崩", file=sys.stderr)
        return False
    try:
        from websockets.sync.client import connect
        with connect(sws[0]["webSocketDebuggerUrl"], max_size=None) as sock:
            sock.send(json.dumps({"id": 1, "method": "Runtime.evaluate",
                                  "params": {"expression": "chrome.runtime.reload(); 'ok'"}}))
            try:
                sock.recv(timeout=4)
            except Exception:
                pass  # reload 会主动断开，正常
    except Exception as exc:
        print(f"[browser] reload 调用返回异常（通常是正常的断开）: {exc}")
    time.sleep(3.5)
    print("[browser] 扩展已重载")

    try:
        pw, browser, page = attach()
    except Exception as exc:
        print(f"[browser] 连不上浏览器，跳过刷新页面: {exc}", file=sys.stderr)
        return True
    ctx = page.context
    n = 0
    for p in list(ctx.pages):
        if "kitten4.codemao.cn" in (p.url or ""):
            try:
                p.reload(wait_until="domcontentloaded", timeout=60000)
                n += 1
            except Exception as exc:
                print(f"[browser] 刷新失败 {p.url}: {exc}")
    print(f"[browser] 已刷新 {n} 个 Kitten4 标签")
    pw.stop()
    return True


# ---------------------------------------------------------------- CLI
def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "reload-ext":
        if not alive():
            print("常驻实例未启动", file=sys.stderr)
            return 1
        return 0 if reload_extension() else 1
    if cmd == "start":
        ok = start()
        if ok:
            print(json.dumps({"alive": True, "pages": [p.get("url") for p in pages()]},
                             ensure_ascii=False, indent=2))
        return 0 if ok else 1
    if cmd == "stop":
        stop()
        return 0
    if cmd == "status":
        if not alive():
            print("常驻实例：未启动（python browser.py start）")
            return 1
        ver = _http("/json/version")
        print(f"常驻实例：运行中 {ver.get('Browser')}")
        kp = kitten_page()
        print(f"Kitten4 标签：{kp.get('url') if kp else '无'}")
        for p in pages():
            print(f"  - {p.get('title','')[:40]!r} {p.get('url','')[:70]}")
        return 0
    if cmd == "goto":
        url = sys.argv[2] if len(sys.argv) > 2 else KITTEN
        if not alive():
            start()
        pw, browser, page = attach()
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        print(f"已打开 {page.url}")
        pw.stop()
        return 0
    if cmd == "reload":
        if not alive():
            print("常驻实例未启动", file=sys.stderr)
            return 1
        pw, browser, page = attach()
        page.reload(wait_until="domcontentloaded", timeout=60000)
        print(f"已刷新 {page.url}")
        pw.stop()
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
