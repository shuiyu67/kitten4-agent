# -*- coding: utf-8 -*-
"""单头因果自注意力（causal self-attention）积木架构。

规格：序列长 n=3，头维 D=2，词表 V=3，位置 i 的输入就是 E 的第 i 行（token id = 位置号，
所以不需要单独的 X 列表）。Wq/Wk/Wv 打包成一个 Wqkv（3*D*D）矩阵，块 b 的 (r,c) 元素在
    Wqkv[b*D*D + r*D + c]
注意力分数 S[i*n+j]，推理时复用 S 的前 V 格存最后一位的 logits/概率（S 在此之前已死）。

训练：主干冻结，只对输出层 Wo 做 SGD（这是明确的边界，不是省略）。
变量表 10 项、列表表 9 项，均在 Kitten4 的硬上限（10/10）之内。
"""
import json
import math
import os
import sys

from lib import K
from q import call
from arch import N, Vv, Ll, add, sub, mul, div, ln, ex, neg, eq, setv, incr, \
    app, get, put, if_, rep, idx


def gt(a, b):
    return {"t": "logic_compare", "f": {"OP": "GT"}, "in": {"A": a, "B": b}}

TAB = 1806853023
N_SEQ, D, V = 3, 2, 3
TARGET = 1
LR = 0.3
STEPS = 60
SCALE = 1.0 / math.sqrt(D)
NEG_BIG = -1000000000

E0 = [0.5, -0.2, 0.3, 0.8, -0.6, 0.1]
WQ = [0.6, -0.3, 0.2, 0.7]
WK = [0.4, 0.1, -0.5, 0.3]
WV = [0.9, -0.2, 0.1, 0.5]
WQKV = WQ + WK + WV
WO = [0.3, -0.4, 0.5, 0.2, -0.2, 0.6]

VARS = ["i", "j", "k", "c", "cc", "s", "z", "loss", "target", "q"]
LISTS = ["E", "Wqkv", "Qm", "Km", "Vm", "S", "C", "Wo", "H"]


class KT(K):
    """绑定固定标签页的 K。"""

    def __init__(self, tab_id):
        super().__init__()
        self.tab_id = tab_id

    def __call__(self, tool, **a):
        a["clientId"] = self.cid
        a["tabId"] = self.tab_id
        r = call(tool, a)
        if not r.get("ok"):
            raise RuntimeError(f"{tool}: {r.get('error')}")
        return r["result"]


def project(wblock, target):
    """target[r*D+c] = sum_cc E[r*D+cc] * Wqkv[wblock*D*D + c*D + cc]"""
    return [
        setv("i", N(0)),
        rep(N(N_SEQ), [
            setv("c", N(0)),
            rep(N(D), [
                setv("s", N(0)),
                setv("cc", N(0)),
                rep(N(D), [
                    setv("s", add(Vv("s"), mul(
                        get("E", idx(Vv("i"), Vv("cc"), D)),
                        get("Wqkv", add(N(wblock * D * D), idx(Vv("c"), Vv("cc"), D)))))),
                    incr("cc"),
                ]),
                put(target, idx(Vv("i"), Vv("c"), D), Vv("s")),
                incr("c"),
            ]),
            incr("i"),
        ]),
    ]


def build_seq():
    s = []
    s += [setv("target", N(TARGET)), setv("loss", N(0)), setv("s", N(0)),
          setv("z", N(0))]

    for v in E0:
        s.append(app("E", N(v)))
    for v in WQKV:
        s.append(app("Wqkv", N(v)))
    for v in WO:
        s.append(app("Wo", N(v)))
    for name in ("Qm", "Km", "Vm", "C"):
        for _ in range(N_SEQ * D):
            s.append(app(name, N(0)))
    for _ in range(N_SEQ * N_SEQ):
        s.append(app("S", N(0)))
    for _ in range(V):          # H 前 V 格放 logits/概率，后面追加 loss 历史
        s.append(app("H", N(0)))

    step = []
    # 1) Q/K/V 投影
    step += project(0, "Qm")
    step += project(1, "Km")
    step += project(2, "Vm")

    # 2) S[i][j] = (Q_i · K_j) * scale
    step += [
        setv("i", N(0)),
        rep(N(N_SEQ), [
            setv("j", N(0)),
            rep(N(N_SEQ), [
                setv("s", N(0)),
                setv("c", N(0)),
                rep(N(D), [
                    setv("s", add(Vv("s"), mul(
                        get("Qm", idx(Vv("i"), Vv("c"), D)),
                        get("Km", idx(Vv("j"), Vv("c"), D))))),
                    incr("c"),
                ]),
                put("S", idx(Vv("i"), Vv("j"), N_SEQ), mul(Vv("s"), N(SCALE))),
                incr("j"),
            ]),
            incr("i"),
        ]),
    ]
    # 3) 因果掩码：j > i 的位置打成 -1e9
    step += [
        setv("i", N(0)),
        rep(N(N_SEQ), [
            setv("j", N(0)),
            rep(N(N_SEQ), [
                if_(gt(Vv("j"), Vv("i")),
                    [put("S", idx(Vv("i"), Vv("j"), N_SEQ), N(NEG_BIG))]),
                incr("j"),
            ]),
            incr("i"),
        ]),
    ]
    # 4) 逐行 softmax
    step += [
        setv("i", N(0)),
        rep(N(N_SEQ), [
            setv("z", N(0)),
            setv("j", N(0)),
            rep(N(N_SEQ), [
                put("S", idx(Vv("i"), Vv("j"), N_SEQ),
                    ex(get("S", idx(Vv("i"), Vv("j"), N_SEQ)))),
                setv("z", add(Vv("z"), get("S", idx(Vv("i"), Vv("j"), N_SEQ)))),
                incr("j"),
            ]),
            setv("j", N(0)),
            rep(N(N_SEQ), [
                put("S", idx(Vv("i"), Vv("j"), N_SEQ),
                    div(get("S", idx(Vv("i"), Vv("j"), N_SEQ)), Vv("z"))),
                incr("j"),
            ]),
            incr("i"),
        ]),
    ]
    # 5) C[i][c] = sum_j S[i][j] * V[j][c]
    step += [
        setv("i", N(0)),
        rep(N(N_SEQ), [
            setv("c", N(0)),
            rep(N(D), [
                setv("s", N(0)),
                setv("j", N(0)),
                rep(N(N_SEQ), [
                    setv("s", add(Vv("s"), mul(
                        get("S", idx(Vv("i"), Vv("j"), N_SEQ)),
                        get("Vm", idx(Vv("j"), Vv("c"), D))))),
                    incr("j"),
                ]),
                put("C", idx(Vv("i"), Vv("c"), D), Vv("s")),
                incr("c"),
            ]),
            incr("i"),
        ]),
    ]
    # 6) 只取最后一位（i=2）出 logits，写进 H 前 V 格（S 保留，便于校验因果掩码）
    step += [
        setv("k", N(0)),
        rep(N(V), [
            setv("s", N(0)),
            setv("c", N(0)),
            rep(N(D), [
                setv("s", add(Vv("s"), mul(
                    get("C", idx(N(N_SEQ - 1), Vv("c"), D)),
                    get("Wo", idx(Vv("k"), Vv("c"), D))))),
                incr("c"),
            ]),
            put("H", Vv("k"), Vv("s")),
            incr("k"),
        ]),
    ]
    # 7) softmax over V
    step += [
        setv("z", N(0)),
        setv("k", N(0)),
        rep(N(V), [
            put("H", Vv("k"), ex(get("H", Vv("k")))),
            setv("z", add(Vv("z"), get("H", Vv("k")))),
            incr("k"),
        ]),
        setv("k", N(0)),
        rep(N(V), [
            put("H", Vv("k"), div(get("H", Vv("k")), Vv("z"))),
            incr("k"),
        ]),
    ]
    # 8) 交叉熵 + 记历史
    step += [
        setv("loss", neg(ln(get("H", Vv("target"))))),
        app("H", Vv("loss")),
    ]
    # 9) 反向：只到 Wo（主干冻结）
    step += [
        setv("k", N(0)),
        rep(N(V), [
            setv("q", get("H", Vv("k"))),
            if_(eq(Vv("k"), Vv("target")), [setv("q", sub(Vv("q"), N(1)))]),
            setv("c", N(0)),
            rep(N(D), [
                put("Wo", idx(Vv("k"), Vv("c"), D),
                    sub(get("Wo", idx(Vv("k"), Vv("c"), D)),
                        mul(N(LR), mul(Vv("q"), get("C", idx(N(N_SEQ - 1), Vv("c"), D)))))),
                incr("c"),
            ]),
            incr("k"),
        ]),
    ]

    s.append(rep(N(STEPS), step))
    return s


# ---------------- 参考实现 ----------------
def reference():
    n, d, Vn = N_SEQ, D, V
    E = list(E0)
    Wqkv = list(WQKV)
    Wo = list(WO)
    scale = SCALE
    hist = []
    for _ in range(STEPS):
        def proj(b):
            return [[sum(E[r * d + cc] * Wqkv[b * d * d + c * d + cc] for cc in range(d))
                     for c in range(d)] for r in range(n)]
        Q, K, Vm = proj(0), proj(1), proj(2)
        S = [[sum(Q[i][c] * K[j][c] for c in range(d)) * scale for j in range(n)] for i in range(n)]
        S = [[S[i][j] if j <= i else -1e9 for j in range(n)] for i in range(n)]
        for i in range(n):
            e = [math.exp(S[i][j]) for j in range(n)]
            z = sum(e)
            S[i] = [x / z for x in e]
        C = [[sum(S[i][j] * Vm[j][c] for j in range(n)) for c in range(d)] for i in range(n)]
        logits = [sum(C[n - 1][c] * Wo[k * d + c] for c in range(d)) for k in range(Vn)]
        e = [math.exp(x) for x in logits]
        z = sum(e)
        p = [x / z for x in e]
        hist.append(-math.log(p[TARGET]))
        dk = [p[k] - (1.0 if k == TARGET else 0.0) for k in range(Vn)]
        for k in range(Vn):
            for c in range(d):
                Wo[k * d + c] -= LR * dk[k] * C[n - 1][c]
    return {"hist": hist, "Wo": Wo, "attn": S}


def ensure(names, kind, k, tries=3):
    for attempt in range(tries):
        have = {i["name"] for i in (k("kitten_var_list", kind=kind).get("items") or [])}
        missing = [n for n in names if n not in have]
        if not missing:
            print("%-4s 齐了（%d 项）" % (kind, len(have)))
            return True
        print("%-4s 第%d轮缺: %s" % (kind, attempt + 1, missing))
        for n in missing:
            try:
                k("kitten_var_add", name=n, kind=kind)
            except Exception as e:
                print("   建 %s 失败: %s" % (n, e))
    have = {i["name"] for i in (k("kitten_var_list", kind=kind).get("items") or [])}
    missing = [n for n in names if n not in have]
    print("%-4s 最终仍缺 %s" % (kind, missing))
    return not missing


def main():
    k = KT(TAB)
    print("tab:", TAB)
    try:
        k("kitten_run", action="stop")
    except Exception:
        pass
    if not (ensure(VARS, "var", k) and ensure(LISTS, "list", k)):
        print("变量/列表不全，拒绝搭建")
        return 1
    seq = build_seq()
    print("生成语句数:", len(seq))
    r = k.build(seq, clear=True)
    print("build:", json.dumps(r, ensure_ascii=False)[:300])
    d = k("kitten_block_dump")
    print("dump count:", d.get("count"))
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "attn_dump.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    print("dump ->", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
