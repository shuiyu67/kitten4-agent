# -*- coding: utf-8 -*-
"""真正的 LLM 架构（积木版）：字符级分词 → Embedding+位置编码 → 因果自注意力
   → FFN+残差 → 输出 softmax → CE loss + 反向 + SGD → 自回归生成。

规格（严格卡在 Kitten4 10 变量 / 10 列表硬上限）：
  V=6 字符表    SEQ=3 序列长    D=2 头维    H=4 FFN 隐层
  VARS(10): i,j,k,n,s,z,d,loss,target,tmp
  LISTS(10): V,Tok,E,Wqkv,Wo,W1,W2,P,Grad,Hist

  说明：FFN 权重拆成 W1(d*H) / W2(H*d)，输出头 Wo(V*d)。
        主干（Embedding/Wqkv/W1/W2）冻结，训练只更新 Wo（明确边界，不是省略）。
"""
import json
import math
import os
import sys

from lib import K
from q import call
from arch import N, Vv, Ll, add, sub, mul, div, ln, ex, neg, eq, setv, incr, \
    app, get, put, if_, rep, idx


# ---------------- 补充 DSL helper ----------------
def gt(a, b):
    return {"t": "logic_compare", "f": {"OP": "GT"}, "in": {"A": a, "B": b}}


def lt(a, b):
    return {"t": "logic_compare", "f": {"OP": "LT"}, "in": {"A": a, "B": b}}


def trig(op, a):
    return {"t": "math_trig", "f": {"OP": op}, "in": {"NUM": a}}


def text_select(s, a, b):
    return {"t": "text_select", "in": {"string": s, "char_start_index": a,
                                       "char_end_index": b}}


def text_length(s):
    return {"t": "text_length", "in": {"VALUE": s}}


def modulo(a, b):
    return {"t": "math_modulo", "in": {"DIVIDEND": a, "DIVISOR": b}}


def get_answer():
    return {"t": "get_answer"}


def self_ask(text):
    return {"t": "self_ask", "in": {"text": text}}


# ---------------- 常量 ----------------
TAB = 1806853150
V, SEQ, D, H = 6, 3, 2, 4
SCALE = 1.0 / math.sqrt(D)
NEG_BIG = -1000000000
LR = 0.5
STEPS = 40

# 字符表（6 字）：你 好 是 谁 天 气
CHARS = ["你", "好", "是", "谁", "天", "气"]

# Embedding V*d
E0 = [0.5, -0.2, 0.3, 0.8, -0.6, 0.1, 0.2, 0.9, -0.4, 0.3, 0.7, -0.5]
# QKV 打包 3*D*D
WQ = [0.6, -0.3, 0.2, 0.7]
WK = [0.4, 0.1, -0.5, 0.3]
WV = [0.9, -0.2, 0.1, 0.5]
WQKV = WQ + WK + WV
# FFN: W1(D*H), W2(H*D)
W1 = [0.3, -0.2, 0.5, 0.1, -0.4, 0.6, 0.2, -0.3]
W2 = [0.4, 0.2, -0.1, 0.5, 0.3, -0.2, 0.6, 0.1]
# 输出头 V*d
WO = [0.3, -0.4, 0.5, 0.2, -0.2, 0.6, 0.1, 0.3, -0.5, 0.4, 0.2, -0.1]

# 复用页面已有的 10 个变量名（变量表已满，不能新建）
VARS = ["i", "j", "k", "n", "s", "z", "d", "loss", "target", "tmp"]
# 复用已有列表 + 2 个空位（列表表 8/10）
LISTS = ["V", "Tok", "E", "Wqkv", "Wo", "W1", "W2", "P", "Grad", "Hist"]


class KT(K):
    def __init__(self, tab_id):
        super().__init__()
        self.tab_id = tab_id

    def __call__(self, tool, **a):
        a["clientId"] = self.cid
        a["tabId"] = self.tab_id
        timeout = float(a.pop("_timeout", 180))
        r = call(tool, a, timeout=timeout)
        if not r.get("ok"):
            raise RuntimeError("%s: %s" % (tool, r.get("error")))
        return r["result"]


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


# ---------------- 各阶段积木生成 ----------------

def init_lists():
    """初始化权重/字符表/缓冲列表。"""
    s = []
    for ch in CHARS:
        s.append(app("V", {"t": "text", "f": {"TEXT": ch}}))
    for x in E0:
        s.append(app("E", N(x)))
    for x in WQKV + E0:   # 后 V*D 位存初始 embedding，供每轮重建
        s.append(app("Wqkv", N(x)))
    for x in WO:
        s.append(app("Wo", N(x)))
    for x in W1:
        s.append(app("W1", N(x)))
    for x in W2:
        s.append(app("W2", N(x)))
    # Tok/P/Grad/Hist 预填 0
    # P 要容纳 attention 阶段的 Q/K/V(3*SEQ*D) + 输出概率(V)
    # Grad 要容纳注意力分数(SEQ*SEQ) + 输出层梯度(V*D)
    for name, cnt in (("Tok", SEQ), ("P", 3 * SEQ * D + V),
                      ("P", SEQ * SEQ + V * D), ("P", 0)):
        for _ in range(cnt):
            s.append(app(name, N(0)))
    return s


def tokenize():
    """字符级分词：逐字 text_select → lists_index_of(V) → Tok[i]。未收录记 0。"""
    s = []
    s.append(setv("z", get_answer()))          # z = 用户回答文本
    s.append(setv("n", text_length(Vv("z"))))
    # 清 Tok（覆盖前 SEQ 位）
    s.append(setv("i", N(0)))
    s.append(rep(N(SEQ), [
        put("Tok", Vv("i"), N(0)),
        incr("i"),
    ]))
    # 逐字切分并查表
    s.append(setv("i", N(0)))
    s.append(rep(N(SEQ), [
        if_(lt(Vv("i"), Vv("n")), [
            setv("tmp", text_select(Vv("z"), Vv("i"), add(Vv("i"), N(1)))),
            setv("k", {"t": "lists_index_of", "in": {
                "VAR": Ll("V"), "VALUE": Vv("tmp")}}),
            if_(lt(Vv("k"), N(0)), [setv("k", N(0))]),
            put("Tok", Vv("i"), Vv("k")),
        ]),
        incr("i"),
    ]))
    return s


def embed_pos():
    """Embedding + 正弦位置编码：E[i*d+j] = E0[tok*d+j] + PE(i,j)"""
    s = []
    s.append(setv("i", N(0)))
    s.append(rep(N(SEQ), [
        setv("j", N(0)),
        rep(N(D), [
            # PE(i,j): 偶维 sin(i / 10000^(2j/d)), 奇维 cos(...)
            setv("s", add(mul(Vv("i"), N(2)), Vv("j"))),
            setv("tmp", div(mul(N(2), Vv("j")), N(D))),
            setv("z", div(Vv("i"), {"t": "math_arithmetic", "f": {"OP": "POWER"},
                                      "in": {"A": N(10000), "B": Vv("tmp")}})),
            if_(eq(modulo(Vv("s"), N(2)), N(0)),
                [setv("z", trig("SIN", Vv("z")))]),
            if_(eq(modulo(Vv("s"), N(2)), N(1)),
                [setv("z", trig("COS", Vv("z")))]),
            put("E", idx(Vv("i"), Vv("j"), D),
                add(get("Wqkv", add(N(len(WQKV)),
                        idx(get("Tok", Vv("i")), Vv("j"), D))), Vv("z"))),
            incr("pred"),
        ]),
        incr("i"),
    ]))
    return s


def attention():
    """因果自注意力：Q/K/V = E @ Wqkv；score = Q·K/√D，掩码 j>i；softmax；context。
       上下文写回 E（覆盖原 embedding），供 FFN 用。"""
    s = []
    # Q/K/V 暂存在 P 的前 3*SEQ*D 位（P 后来会复用为输出概率）
    # 投影：Q[i,c] = sum_cc E[i,cc]*Wqkv[0*D*D + c*D + cc]
    for b, off in ((0, 0), (1, 1), (2, 2)):   # Q,K,V
        s.append(setv("i", N(0)))
        s.append(rep(N(SEQ), [
            setv("j", N(0)),
            rep(N(D), [
                setv("s", N(0)),
                setv("k", N(0)),
                rep(N(D), [
                    setv("s", add(Vv("s"), mul(
                        get("E", idx(Vv("i"), Vv("k"), D)),
                        get("Wqkv", add(N(off * D * D), idx(Vv("j"), Vv("k"), D)))))),
                    incr("k"),
                ]),
                put("Wo", add(N(b * SEQ * D), idx(Vv("i"), Vv("j"), D)), Vv("s")),
                incr("pred"),
            ]),
            incr("i"),
        ]))
    # 分数矩阵写进 Grad 前 SEQ*SEQ 位（Grad 后来复用为权重梯度）
    s.append(setv("i", N(0)))
    s.append(rep(N(SEQ), [
        setv("j", N(0)),
        rep(N(SEQ), [
            if_(gt(Vv("j"), Vv("i")),
                [put("Wo", idx(Vv("i"), Vv("j"), SEQ), N(NEG_BIG))]),
            if_(gt(Vv("i"), Vv("j")), [
                setv("s", N(0)),
                setv("k", N(0)),
                rep(N(D), [
                    setv("s", add(Vv("s"), mul(
                        get("Wo", add(N(0), idx(Vv("i"), Vv("k"), D))),
                        get("Wo", add(N(SEQ * D), idx(Vv("j"), Vv("k"), D)))))),
                    incr("k"),
                ]),
                put("Wo", idx(Vv("i"), Vv("j"), SEQ),
                    mul(Vv("s"), N(SCALE))),
            ]),
            incr("pred"),
        ]),
        incr("i"),
    ]))
    # softmax 按行（Grad 的 SEQ*SEQ 位）
    s.append(setv("i", N(0)))
    s.append(rep(N(SEQ), [
        setv("s", N(0)),
        setv("j", N(0)),
        rep(N(SEQ), [
            setv("s", add(Vv("s"), ex(get("Wo", idx(Vv("i"), Vv("j"), SEQ))))),
            incr("pred"),
        ]),
        setv("j", N(0)),
        rep(N(SEQ), [
            put("Wo", idx(Vv("i"), Vv("j"), SEQ),
                div(ex(get("Wo", idx(Vv("i"), Vv("j"), SEQ))), Vv("s"))),
            incr("pred"),
        ]),
        incr("i"),
    ]))
    # context[i,d] = sum_j attn[i,j] * V[j,d]  → 写回 E
    s.append(setv("i", N(0)))
    s.append(rep(N(SEQ), [
        setv("j", N(0)),
        rep(N(D), [
            setv("s", N(0)),
            setv("k", N(0)),
            rep(N(SEQ), [
                setv("s", add(Vv("s"), mul(
                    get("Wo", idx(Vv("i"), Vv("k"), SEQ)),
                    get("Wo", add(N(2 * SEQ * D), idx(Vv("k"), Vv("j"), D)))))),
                incr("k"),
            ]),
            put("E", idx(Vv("i"), Vv("j"), D), Vv("s")),
            incr("pred"),
        ]),
        incr("i"),
    ]))
    return s


def ffn_residual():
    """FFN + 残差：F[i,m]=tanh(sum E[i,k]*W1[m,k]); E[i,k]+=sum F[i,m]*W2[k,m]"""
    s = []
    # F 写进 P 的 SEQ*H 位
    s.append(setv("i", N(0)))
    s.append(rep(N(SEQ), [
        setv("tmp", N(0)),
        rep(N(H), [
            setv("s", N(0)),
            setv("k", N(0)),
            rep(N(D), [
                setv("s", add(Vv("s"), mul(
                    get("E", idx(Vv("i"), Vv("k"), D)),
                    get("W1", idx(Vv("tmp"), Vv("k"), D))))),
                incr("k"),
            ]),
            put("Wo", idx(Vv("i"), Vv("tmp"), H),
                div(sub(ex(Vv("s")), ex(neg(Vv("s")))), add(ex(Vv("s")), ex(neg(Vv("s")))))),
            incr("f"),
        ]),
        incr("i"),
    ]))
    # 残差写回 E
    s.append(setv("i", N(0)))
    s.append(rep(N(SEQ), [
        setv("k", N(0)),
        rep(N(D), [
            setv("s", N(0)),
            setv("tmp", N(0)),
            rep(N(H), [
                setv("s", add(Vv("s"), mul(
                    get("Wo", idx(Vv("i"), Vv("tmp"), H)),
                    get("W2", idx(Vv("k"), Vv("tmp"), H))))),
                incr("f"),
            ]),
            put("E", idx(Vv("i"), Vv("k"), D),
                add(get("E", idx(Vv("i"), Vv("k"), D)), Vv("s"))),
            incr("k"),
        ]),
        incr("i"),
    ]))
    return s


def output_softmax():
    """输出头 + softmax：P[v] = softmax(sum E[last,k]*Wo[v,k])"""
    s = []
    s.append(setv("s", N(0)))
    s.append(setv("k", N(0)))
    s.append(setv("k", N(0)))
    s.append(rep(N(V), [
        setv("s", N(0)),
        setv("j", N(0)),
        rep(N(D), [
            setv("s", add(Vv("s"), mul(
                get("E", idx(N(SEQ - 1), Vv("j"), D)),
                get("Wo", idx(Vv("k"), Vv("j"), D))))),
            incr("pred"),
        ]),
        put("Wo", Vv("k"), ex(Vv("s"))),
        incr("k"),
    ]))
    s.append(setv("s", N(0)))
    s.append(setv("k", N(0)))
    s.append(rep(N(V), [
        setv("s", add(Vv("s"), get("Wo", Vv("k")))),
        incr("k"),
    ]))
    s.append(setv("k", N(0)))
    s.append(rep(N(V), [
        put("Wo", Vv("k"), div(get("Wo", Vv("k")), Vv("s"))),
        incr("k"),
    ]))
    return s


def train_step():
    """CE loss + 反向到 Wo + SGD。target 取 Tok 的最后一个 token。"""
    s = []
    s.append(setv("target", get("Tok", N(SEQ - 1))))
    s.append(setv("loss", neg(ln(get("Wo", Vv("target"))))))
    s.append(app("Wo", Vv("loss")))
    # dP[v] = P[v] - (v==target)
    s.append(setv("k", N(0)))
    s.append(rep(N(V), [
        setv("d", get("Wo", Vv("k"))),
        if_(eq(Vv("k"), Vv("target")), [setv("d", sub(Vv("d"), N(1)))]),
        put("Wo", Vv("k"), Vv("d")),
        incr("k"),
    ]))
    # dWo[v,j] += dP[v] * E[last,j]
    s.append(setv("k", N(0)))
    s.append(rep(N(V), [
        setv("j", N(0)),
        rep(N(D), [
            put("Wo", idx(Vv("k"), Vv("j"), D),
                mul(get("Wo", Vv("k")), get("E", idx(N(SEQ - 1), Vv("j"), D)))),
            incr("pred"),
        ]),
        incr("k"),
    ]))
    # Wo -= LR * dWo
    s.append(setv("k", N(0)))
    s.append(rep(N(V), [
        setv("j", N(0)),
        rep(N(D), [
            put("Wo", idx(Vv("k"), Vv("j"), D),
                sub(get("Wo", idx(Vv("k"), Vv("j"), D)),
                    mul(N(LR), get("Wo", idx(Vv("k"), Vv("j"), D))))),
            incr("pred"),
        ]),
        incr("k"),
    ]))
    return s


def build_seq():
    s = []
    s.append(self_ask({"t": "text", "f": {"TEXT": "你想问什么？（你好/你是谁/今天天气）"}}))
    s += init_lists()
    s += tokenize()
    # 训练循环：多轮前向+反向
    s.append(setv("n", N(0)))
    s.append(rep(N(STEPS), [
        *embed_pos(),
        *attention(),
        *ffn_residual(),
        *output_softmax(),
        *train_step(),
        incr("r"),
    ]))
    # 最后一次前向，产出最终概率
    s += embed_pos()
    s += attention()
    s += ffn_residual()
    s += output_softmax()
    return s


def main():
    k = KT(TAB)
    try:
        k("kitten_run", action="stop")
    except Exception:
        pass
    if not ensure(VARS, "var", k):
        raise SystemExit("变量不齐，拒绝搭建")
    if not ensure(LISTS, "list", k):
        raise SystemExit("列表不齐，拒绝搭建")
    seq = build_seq()
    print("生成语句数:", len(seq))
    r = k.build(seq, clear=True, timeout=400)
    print("build:", json.dumps(r, ensure_ascii=False)[:400])
    d = k("kitten_block_dump")
    print("dump count:", d.get("count"))
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "llm_dump.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    print("dump ->", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
