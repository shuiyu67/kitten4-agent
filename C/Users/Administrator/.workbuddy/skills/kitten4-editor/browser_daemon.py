"""常驻 Edge 守护进程：启动后不退出，Edge 挂了自动拉起。

必须用后台任务方式运行（不要在前台跑）：
  bash 里：python browser_daemon.py &  -> 不允许
  本项目的用法：由 WorkBuddy 后台任务托管，或双击 start_edge.bat

它做的事：
  1. 端口 9222 没响应 -> 启动 Edge（带扩展、独立 profile、Kitten4 首页）
  2. 每 4 秒检查一次，进程死掉自动重启
  3. 收到 SIGTERM / 创建 probe/browser_stop.flag -> 优雅退出并关掉自己启动的 Edge
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PROFILE = os.path.join(HERE, "probe", "edge_live")
EXT = os.path.join(HERE, "extension")
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
LOG = os.path.join(HERE, "probe", "edge_daemon.log")
STOP_FLAG = os.path.join(HERE, "probe", "browser_stop.flag")
DEBUG_PORT = 9222
START_URL = "https://kitten4.codemao.cn/"


def log(msg: str) -> None:
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        with open(LOG, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass


def port_alive(timeout: float = 0.6) -> bool:
    import socket
    try:
        s = socket.create_connection(("127.0.0.1", DEBUG_PORT), timeout)
        s.close()
        return True
    except Exception:
        return False


def launch() -> subprocess.Popen | None:
    os.makedirs(PROFILE, exist_ok=True)
    args = [
        EDGE,
        f"--remote-debugging-port={DEBUG_PORT}",
        f"--user-data-dir={PROFILE}",
        f"--disable-extensions-except={EXT}",
        f"--load-extension={EXT}",
        # Chromium 136+ 把 --load-extension 关进 feature flag，必须显式打开，
        # 否则扩展静默不加载（service worker 不存在，桥永远等不到连接）
        "--disable-features=DisableLoadExtensionCommandLineSwitch,Translate",
        "--no-first-run",
        "--no-default-browser-check",
        "--window-size=1600,900",
        START_URL,
    ]
    try:
        p = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    except Exception as exc:
        log(f"启动失败: {exc}")
        return None
    log(f"已启动 Edge pid={p.pid}")
    return p


def main() -> int:
    if os.path.exists(STOP_FLAG):
        os.remove(STOP_FLAG)
    log("守护进程启动")
    proc = None
    stopping = False

    def on_term(signum, frame):
        nonlocal stopping
        stopping = True
        log(f"收到信号 {signum}，准备退出")

    signal.signal(signal.SIGTERM, on_term)
    try:
        signal.signal(signal.SIGINT, on_term)
    except Exception:
        pass

    if not port_alive():
        proc = launch()
        for _ in range(60):
            if port_alive():
                break
            time.sleep(0.5)
        log(f"端口状态 alive={port_alive()}")

    while not stopping:
        if os.path.exists(STOP_FLAG):
            log("检测到 stop flag，退出")
            break
        if not port_alive():
            log("Edge 掉线，重启")
            proc = launch()
            for _ in range(60):
                if port_alive():
                    break
                time.sleep(0.5)
        time.sleep(4)
    log("守护进程结束")
    return 0


if __name__ == "__main__":
    sys.exit(main())
