# -*- coding: utf-8 -*-
"""把 kitten_block_dump 出来的积木树直接解释执行，并与独立参考实现逐值比对。

为什么要这一步：Kitten4 编辑器预览里的运行时拿不到值输入（value 全为 undefined），
所以无法在浏览器里读数。这里按积木的**实际结构**（dump 出来的连接关系）解释执行，
验证的是「我搭在编辑器里的这棵树」的逻辑，而不是我脑子里的设想。
"""
import json
import math
import os
import sys

import arch

HERE = os.path.dirname(os.path.abspath(__file__))


# ---------------- uuid -> 名字 ----------------
def var_map(k):
    """uuid -> 名字。变量表和列表表是两张独立的表，分别取。"""
    out = {}
    for kind in ("var", "list"):
        try:
            r = k("kitten_var_list", kind=kind)
        except Exception:
            continue
        for it in (r or {}).get("items", []):
            out[it["id"]] = it["name"]
    return out


class Interp:
    def __init__(self, names, dump):
        self.names = names          # uuid -> 变量/列表名
        self.env = {}
        self.dump = dump
        self.steps = 0

    # ---- 字段里的变量名 ----
    def vname(self, node, field="VAR"):
        raw = node.get("f", {}).get(field)
        if raw is None:
            raise RuntimeError("字段缺失 %s in %s" % (field, node.get("type")))
        return self.names.get(raw, raw)

    # ---- 表达式 ----
    def ev(self, n):
        if n is None:
            return None
        t = n["type"]
        f = n.get("f", {})
        ins = n.get("in", {})
        if t == "math_number":
            return float(f.get("NUM"))
        if t == "text":
            return f.get("TEXT", "")
        if t == "logic_boolean":
            return f.get("BOOL") == "TRUE"
        if t == "variables_get":
            return self.env.get(self.vname(n), 0)
        if t == "lists_get":
            return self.env.setdefault(self.vname(n), [])
        if t == "math_arithmetic":
            a, b = self.ev(ins["A"]), self.ev(ins["B"])
            o = f.get("OP")
            return {"ADD": lambda: a + b, "MINUS": lambda: a - b,
                    "MULTIPLY": lambda: a * b,
                    "DIVIDE": lambda: a / b if b else float("nan"),
                    "POWER": lambda: a ** b}[o]()
        if t == "math_single":
            a = self.ev(ins["NUM"])
            o = f.get("OP")
            return {"ROOT": lambda: math.sqrt(a), "ABS": lambda: abs(a),
                    "NEG": lambda: -a, "LN": lambda: math.log(a),
                    "LOG10": lambda: math.log10(a), "EXP": lambda: math.exp(a),
                    "POW10": lambda: 10 ** a}[o]()
        if t == "math_round":
            a = self.ev(ins["NUM"])
            o = f.get("OP")
            return {"ROUND": lambda: float(round(a)),
                    "ROUNDUP": lambda: math.ceil(a),
                    "ROUNDDOWN": lambda: math.floor(a)}[o]()
        if t == "math_modulo":
            a, b = self.ev(ins["DIVIDEND"]), self.ev(ins["DIVISOR"])
            return a - b * math.floor(a / b)
        if t == "logic_compare":
            a, b = self.ev(ins["A"]), self.ev(ins["B"])
            o = f.get("OP")
            return {"EQ": a == b, "NEQ": a != b, "LT": a < b,
                    "LTE": a <= b, "GT": a > b, "GTE": a >= b}[o]
        if t == "logic_operation":
            a, b = bool(self.ev(ins["A"])), bool(self.ev(ins["B"]))
            return a and b if f.get("OP") == "AND" else a or b
        if t == "logic_negate":
            return not bool(self.ev(ins["BOOL"]))
        if t == "lists_get_value":
            lst = self.ev(ins["VAR"])
            i = int(self.ev(ins["INDEX"]))
            typ = f.get("TYPE", "first")
            if not lst:
                return 0
            if typ == "last":
                return lst[-1]
            return lst[i] if 0 <= i < len(lst) else 0      # 0 基（实测）
        if t == "text_contain":
            a, b = self.ev(ins["TEXT1"]), self.ev(ins["TEXT2"])
            return str(b) in str(a)
        if t == "convert_type":
            v = self.ev(ins["original_value"])
            ty = f.get("type", "number")
            if ty == "number":
                return 1.0 if v is True else (0.0 if v is False else float(v or 0))
            if ty == "string":
                return "" if v is None else str(v)
            return bool(v)
        if t == "lists_length":
            return float(len(self.ev(ins["VAR"])))
        if t == "lists_index_of":
            lst = self.ev(ins["VAR"])
            v = self.ev(ins["VALUE"])
            try:
                return float(lst.index(v))
            except ValueError:
                return -1.0
        raise RuntimeError("未实现的表达式积木: " + t)

    # ---- 语句 ----
    def run(self, n):
        while n is not None:
            self.stmt(n)
            n = n.get("next")

    def stmt(self, n):
        t = n["type"]
        f = n.get("f", {})
        ins = n.get("in", {})
        st = n.get("st", {})
        if t == "start_on_click":
            return
        if t == "variables_set":
            self.env[self.vname(n)] = self.ev(ins.get("VALUE"))
            return
        if t == "change_variable":
            name = self.names.get(f.get("valname"), f.get("valname"))
            cur = self.env.get(name, 0)
            v = self.ev(ins.get("n"))
            self.env[name] = cur + v if f.get("method", "increase") == "increase" else cur - v
            return
        if t == "lists_append":
            self.ev(ins["VAR"]).append(self.ev(ins["VALUE"]))
            return
        if t == "lists_replace":
            lst = self.ev(ins["VAR"])
            i = int(self.ev(ins["INDEX"]))
            v = self.ev(ins["VALUE"])
            if f.get("TYPE", "first") == "last":
                lst[-1] = v
            else:
                lst[i] = v
            return
        if t == "lists_insert_value":
            lst = self.ev(ins["VAR"])
            lst.insert(int(self.ev(ins["INDEX"])), self.ev(ins["VALUE"]))
            return
        if t == "lists_delete":
            lst = self.ev(ins["VAR"])
            typ = f.get("TYPE", "first")
            if typ == "all":
                lst.clear()
            elif typ == "last":
                lst.pop()
            else:
                i = int(self.ev(ins["INDEX"]))
                if 0 <= i < len(lst):
                    lst.pop(i)
            return
        if t == "controls_if":
            for i in range(0, 8):
                key = "IF%d" % i
                if key in ins and bool(self.ev(ins[key])):
                    self.run(st.get("DO%d" % i))
                    return
            self.run(st.get("ELSE"))
            return
        if t == "repeat_n_times":
            cnt = int(self.ev(ins["times"]))
            for _ in range(cnt):
                self.steps += 1
                self.run(st.get("DO"))
            return
        if t == "warp":
            self.run(st.get("DO"))
            return
        if t in ("wait", "wait_until", "terminate", "stop", "self_dialog",
                 "self_dialog_wait", "show_hide_variable", "show_hide_list"):
            return          # 与数值无关
        raise RuntimeError("未实现的语句积木: " + t)


# ---------------- 参考实现 ----------------
def reference():
    V, D, H = arch.V, arch.D, arch.H
    E = list(arch.E0)
    W1 = list(arch.W10)
    b1 = list(arch.B10)
    W2 = list(arch.W20)
    b2 = list(arch.B20)
    lr = arch.LR
    t, target = arch.TARGET_TOKEN, arch.LABEL
    hist = []
    for _ in range(arch.STEPS):
        x = [E[t * D + i] for i in range(D)]
        h = []
        for j in range(H):
            s = b1[j] + sum(x[i] * W1[j * D + i] for i in range(D))
            h.append(math.tanh(s))
        s = [b2[k] + sum(h[j] * W2[k * H + j] for j in range(H)) for k in range(V)]
        p = [math.exp(v) for v in s]
        z = sum(p)
        p = [v / z for v in p]
        hist.append(-math.log(p[target]))
        d = [p[k] - (1.0 if k == target else 0.0) for k in range(V)]
        gw = [d[k] * h[j] for k in range(V) for j in range(H)]
        b2 = [b2[k] - lr * d[k] for k in range(V)]
        W2 = [W2[n] - lr * gw[n] for n in range(V * H)]
    return {"hist": hist, "W2": W2, "b2": b2}


def main():
    from lib import K
    k = K()
    dump_path = os.path.join(HERE, "arch_dump.json")
    with open(dump_path, encoding="utf-8") as f:
        dump = json.load(f)
    names = var_map(k)
    print("变量/列表表: %d 项" % len(names))

    it = Interp(names, dump)
    roots = dump["roots"]
    start = next((r for r in roots if r["type"].startswith("start_on_click")), None)
    if not start:
        print("找不到开始块"); return 1
    it.run(start)
    print("解释执行完毕，循环体执行 %d 轮" % it.steps)

    got = it.env
    ref = reference()

    def cmp(tag, a, b):
        if len(a) != len(b):
            print("%-6s 长度不一致 %d vs %d" % (tag, len(a), len(b))); return 1e9
        err = max(abs(x - y) for x, y in zip(a, b))
        print("%-6s n=%-3d max|diff|=%.3e  首值=%.6f 末值=%.6f" % (tag, len(a), err, a[0], a[-1]))
        return err

    e1 = cmp("hist", got.get("g", []), ref["hist"])   # 列表 g 存 loss 历史
    e2 = cmp("W2", got.get("W2", []), ref["W2"])
    e3 = cmp("b2", got.get("b2", []), ref["b2"])
    worst = max(e1, e2, e3)
    print("\n最大相对误差: %.3e  ->  %s" % (worst, "PASS" if worst < 1e-9 else "FAIL"))
    print("loss 曲线(前4/后4): %s ... %s" % ([round(v, 4) for v in ref["hist"][:4]],
                                             [round(v, 4) for v in ref["hist"][-4:]]))
    return 0 if worst < 1e-9 else 2


if __name__ == "__main__":
    sys.exit(main())
