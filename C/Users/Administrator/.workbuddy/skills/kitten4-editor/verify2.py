# -*- coding: utf-8 -*-
"""校验 attention 积木树：解释执行 attn_dump.json，与 arch2.reference() 逐值比对。"""
import json
import os
import sys

import arch2
from dump2py import Interp

HERE = os.path.dirname(os.path.abspath(__file__))


def var_map_tab(k):
    out = {}
    for kind in ("var", "list"):
        r = k("kitten_var_list", kind=kind)
        for it in (r or {}).get("items", []):
            out[it["id"]] = it["name"]
    return out


def main():
    k = arch2.KT(arch2.TAB)
    with open(os.path.join(HERE, "attn_dump.json"), encoding="utf-8") as f:
        dump = json.load(f)
    names = var_map_tab(k)
    print("变量/列表表: %d 项 （变量 %d / 列表 %d）" % (
        len(names),
        len(arch2.VARS), len(arch2.LISTS)))

    it = Interp(names, dump)
    start = next((r for r in dump["roots"] if r["type"].startswith("start_on_click")), None)
    if not start:
        print("找不到开始块")
        return 1
    it.run(start)
    print("解释执行完毕，循环体执行 %d 轮" % it.steps)

    got = it.env
    ref = arch2.reference()

    def cmp(tag, a, b):
        if len(a) != len(b):
            print("%-5s 长度不一致 %d vs %d" % (tag, len(a), len(b)))
            return 1e9
        err = max(abs(x - y) for x, y in zip(a, b))
        print("%-5s n=%-3d max|diff|=%.3e  首=%.6f 末=%.6f" % (tag, len(a), err, a[0], a[-1]))
        return err

    # H 前 V 格是最后一步的 logits/概率，第 V 格起才是 loss 历史
    hist_got = got.get("H", [])[arch2.V:]
    e1 = cmp("loss历史", hist_got, ref["hist"])
    e2 = cmp("Wo", got.get("Wo", []), ref["Wo"])

    S = got.get("S", [])
    n = arch2.N_SEQ
    if len(S) >= n * n:
        upper = max(abs(S[i * n + j]) for i in range(n) for j in range(n) if j > i)
        rows = [round(sum(S[i * n:(i + 1) * n]), 6) for i in range(n)]
        print("%-5s 上三角最大|值|=%.1e（因果掩码应为 0）  行和=%s" % ("attn", upper, rows))
        flat_ref = [ref["attn"][i][j] for i in range(n) for j in range(n)]
        e3 = cmp("attn", S, flat_ref)
        mask_ok = upper < 1e-12
    else:
        e3, mask_ok = 1e9, False

    worst = max(e1, e2)
    ok = worst < 1e-9 and mask_ok
    print("\n数值最大偏差: %.3e   因果掩码: %s  ->  %s"
          % (worst, "OK" if mask_ok else "FAIL", "PASS" if ok else "FAIL"))
    print("loss: %s ... %s（%d 步）" % ([round(v, 4) for v in ref["hist"][:4]],
                                      [round(v, 4) for v in ref["hist"][-4:]],
                                      len(ref["hist"])))
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
