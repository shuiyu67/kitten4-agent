# -*- coding: utf-8 -*-
"""训练一个"简单问答"：关键词特征 + softmax 分类器 + SGD。

数据（6 问 / 3 答）：
    你好 / 你好呀                -> 0 你好呀
    你是谁 / 你叫什么名字          -> 1 我是积木小模型
    今天天气怎么样 / 现在几点了     -> 2 我不知道

特征：F=5，第 0 维恒为 1（bias），第 1..4 维 = 问题是否包含关键词 ["你好","谁","天","点"]，
用 text_contain 判定、convert_type 转 0/1。把问题从"文本"变成"向量"这一步是真在积木里做的。

训练：softmax 回归，每步对 15 个权重做 SGD；训完在训练集上统计准确率。
变量 10 项 / 列表 8 项，均在 Kitten4 硬上限内。
"""
import json
import math
import os
import sys

import arch
from arch import N, Vv, add, sub, mul, div, ln, ex, neg, eq, setv, incr, app, get, put, if_, rep, idx
from arch2 import KT, ensure


def text(v):
    return {"t": "text", "f": {"TEXT": v}}


def contain(a, b):
    return {"t": "text_contain", "in": {"TEXT1": a, "TEXT2": b}}


def conv(a):
    return {"t": "convert_type", "f": {"type": "number"}, "in": {"original_value": a}}


def gt(a, b):
    return {"t": "logic_compare", "f": {"OP": "GT"}, "in": {"A": a, "B": b}}


TAB = 1806853024
KW = ["你好", "谁", "天", "点"]
QS = ["你好", "你好呀", "你是谁", "你叫什么名字", "今天天气怎么样", "现在几点了"]
AS = ["你好呀！", "我是积木小模型", "我不知道"]
Y = [0, 0, 1, 1, 2, 2]
F, C, M = 5, 3, 6
LR = 0.5
EPOCHS = 200

VARS = ["i", "k", "f", "s", "z", "e", "loss", "r", "d", "pred"]
LISTS = ["KW", "QS", "AS", "X", "Y", "W", "H", "P"]


def forward(i):
    """softmax 概率写进 P。"""
    return [
        setv("z", N(0)),
        setv("k", N(0)),
        rep(N(C), [
            setv("s", N(0)),
            setv("f", N(0)),
            rep(N(F), [
                setv("s", add(Vv("s"), mul(get("W", idx(Vv("k"), Vv("f"), F)),
                                          get("X", idx(i, Vv("f"), F))))),
                incr("f"),
            ]),
            put("P", Vv("k"), ex(Vv("s"))),
            setv("z", add(Vv("z"), get("P", Vv("k")))),
            incr("k"),
        ]),
        setv("k", N(0)),
        rep(N(C), [put("P", Vv("k"), div(get("P", Vv("k")), Vv("z"))), incr("k")]),
    ]


def build_seq():
    s = []
    s += [setv("loss", N(0)), setv("r", N(0)), setv("pred", N(0))]

    for v in KW:
        s.append(app("KW", text(v)))
    for v in QS:
        s.append(app("QS", text(v)))
    for v in AS:
        s.append(app("AS", text(v)))
    for v in Y:
        s.append(app("Y", N(v)))
    for _ in range(M * F):
        s.append(app("X", N(0)))
    for _ in range(C * F):
        s.append(app("W", N(0)))
    for _ in range(C):
        s.append(app("P", N(0)))

    # 1) 文本 -> 特征向量
    s += [
        setv("i", N(0)),
        rep(N(M), [
            put("X", idx(Vv("i"), N(0), F), N(1)),
            setv("f", N(0)),
            rep(N(len(KW)), [
                put("X", add(idx(Vv("i"), N(0), F), add(Vv("f"), N(1))),
                    conv(contain(get("QS", Vv("i")), get("KW", Vv("f"))))),
                incr("f"),
            ]),
            incr("i"),
        ]),
    ]

    # 2) 训练
    train = [setv("loss", N(0)), setv("i", N(0))]
    train.append(rep(N(M), [
        *forward(Vv("i")),
        setv("loss", add(Vv("loss"), neg(ln(get("P", get("Y", Vv("i"))))))),
        setv("k", N(0)),
        rep(N(C), [
            setv("d", get("P", Vv("k"))),
            if_(eq(Vv("k"), get("Y", Vv("i"))), [setv("d", sub(Vv("d"), N(1)))]),
            setv("f", N(0)),
            rep(N(F), [
                put("W", idx(Vv("k"), Vv("f"), F),
                    sub(get("W", idx(Vv("k"), Vv("f"), F)),
                        mul(N(LR), mul(Vv("d"), get("X", idx(Vv("i"), Vv("f"), F)))))),
                incr("f"),
            ]),
            incr("k"),
        ]),
        incr("i"),
    ]))
    train.append(app("H", div(Vv("loss"), N(M))))
    s.append(rep(N(EPOCHS), train))

    # 3) 评估：argmax 取预测类别，统计命中数
    s += [
        setv("r", N(0)),
        setv("i", N(0)),
        rep(N(M), [
            *forward(Vv("i")),
            setv("pred", N(0)),
            if_(gt(get("P", N(1)), get("P", Vv("pred"))), [setv("pred", N(1))]),
            if_(gt(get("P", N(2)), get("P", Vv("pred"))), [setv("pred", N(2))]),
            if_(eq(Vv("pred"), get("Y", Vv("i"))), [incr("r")]),
            incr("i"),
        ]),
        app("H", div(Vv("r"), N(M))),
    ]
    return s


# ---------------- 参考实现 ----------------
def reference():
    X = []
    for q in QS:
        row = [1.0]
        for kw in KW:
            row.append(1.0 if kw in q else 0.0)
        X.append(row)
    W = [[0.0] * F for _ in range(C)]
    hist = []
    for _ in range(EPOCHS):
        loss = 0.0
        for i in range(M):
            s = [sum(W[k][f] * X[i][f] for f in range(F)) for k in range(C)]
            e = [math.exp(v) for v in s]
            z = sum(e)
            p = [v / z for v in e]
            loss += -math.log(p[Y[i]])
            for k in range(C):
                d = p[k] - (1.0 if k == Y[i] else 0.0)
                for f in range(F):
                    W[k][f] -= LR * d * X[i][f]
        hist.append(loss / M)
    correct = 0
    for i in range(M):
        s = [sum(W[k][f] * X[i][f] for f in range(F)) for k in range(C)]
        e = [math.exp(v) for v in s]
        z = sum(e)
        p = [v / z for v in e]
        pred = max(range(C), key=lambda k: p[k])
        correct += 1 if pred == Y[i] else 0
    return {"hist": hist + [correct / M], "W": [W[k][f] for k in range(C) for f in range(F)],
            "acc": correct / M, "preds": None}


def main():
    tab = int(sys.argv[1]) if len(sys.argv) > 1 else TAB
    k = KT(tab)
    print("tab:", tab)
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
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "qa_dump.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    print("dump ->", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
