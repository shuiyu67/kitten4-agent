"""常驻桥守护：桥进程挂掉自动拉起，让扩展永远有地方连。

  python bridge_daemon.py            # 常驻（放后台任务里跑）
  python bridge_daemon.py --once     # 只跑一次，前台阻塞

它托管 bridge/kitten_bridge.py，并把桥的输出写进 probe/bridge_daemon.log。
检测到 probe/bridge_stop.flag 时退出。
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BRIDGE = os.path.join(HERE, "bridge", "kitten_bridge.py")
LOG = os.path.join(HERE, "probe", "bridge_daemon.log")
STOP_FLAG = os.path.join(HERE, "probe", "bridge_stop.flag")
WS_PORT = 8765
HTTP_PORT = 8766


def log(msg: str) -> None:
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        with open(LOG, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass


def port_open(port: int, timeout: float = 0.5) -> bool:
    import socket
    try:
        s = socket.create_connection(("127.0.0.1", port), timeout)
        s.close()
        return True
    except Exception:
        return False


def spawn(logf) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, BRIDGE, "--port", str(WS_PORT), "--http", str(HTTP_PORT)],
                            stdout=logf, stderr=subprocess.STDOUT,
                            cwd=HERE,
                            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))


def main() -> int:
    once = "--once" in sys.argv
    if os.path.exists(STOP_FLAG):
        os.remove(STOP_FLAG)
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    logf = open(LOG, "a", encoding="utf-8")

    stopping = False

    def on_term(signum, frame):
        nonlocal stopping
        stopping = True
        log(f"收到信号 {signum}")

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, on_term)
        except Exception:
            pass

    if port_open(HTTP_PORT):
        log(f"桥已在运行（{HTTP_PORT} 已监听），不重复启动")
        if not once:
            # 仍然要看着，但不再拉起第二个
            pass
        return 0

    log("守护进程启动")
    proc = spawn(logf)
    started = time.time()
    while time.time() - started < 30:
        if port_open(HTTP_PORT):
            log(f"桥就绪 http://127.0.0.1:{HTTP_PORT}  ws://127.0.0.1:{WS_PORT}")
            break
        if proc.poll() is not None:
            log(f"桥进程退出 rc={proc.returncode}")
            break
        time.sleep(0.4)

    if once:
        try:
            proc.wait()
        except KeyboardInterrupt:
            pass
        return 0

    while not stopping:
        if os.path.exists(STOP_FLAG):
            log("检测到 stop flag，退出")
            break
        if proc.poll() is not None:
            log(f"桥进程退出 rc={proc.returncode}，2 秒后重启")
            time.sleep(2)
            proc = spawn(logf)
            for _ in range(40):
                if port_open(HTTP_PORT):
                    log("桥已重新就绪")
                    break
                time.sleep(0.4)
        time.sleep(2)

    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
    log("守护进程结束")
    return 0


if __name__ == "__main__":
    sys.exit(main())
