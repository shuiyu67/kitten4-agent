"""Kitten4 高层工具封装：给生成器与实验用的薄封装。"""
import base64
import json
import os

from cid import health
from q import call, ev


class K:
    def __init__(self, cid=None):
        if not cid:
            conns = [c for c in health().get("connections", []) if c.get("tabs")]
            # 优先 0.5.0；没有就退到任意在线连接，并把版本报出来，别静默降级
            best = next((c for c in conns if c["version"] == "0.5.0"), None) \
                or (conns[0] if conns else None)
            if not best:
                raise RuntimeError("没有在线的 Kitten4 扩展连接")
            cid = best["cid"]
            self.version = best["version"]
        else:
            self.version = next((c["version"] for c in health().get("connections", [])
                                 if c["cid"] == cid), "?")
        self.cid = cid

    def __call__(self, tool, **a):
        a["clientId"] = self.cid
        # _timeout 只控制调用，不传给工具本身（以 _ 开头的是本地参数）
        timeout = float(a.pop("_timeout", 180))
        r = call(tool, a, timeout=timeout)
        if not r.get("ok"):
            raise RuntimeError(f"{tool}: {r.get('error')}")
        return r["result"]

    def ev(self, code):
        return ev(code, self.cid)

    def var(self, name, kind="var"):
        return self("kitten_var_add", name=name, kind=kind)

    def build(self, seq, into="start", clear=False, timeout=400):
        return self("kitten_block_build", seq=seq, into=into, clear=clear,
                    _timeout=timeout)

    def dump(self):
        return self("kitten_block_dump")

    def tree(self):
        return self.dump()["roots"]

    def clear(self):
        return self("kitten_block_clear", keepStart=True)

    def run(self):
        return self("kitten_run", action="start")

    def stop(self):
        return self("kitten_run", action="stop")

    def shot(self, name="shot"):
        os.makedirs("probe", exist_ok=True)
        b = self("kitten_screenshot")["base64"]
        p = os.path.abspath(os.path.join("probe", name + ".png"))
        with open(p, "wb") as f:
            f.write(base64.b64decode(b))
        return p

    def pretty(self, node=None, depth=0):
        node = node or self.tree()[0]
        line = " " * depth + node["type"] + " " + json.dumps(node.get("f", {}), ensure_ascii=False)[:70]
        ins = {k: v["type"] for k, v in node.get("in", {}).items()}
        if ins:
            line += "  in:" + json.dumps(ins, ensure_ascii=False)
        print(line)
        for v in node.get("in", {}).values():
            self.pretty(v, depth + 2)
        for v in node.get("st", {}).values():
            self.pretty(v, depth + 2)
        if node.get("next"):
            self.pretty(node["next"], depth)

    def say(self, seq, wait=0.35, timeout=14, debug=False):
        """跑一段程序并把「说」出来的气泡按出现顺序收回来。
        这是目前唯一可靠的运行时读数通道（舞台是 canvas，变量监视器读不到文本）。"""
        import time as _t
        r = self.build(seq)
        if debug:
            print("build:", r)
        self.run()
        seen, out, t0 = set(), [], _t.time()
        while _t.time() - t0 < timeout:
            _t.sleep(wait)
            try:
                d = self("kitten_ui_texts")
            except Exception:
                continue
            for t in d.get("texts") or []:
                if t not in seen:
                    seen.add(t)
                    out.append(t)
            if len(out) >= 8:
                break
        try:
            self.stop()
        except Exception:
            pass
        return out
