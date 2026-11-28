# -*- coding: utf-8 -*-
"""校验问答训练积木树：解释执行 qa_dump.json，与 arch3.reference() 比对。"""
import json
import os
import sys

import arch3
from dump2py import Interp

HERE = os.path.dirname(os.path.abspath(__file__))


def var_map_tab(k):
    out = {}
    for kind in ("var", "list"):
        for it in (k("kitten_var_list", kind=kind) or {}).get("items", []):
            out[it["id"]] = it["name"]
    return out


def main():
    tab = int(sys.argv[1]) if len(sys.argv) > 1 else arch3.TAB
    k = arch3.KT(tab)
    with open(os.path.join(HERE, "qa_dump.json"), encoding="utf-8") as f:
        dump = json.load(f)
    names = var_map_tab(k)
    print("变量/列表表: %d 项（变量 %d / 列表 %d）" % (len(names), len(arch3.VARS), len(arch3.LISTS)))

    it = Interp(names, dump)
    start = next((r for r in dump["roots"] if r["type"].startswith("start_on_click")), None)
    if not start:
        print("找不到开始块")
        return 1
    it.run(start)
    print("解释执行完毕，循环体 %d 轮" % it.steps)

    got = it.env
    ref = arch3.reference()

    hg, hr = got.get("H", []), ref["hist"]
    print("H 长度 积木=%d 参考=%d" % (len(hg), len(hr)))
    if len(hg) != len(hr):
        print("长度不一致，直接 FAIL")
        return 2
    loss_err = max(abs(a - b) for a, b in zip(hg[:-1], hr[:-1]))
    acc_err = abs(hg[-1] - hr[-1])
    print("loss 曲线 max|diff| = %.3e   首=%.6f 末=%.6f" % (loss_err, hg[0], hg[-2]))
    print("训练集准确率  积木=%.4f  参考=%.4f" % (hg[-1], hr[-1]))

    W_got, W_ref = got.get("W", []), ref["W"]
    w_err = max(abs(a - b) for a, b in zip(W_got, W_ref)) if len(W_got) == len(W_ref) else 1e9
    print("权重 W max|diff| = %.3e（%d 个）" % (w_err, len(W_got)))

    # 特征矩阵自检：把文本->向量那一步单独看一眼
    Xg = got.get("X", [])
    rows = [Xg[i * 5:(i + 1) * 5] for i in range(6)] if len(Xg) >= 30 else []
    print("特征矩阵（字符串 %s，关键词 %s）:" % (arch3.QS, arch3.KW))
    for q, r in zip(arch3.QS, rows):
        print("   %-16s -> %s" % (q, [int(v) for v in r]))

    # 用训练后的权重复算每条样本的预测
    def predict(row):
        s = [sum(W_got[k * 5 + f] * row[f] for f in range(5)) for k in range(3)]
        e = [pow(2.718281828459045, v) for v in s]
        z = sum(e)
        p = [v / z for v in e]
        return p, max(range(3), key=lambda kk: p[kk])

    print("逐条预测:")
    ok = 0
    for q, row, y in zip(arch3.QS, rows, arch3.Y):
        p, pr = predict(row)
        hit = pr == y
        ok += 1 if hit else 0
        print("   %-16s 预测=%d 期望=%d  答案=%-8s %s   p=%s" % (
            q, pr, y, arch3.AS[pr], "OK" if hit else "错",
            [round(v, 3) for v in p]))

    worst = max(loss_err, acc_err, w_err)
    passed = worst < 1e-9 and abs(hg[-1] - 1.0) < 1e-9
    print("\n最大偏差 %.3e  准确率 %.4f  ->  %s" % (worst, hg[-1], "PASS" if passed else "FAIL"))
    return 0 if passed else 2


if __name__ == "__main__":
    sys.exit(main())
