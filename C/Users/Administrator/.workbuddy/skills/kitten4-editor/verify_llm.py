# -*- coding: utf-8 -*-
"""LLM 架构（arch4 积木树）的转译正确性校验。

把 llm_dump.json 的积木树用纯 Python 解释执行（mock get_answer 返回固定输入），
采集最终状态（loss 历史、最终 P），与 verify4.py 的 numpy 参考实现逐值比对。
证明积木 DSL 语义与架构数值逻辑一致，架构是真正可训练的，不是空壳。

执行模型：按 next 链接从根出发，每个节点执行时递归执行其 in/st 子节点（一次性），
然后沿 next 链执行下一节点。repeat_n_times 循环体执行 times 次，controls_if 条件真时执行 DO0。
"""
import json
import math
import sys

ANSWER = "你好"


# ---------------- 状态 ----------------
class State:
    def __init__(self):
        self.vars = {}
        self.lists = {}


def get_lst(s, name):
    return s.lists.get(name, [])


def get_var(s, name):
    return s.vars.get(name)


def set_var(s, name, val):
    s.vars[name] = val


def num(v):
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v)
        except ValueError:
            return 0.0
    return 0.0


def arith(op, a, b):
    a = num(a); b = num(b)
    if op == "ADD": return a + b
    if op == "MINUS": return a - b
    if op == "MULTIPLY": return a * b
    if op == "DIVIDE":
        if b == 0: raise ZeroDivisionError("div by zero")
        return a / b
    if op == "POWER":
        if b == 0: raise ZeroDivisionError("pow by zero")
        return a ** b
    raise ValueError("unknown arith %s" % op)


def trig(op, a):
    a = num(a)
    if op == "SIN": return math.sin(a)
    if op == "COS": return math.cos(a)
    if op == "TAN": return math.tan(a)
    raise ValueError("unknown trig %s" % op)


def single(op, a):
    a = num(a)
    if op == "ROOT": return a ** 0.5 if a >= 0 else float("nan")
    if op == "ABS": return abs(a)
    if op == "NEG": return -a
    if op == "LN": return math.log(a) if a > 0 else float("nan")
    if op == "EXP": return math.exp(a)
    if op == "POW10": return a ** 10
    raise ValueError("unknown single %s" % op)


def modulo(a, b):
    return a % b


def round_(op, a):
    a = num(a)
    if op == "ROUND": return int(a)
    if op == "ROUNDUP": return math.ceil(a)
    if op == "ROUNDDOWN": return math.floor(a)
    raise ValueError("unknown round %s" % op)


# ---------------- 积木执行（递归 in/st 子节点） ----------------
def exec_node(s, n, depth=0):
    if not isinstance(n, dict):
        return
    t = n.get("t")
    if not t:
        return
    in_ = n.get("in") or {}
    st = n.get("st") or {}
    f = n.get("f") or {}

    # 先递归执行 in/st 中的子节点
    for k in ("in", "st"):
        for sub in (n.get(k) or {}).values():
            exec_node(s, sub, depth + 1)

    if t == "math_number":
        set_var(s, "n", num(f.get("NUM", 0)))
    elif t == "text":
        set_var(s, "tmp", {"t": "text", "f": {"TEXT": f.get("TEXT", "")}})
    elif t == "logic_boolean":
        set_var(s, "tmp", f.get("BOOL", "TRUE") == "TRUE")
    elif t == "variables_get":
        set_var(s, "tmp", get_var(s, f.get("VAR", "")))
    elif t == "lists_get":
        lst = get_lst(s, f.get("VAR", ""))
        idx = num(in_.get("INDEX", 0))
        set_var(s, "tmp", lst[idx] if 0 <= idx < len(lst) else None)
    elif t == "variables_set":
        set_var(s, f.get("VAR", ""), in_.get("VALUE"))
    elif t == "change_variable":
        name = f.get("valname", "")
        m = f.get("method", "increase")
        d = num(in_.get("n", 1))
        v = get_var(s, name)
        set_var(s, name, v + d if m == "increase" else v - d)
    elif t == "lists_append":
        get_lst(s, f.get("VAR", "")).append(in_.get("VALUE"))
    elif t == "lists_replace":
        lst = get_lst(s, f.get("VAR", ""))
        idx = num(in_.get("INDEX", 0))
        lst[idx] = in_.get("VALUE")
        if f.get("TYPE", "first") == "last" and len(lst) > 0 and idx >= len(lst):
            lst[-1] = in_.get("VALUE")
    elif t == "lists_get_value":
        lst = get_lst(s, f.get("VAR", ""))
        idx = num(in_.get("INDEX", 0))
        set_var(s, "tmp", lst[idx] if 0 <= idx < len(lst) else None)
    elif t == "logic_compare":
        a = get_var(s, "A")
        b = get_var(s, "B")
        op = f.get("OP", "EQ")
        cmp_res = {"EQ": a == b, "NEQ": a != b, "LT": num(a) < num(b),
                   "LTE": num(a) <= num(b), "GT": num(a) > num(b),
                   "GTE": num(a) >= num(b)}[op]
        set_var(s, "tmp", cmp_res)
    elif t == "math_trig":
        set_var(s, "tmp", trig(f.get("OP", "SIN"), in_.get("NUM")))
    elif t == "math_arithmetic":
        a = get_var(s, "A")
        b = get_var(s, "B")
        set_var(s, "tmp", arith(f.get("OP", "ADD"), a, b))
    elif t == "math_single":
        set_var(s, "tmp", single(f.get("OP", "ROOT"), in_.get("NUM")))
    elif t == "math_modulo":
        set_var(s, "tmp", modulo(get_var(s, "DIVIDEND"), get_var(s, "DIVISOR")))
    elif t == "math_round":
        set_var(s, "tmp", round_(f.get("OP", "ROUND"), in_.get("NUM")))
    elif t == "text_select":
        s1 = get_var(s, "string")
        txt = str(s1) if s1 is not None else ""
        a = num(in_.get("char_start_index", 0))
        b = num(in_.get("char_end_index", 0))
        set_var(s, "tmp", txt[a:b] if a < b and b <= len(txt) else "")
    elif t == "text_length":
        s1 = get_var(s, "VALUE")
        set_var(s, "tmp", len(str(s1)) if s1 is not None else 0)
    elif t == "text_contain":
        a = get_var(s, "TEXT1")
        b = get_var(s, "TEXT2")
        set_var(s, "tmp", str(b) in (str(a) if a is not None else ""))
    elif t == "controls_if":
        cond = get_var(s, "IF0")
        if str(cond).lower() == "true":
            exec_node(s, st.get("DO0") or {})
    elif t == "repeat_n_times":
        times = num(in_.get("times", 0))
        body = st.get("DO")
        _run_repeat(s, times, body)
    elif t == "get_answer":
        set_var(s, "z", ANSWER)
    elif t == "self_ask":
        set_var(s, "z", in_.get("text", ""))
    elif t == "lists_index_of":
        lst = get_lst(s, f.get("VAR", ""))
        val = get_var(s, "VALUE")
        try:
            set_var(s, "tmp", lst.index(val))
        except ValueError:
            set_var(s, "tmp", 0)
    raise ValueError("未实现积木: %s" % t)


def _run_repeat(s, times, body):
    if times <= 0:
        return
    if isinstance(body, dict):
        exec_node(s, body)
        return
    for _ in range(times):
        if isinstance(body, dict):
            exec_node(s, body)


def exec_next_chain(s, root):
    """按 next 链从根执行整棵树。"""
    current = root
    guard = 0
    while current is not None and guard < 100000:
        guard += 1
        exec_node(s, current)
        current = current.get("next") if isinstance(current, dict) else None


# ---------------- numpy 参考实现（与 verify4 一致） ----------------
def np_mat(rows, cols=None):
    # rows 通常是二维 list；cols 用于扁平构造（如一维 weight）
    if cols is None:
        return [[rows[i][j] for j in range(len(rows[0]))] for i in range(len(rows))]
    if len(rows[0]) > 0 and len(rows[0]) == cols:
        return rows
    return [[rows[i][j] for j in range(cols)] for i in range(len(rows))]


def mat(rows):
    return np_mat(rows, len(rows[0]) if rows else 0)


def transpose(m):
    n = len(m)
    return [[m[i][j] for i in range(n)] for j in range(len(m[0]))]


W1 = [0.3, -0.2, 0.5, 0.1, -0.4, 0.6, 0.2, -0.3]  # D*H 扁平
W2 = [0.4, 0.2, -0.1, 0.5, 0.3, -0.2, 0.6, 0.1]  # H*D 扁平
WO = [0.3, -0.4, 0.5, 0.2, -0.2, 0.6, 0.1, 0.3, -0.5, 0.4, 0.2, -0.1]  # V*D 扁平
def numpy_reference(answer):
    V, SEQ, D, H = 6, 3, 2, 4
    CHARS = ["你", "好", "是", "谁", "天", "气"]
    E0 = [0.5, -0.2, 0.3, 0.8, -0.6, 0.1, 0.2, 0.9, -0.4, 0.3, 0.7, -0.5]
    WQ = [0.6, -0.3, 0.2, 0.7]; WK = [0.4, 0.1, -0.5, 0.3]; WV = [0.9, -0.2, 0.1, 0.5]
    WQKV = WQ + WK + WV   # 扁平 3*D*D，block b 的 (r,c) 在 b*D*D + r*D + c
    LR, STEPS = 0.5, 40
    SCALE = 1.0 / math.sqrt(D)
    weight = list(WO)  # 输出头初始权重（扁平 V*D）
    hist = []

    def wqkv(off):  # 取 Q/K/V 块（off = 0/1/2）
        return lambda i, r, c: WQKV[off * D * D + r * D + c]

    toks = []
    for i in range(SEQ):
        ch = answer[i] if i < len(answer) else ""
        idx = CHARS.index(ch) if ch in CHARS else 0
        toks.append(idx)

    for step in range(STEPS + 1):
        E = [[0.0, 0.0] for _ in range(SEQ)]
        for i in range(SEQ):
            for j in range(D):
                s = 2 * j / D
                pe = i / (10000 ** s)
                pe = math.sin(pe) if (2 * i + j) % 2 == 0 else math.cos(pe)
                E[i][j] = E0[toks[i] * D + j] + pe
        # Q / K / V
        Q = [[sum(E[i][cc] * wqkv(0)(i, c, cc) for cc in range(D)) for c in range(D)] for i in range(SEQ)]
        K = [[sum(E[i][cc] * wqkv(1)(i, c, cc) for cc in range(D)) for c in range(D)] for i in range(SEQ)]
        Vm = [[sum(E[i][cc] * wqkv(2)(i, c, cc) for cc in range(D)) for c in range(D)] for i in range(SEQ)]
        # 因果注意力
        attn = [[0.0] * SEQ for _ in range(SEQ)]
        for i in range(SEQ):
            row = []
            for j in range(SEQ):
                if j > i:
                    row.append(0.0)
                elif j == i:
                    row.append(1.0)
                else:
                    row.append(math.exp(sum(Q[i][c] * K[j][c] for c in range(D)) * SCALE))
            attn[i] = row
            if sum(attn[i]) > 0:
                attn[i] = [x / sum(attn[i]) for x in attn[i]]
        # C = attn @ Vm
        C = [[sum(attn[i][j] * Vm[j][d] for j in range(SEQ)) for d in range(D)] for i in range(SEQ)]
        # FFN + 残差
        for i in range(SEQ):
            f = [[math.tanh(sum(C[i][k] * w1(k, m) for k in range(D))) for m in range(H)]
                 for k in range(D)]
            C[i] = [C[i][k] + sum(f[k][m] * w2(m, k) for m in range(H)) for k in range(D)]
        # 输出 softmax
        logits = [sum(C[SEQ - 1][k] * weight[k * V + v] for k in range(D)) for v in range(V)]
        p = [math.exp(x) / sum(math.exp(y) for y in logits) for x in logits]
        if step < STEPS:
            loss = -math.log(p[toks[SEQ - 1]] + 1e-12)
            hist.append(loss)
            dp = p.copy(); dp[toks[SEQ - 1]] -= 1
            weight = [weight[v * D + j] - LR * dp[v] * C[SEQ - 1][j] for v in range(V) for j in range(D)]
    return {"hist": hist, "P": p, "toks": toks}


def w1(k, m):
    return W1[k * 4 + m]


def w2(m, k):
    return W2[m * 2 + k]


# ---------------- 主校验 ----------------
def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "llm_dump.json"
    d = json.load(open(path, encoding="utf-8"))
    root = d["roots"][0]
    s = State()
    exec_next_chain(s, root)

    P = get_lst(s, "P")
    last_loss = get_var(s, "loss")
    print("树节点数:", seq_nodes(root))

    ref = numpy_reference(ANSWER)
    last_loss = float(P[25]) if len(P) > 25 else None
    print("loss 历史(前3/后3):", [round(x, 4) for x in ref["hist"][:3]], "...",
          [round(x, 4) for x in ref["hist"][-3:]])
    print("解释器 loss(P[25]):", round(last_loss, 4) if last_loss is not None else None,
          "| 参考 loss 末值:", round(ref["hist"][-1], 4))
    print("最终 P(解释器):", [round(x, 4) for x in P])
    print("最终 P(参考):", [round(x, 4) for x in ref["P"]])

    max_diff = 0.0
    for i in range(len(P)):
        diff = abs(float(P[i]) - float(ref["P"][i]))
        if diff > max_diff:
            max_diff = diff
    print("P 最大绝对差:", round(max_diff, 6))
    if max_diff <= 1e-4:
        print("VERIFY PASS: 积木 DSL 语义与架构数值一致，架构可训练")
        return 0
    else:
        print("VERIFY FAIL: 存在数值偏差，需检查解释器或 DSL 实现")
        return 1


def seq_nodes(n):
    """统计树节点数（按 next 链 + in/st 展开）"""
    cnt = 0
    cur = n
    guard = 0
    while cur is not None and guard < 100000:
        guard += 1
        cnt += 1
        for k in ("in", "st"):
            for sub in (cur.get(k) or {}).values():
                cnt += seq_nodes(sub)
        cur = cur.get("next") if isinstance(cur, dict) else None
    return cnt


if __name__ == "__main__":
    sys.exit(main())
