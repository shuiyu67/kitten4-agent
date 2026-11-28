# -*- coding: utf-8 -*-
"""arch4 完整 LLM 架构的参考实现 + 积木树解释执行逐值比对。"""
import math
import numpy as np

import arch4 as A


def softmax(x):
    e = np.exp(np.asarray(x, dtype=float))
    return e / e.sum()


def reference(question):
    """numpy 参考实现，严格对应 arch4 的公式。"""
    V, SEQ, D, H = A.V, A.SEQ, A.D, A.H
    chars = A.CHARS
    # 分词
    toks = []
    for i in range(SEQ):
        ch = question[i] if i < len(question) else ""
        idx = chars.index(ch) if ch in chars else 0
        toks.append(idx)
    # E0 备份
    E0 = np.array(A.E0).reshape(V, D)
    Wqkv = np.array(A.WQKV[:3 * D * D]).reshape(3, D, D)
    W1 = np.array(A.W1).reshape(D, H)
    W2 = np.array(A.W2).reshape(H, D)
    Wo = np.array(A.WO).reshape(V, D)
    hist = []

    for step in range(A.STEPS + 1):
        # Embedding + 位置编码
        E = np.zeros((SEQ, D))
        for i in range(SEQ):
            for j in range(D):
                s = 2 * j / D
                pe = i / (10000 ** s)
                pe = math.sin(pe) if (2 * i + j) % 2 == 0 else math.cos(pe)
                E[i, j] = E0[toks[i], j] + pe
        # QKV
        Q = E @ Wqkv[0].T
        K = E @ Wqkv[1].T
        Vm = E @ Wqkv[2].T
        # 因果注意力
        attn = np.zeros((SEQ, SEQ))
        for i in range(SEQ):
            for j in range(SEQ):
                if j > i:
                    attn[i, j] = 0
                elif j == i:
                    attn[i, j] = 1  # 自己：score=Q·K/√D 后 softmax；单元素=1
                else:
                    attn[i, j] = np.exp(np.dot(Q[i], K[j]) * A.SCALE)
            if attn[i].sum() > 0:
                attn[i] = attn[i] / attn[i].sum()
        C = attn @ Vm
        # FFN + 残差
        for i in range(SEQ):
            f = np.tanh(C[i] @ W1)
            E[i] = C[i] + f @ W2
        # 输出 softmax
        logits = E[SEQ - 1] @ Wo.T
        p = softmax(logits)
        if step < A.STEPS:
            loss = -math.log(p[toks[SEQ - 1]] + 1e-12)
            hist.append(loss)
            # 反向到 Wo
            dp = p.copy()
            dp[toks[SEQ - 1]] -= 1
            dWo = np.outer(dp, E[SEQ - 1])
            Wo -= A.LR * dWo
    return {"hist": hist, "Wo": Wo.tolist(), "P": p.tolist(), "toks": toks}


def cmp(tag, a, b):
    if len(a) != len(b):
        print("%-8s len %d vs %d" % (tag, len(a), len(b)))
        return 1e9
    d = max((abs(float(x) - float(y)) for x, y in zip(a, b)), default=0.0)
    print("%-8s n=%-4d max|diff|=%.3e" % (tag, len(a), d))
    return d


if __name__ == "__main__":
    q = "你好"
    ref = reference(q)
    print("参考 toks:", ref["toks"])
    print("loss:", [round(v, 4) for v in ref["hist"][:3]], "...",
          [round(v, 4) for v in ref["hist"][-3:]])
    print("最终 P:", [round(v, 4) for v in ref["P"]])
    print("（解释器部分待 dump 出来后接上）")
