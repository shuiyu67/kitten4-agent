"""重启受控 Edge 实例并等待扩展重新上线。

改过 extension/src/*.js 之后用它：杀掉 edge_live 实例，browser_daemon 会自动拉起，
扩展全新加载（不走字节码缓存），再等桥里出现版本匹配的连接。

用法：
    python relaunch.py            # 等 0.5.0
    python relaunch.py 0.5.0 90   # 指定版本与超时秒数
"""
import http.client
import json
import subprocess
import sys
import time

WANT = sys.argv[1] if len(sys.argv) > 1 else "0.5.0"
TIMEOUT = int(sys.argv[2]) if len(sys.argv) > 2 else 90

KILL = (
    "Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" | "
    "Where-Object { $_.CommandLine -match 'edge_live' -and $_.CommandLine -match 'remote-debugging-port' } | "
    "ForEach-Object { taskkill /F /T /PID $_.ProcessId | Out-Null }"
)


def health():
    try:
        c = http.client.HTTPConnection("127.0.0.1", 8766, timeout=3)
        c.request("GET", "/health")
        return json.loads(c.getresponse().read().decode())
    except Exception:
        return None


def main():
    h = health()
    if not h:
        print("桥没起：先 python bridge_daemon.py")
        return 1
    before = {x["cid"] for x in h.get("connections", [])}
    # 先让扩展重读 background.js（SW 有字节码缓存，不重载会跑旧代码）
    try:
        r = subprocess.run([sys.executable, "reload_ext.py", "9222"],
                           capture_output=True, timeout=25, cwd=".")
        if b"reload ->" in r.stdout:
            print("扩展已重载")
    except Exception:
        pass
    print("杀掉受控实例…")
    subprocess.run(["powershell", "-NoProfile", "-Command", KILL], capture_output=True)
    t0 = time.time()
    while time.time() - t0 < TIMEOUT:
        h = health()
        if h:
            for x in h.get("connections", []):
                if x["cid"] not in before and x.get("version") == WANT and x.get("tabs"):
                    print(json.dumps({"cid": x["cid"], "version": x["version"],
                                      "tabs": [t["id"] for t in x["tabs"]],
                                      "ms": int((time.time() - t0) * 1000)}, ensure_ascii=False))
                    return 0
        time.sleep(2)
    print("超时：实例没回来")
    return 2


sys.exit(main())
