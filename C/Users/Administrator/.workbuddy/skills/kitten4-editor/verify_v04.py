"""v0.5.0 验收：高层工具全链路，全程不截图、不用手算坐标。

    python verify_v04.py [cid]
"""
import json
import sys
import time

from q import call
from cid import health

results = []


def step(name, fn):
    t0 = time.time()
    try:
        ok, detail = fn()
    except Exception as e:
        ok, detail = False, str(e)
    results.append({"step": name, "ok": ok, "ms": int((time.time() - t0) * 1000), "detail": detail})
    print(f"{'PASS' if ok else 'FAIL'}  {name:14s} {int((time.time()-t0)*1000):5d}ms  {str(detail)[:110]}")
    return ok


def main():
    h = health()
    cids = [(c["cid"], c["version"]) for c in h.get("connections", []) if c.get("tabs")]
    cid = sys.argv[1] if len(sys.argv) > 1 else next((c for c, v in cids if v == "0.5.0"), None)
    if not cid:
        print("没有在线的 0.5.0 连接：", cids)
        return 1
    print("cid =", cid, "| connections:", cids)

    def c(tool, **a):
        a["clientId"] = cid
        r = call(tool, a)
        if not r.get("ok"):
            raise RuntimeError(f"{tool}: {r.get('error')}")
        return r["result"]

    step("page_state", lambda: (True, "blocks=" + str(c("kitten_page_state").get("blockCount"))))
    step("var_add i", lambda: (True, str(c("kitten_var_add", name="i").get("ok"))))
    step("var_add j", lambda: (True, str(c("kitten_var_add", name="j").get("ok"))))
    step("var_list", lambda: (lambda r: (r["count"] >= 2, [x["name"] for x in r["items"]]))(c("kitten_var_list", kind="var")))

    seq = [
        {"t": "variables_set", "f": {"VAR": "i"}, "in": {"VALUE": 0}},
        {"t": "variables_set", "f": {"VAR": "j"}, "in": {"VALUE": {"t": "math_arithmetic", "f": {"OP": "ADD"},
                                                                    "in": {"A": {"$v": "i"}, "B": 3}}}},
        {"t": "repeat_n_times", "in": {"times": 5}, "st": {"DO": [
            {"t": "change_variable", "f": {"valname": "i", "method": "ADD"}, "in": {"n": 1}}
        ]}},
        {"t": "show_hide_variable", "f": {"VAR": "i"}},
    ]
    step("block_clear", lambda: (True, "killed=" + str(c("kitten_block_clear", keepStart=True).get("killed"))))
    step("block_build", lambda: (lambda r: (r["created"] >= 8, r))(c("kitten_block_build", into="start", seq=seq)))

    def check_dump():
        d = c("kitten_block_dump")
        chain, cur = [], d["roots"][0]
        while cur:
            chain.append(cur["type"])
            cur = cur.get("next")
        # 变量必须解析成 uuid 而不是 "?"
        vars_used = []
        cur = d["roots"][0]
        while cur:
            v = cur.get("f", {}).get("VAR")
            if v is not None:
                vars_used.append(v)
            cur = cur.get("next")
        good = chain and chain[0] == "start_on_click" and "variables_set" in chain and all(v != "?" for v in vars_used)
        return good, {"chain": chain, "vars": vars_used}
    step("block_dump", check_dump)

    step("run start", lambda: (lambda r: ("停止" in (r.get("now") or []), r.get("now")))(c("kitten_run", action="start")))
    time.sleep(1.0)
    step("run stop", lambda: (lambda r: (True, r.get("now")))(c("kitten_run", action="stop")))
    step("ui_find", lambda: (lambda r: (r["found"], r["items"][0]["text"]))(c("kitten_ui_find", selector=".blocklyTreeRow")))

    bad = [r for r in results if not r["ok"]]
    print(f"\n{len(results)-len(bad)}/{len(results)} passed")
    for r in bad:
        print("  FAIL", r["step"], r["detail"])
    return 0 if not bad else 2


if __name__ == "__main__":
    sys.exit(main())
