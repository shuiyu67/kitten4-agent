# -*- coding: utf-8 -*-
"""在 Kitten4 里用积木搭一个迷你 LLM 头 + 一次反向传播 + SGD 训练循环。

张量约定（与 dump2py.py 共用）：
  所有矩阵按行优先展平成一维列表；0 基索引（已实测 lists_get_value 0 基）
  E[V*d]  W1[H*d]  b1[H]  W2[V*H]  b2[V]
  V=4 d=3 H=3
"""
import json
import os
import sys

from lib import K

V, D, H = 4, 3, 3
TARGET_TOKEN = 1
LABEL = 2
LR = 0.5
STEPS = 20

# 确定性初始化，方便和 numpy 参考对齐
E0 = [round(0.10 * (i + 1), 4) for i in range(V * D)]
W10 = [round(0.05 * (i + 1), 4) for i in range(H * D)]
B10 = [round(0.01 * (i + 1), 4) for i in range(H)]
W20 = [round(0.02 * (i + 1), 4) for i in range(V * H)]
B20 = [round(0.03 * (i + 1), 4) for i in range(V)]

# Kitten4 硬上限：变量表 10 项、列表表 10 项（实测新建第 11 项 ok=False）。
# 所以这里刚好用满：10 个变量 + 10 个列表，不多不少。
VARS = ["i", "j", "k", "n", "s", "z", "d", "loss", "t", "target"]
LISTS = ["E", "W1", "b1", "W2", "b2", "x", "h", "p", "g", "gw"]
# p 在反向时被原地改写成 delta；g 空出来存 loss 历史


# ---------------- DSL ----------------
def N(v):
    return {"t": "math_number", "f": {"NUM": v}}


def Vv(name):
    return {"$v": name}


def Ll(name):
    return {"$l": name}


def op(o, a, b):
    return {"t": "math_arithmetic", "f": {"OP": o}, "in": {"A": a, "B": b}}


def add(a, b):
    return op("ADD", a, b)


def sub(a, b):
    return op("MINUS", a, b)


def mul(a, b):
    return op("MULTIPLY", a, b)


def div(a, b):
    return op("DIVIDE", a, b)


def un(o, a):
    return {"t": "math_single", "f": {"OP": o}, "in": {"NUM": a}}


def ln(a):
    return un("LN", a)


def ex(a):
    return un("EXP", a)


def neg(a):
    return un("NEG", a)


def tanh(a):
    """tanh(x) = (e^2x - 1) / (e^2x + 1)"""
    e2 = ex(mul(N(2), a))
    return div(sub(e2, N(1)), add(e2, N(1)))


def eq(a, b):
    return {"t": "logic_compare", "f": {"OP": "EQ"}, "in": {"A": a, "B": b}}


def setv(name, expr):
    return {"t": "variables_set", "f": {"VAR": name}, "in": {"VALUE": expr}}


def incr(name, d=1):
    return {"t": "change_variable", "f": {"valname": name, "method": "increase"},
            "in": {"n": N(d)}}


def app(lst, expr):
    return {"t": "lists_append", "in": {"VALUE": expr, "VAR": Ll(lst)}}


def get(lst, i):
    return {"t": "lists_get_value", "f": {"TYPE": "first"},
            "in": {"VAR": Ll(lst), "INDEX": i}}


def put(lst, i, expr):
    return {"t": "lists_replace", "f": {"TYPE": "first"},
            "in": {"VAR": Ll(lst), "INDEX": i, "VALUE": expr}}


def if_(cond, body):
    return {"t": "controls_if", "in": {"IF0": cond}, "st": {"DO0": body}}


def rep(n, body):
    return {"t": "repeat_n_times", "in": {"times": n}, "st": {"DO": body}}


def idx(row, i, width):
    """展平索引 row*width + i"""
    return add(mul(row, N(width)), i)


# ---------------- 程序 ----------------
def build_seq():
    s = []

    # 变量初值
    s += [setv("t", N(TARGET_TOKEN)), setv("target", N(LABEL)),
          setv("loss", N(0)), setv("s", N(0)),
          setv("z", N(0)), setv("d", N(0))]

    # 参数灌入列表
    for name, vals in (("E", E0), ("W1", W10), ("b1", B10), ("W2", W20), ("b2", B20)):
        for v in vals:
            s.append(app(name, N(v)))
    # 工作区
    for name, cnt in (("x", D), ("h", H), ("p", V), ("g", 0), ("gw", V * H)):
        for _ in range(cnt):
            s.append(app(name, N(0)))

    # 训练循环
    step = []
    # 1) x[i] = E[t*D + i]
    step.append(setv("i", N(0)))
    step.append(rep(N(D), [
        put("x", Vv("i"), get("E", idx(Vv("t"), Vv("i"), D))),
        incr("i"),
    ]))
    # 2) h[j] = tanh(b1[j] + sum_i x[i]*W1[j*D+i])
    step.append(setv("j", N(0)))
    step.append(rep(N(H), [
        setv("s", get("b1", Vv("j"))),
        setv("i", N(0)),
        rep(N(D), [
            setv("s", add(Vv("s"), mul(get("x", Vv("i")), get("W1", idx(Vv("j"), Vv("i"), D))))),
            incr("i"),
        ]),
        put("h", Vv("j"), tanh(Vv("s"))),
        incr("j"),
    ]))
    # 3) p[k] = exp(b2[k] + sum_j h[j]*W2[k*H+j])
    step.append(setv("k", N(0)))
    step.append(rep(N(V), [
        setv("s", get("b2", Vv("k"))),
        setv("j", N(0)),
        rep(N(H), [
            setv("s", add(Vv("s"), mul(get("h", Vv("j")), get("W2", idx(Vv("k"), Vv("j"), H))))),
            incr("j"),
        ]),
        put("p", Vv("k"), ex(Vv("s"))),
        incr("k"),
    ]))
    # 4) softmax 归一
    step.append(setv("z", N(0)))
    step.append(setv("k", N(0)))
    step.append(rep(N(V), [setv("z", add(Vv("z"), get("p", Vv("k")))), incr("k")]))
    step.append(setv("k", N(0)))
    step.append(rep(N(V), [put("p", Vv("k"), div(get("p", Vv("k")), Vv("z"))), incr("k")]))
    # 5) loss = -ln(p[target])
    step.append(setv("loss", neg(ln(get("p", Vv("target"))))))
    step.append(app("g", Vv("loss")))
    # 6) 反向：d = p[k] - (k==target)
    step.append(setv("k", N(0)))
    step.append(rep(N(V), [
        setv("d", get("p", Vv("k"))),
        if_(eq(Vv("k"), Vv("target")), [setv("d", sub(Vv("d"), N(1)))]),
        put("p", Vv("k"), Vv("d")),        # delta 原地写回 p，p 后续不再当概率用
        setv("j", N(0)),
        rep(N(H), [
            put("gw", idx(Vv("k"), Vv("j"), H), mul(Vv("d"), get("h", Vv("j")))),
            incr("j"),
        ]),
        incr("k"),
    ]))
    # 7) SGD
    step.append(setv("k", N(0)))
    step.append(rep(N(V), [
        put("b2", Vv("k"), sub(get("b2", Vv("k")), mul(N(LR), get("p", Vv("k"))))),
        incr("k"),
    ]))
    step.append(setv("n", N(0)))
    step.append(rep(N(V * H), [
        put("W2", Vv("n"), sub(get("W2", Vv("n")), mul(N(LR), get("gw", Vv("n"))))),
        incr("n"),
    ]))

    s.append(rep(N(STEPS), step))
    return s


def ensure(names, kind, k, tries=3):
    """创建变量/列表并校验。UI 流程偶发吞掉最后一项，必须验证后重试。"""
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
    print("%-4s 最终仍缺: %s" % (kind, missing))
    return not missing


def main():
    k = K()
    try:
        k("kitten_run", action="stop")
    except Exception:
        pass
    ok1 = ensure(VARS, "var", k)
    ok2 = ensure(LISTS, "list", k)
    if not (ok1 and ok2):
        print("变量/列表不全，拒绝搭建（否则字段会写成 '?'）")
        return 1

    seq = build_seq()
    print("生成语句数:", len(seq))
    r = k.build(seq, clear=True)
    print("build:", json.dumps(r, ensure_ascii=False)[:300])
    if r.get("unrendered"):
        print("!! 仍有未渲染的块:", r["unrendered"])
    d = k("kitten_block_dump")
    print("dump count:", d.get("count"))
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "arch_dump.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    print("dump ->", out)
    return 0


if __name__ == "__main__":
    main()
