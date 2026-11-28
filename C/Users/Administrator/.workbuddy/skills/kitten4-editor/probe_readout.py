# -*- coding: utf-8 -*-
"""端到端验证：积木算数 -> 变量 -> 画笔条形 -> 像素解码 -> 与真值比对。"""
import json
import time

import numpy as np

from stage import Stage

st = Stage()
k = st.k

k("kitten_run", action="stop")
time.sleep(0.2)

# 确保变量存在
for name in ("n", "t"):
    try:
        k.var(name)
    except Exception as e:
        print("var", name, "err", e)


def num(v):
    return {"t": "math_number", "f": {"NUM": v}}


def arith(op, a, b):
    return {"t": "math_arithmetic", "f": {"OP": op}, "in": {"A": a, "B": b}}


TRUE_VAL = 37 * 23 / 1000.0

seq = [
    {"t": "clear_drawing"},
    # n = 37*23/1000
    {"t": "variables_set", "f": {"VAR": "n"},
     "in": {"VALUE": arith("DIVIDE", arith("MULTIPLY", num(37), num(23)), num(1000))}},
    # 校准条：正好 200 单位
    {"t": "self_set_pen_size", "in": {"size": 10}},
    {"t": "self_set_pen_color", "f": {"color": "#ff0000"}},
    {"t": "self_move_to", "in": {"x": -120, "y": 140}},
    {"t": "self_pen_down"},
    {"t": "self_move_to", "in": {"x": 80, "y": 140}},
    {"t": "self_pen_up"},
    # 数据条：长度 = n*200
    {"t": "self_move_to", "in": {"x": -120, "y": 60}},
    {"t": "self_pen_down"},
    {"t": "self_move_to", "in": {"x": arith("ADD", num(-120), arith("MULTIPLY", {"$v": "n"}, num(200))), "y": 60}},
    {"t": "self_pen_up"},
]

print("build:", json.dumps(k.build(seq, clear=True), ensure_ascii=False)[:150])
print("run:", k.run().get("ok"))
time.sleep(1.4)
k("kitten_run", action="stop")
time.sleep(0.25)

a = st.arr()
red = (a[:, :, 0] > 140) & (a[:, :, 1] < 90) & (a[:, :, 2] < 90)
print("red px:", int(red.sum()))
rows = np.nonzero(red.any(axis=1))[0]
print("rows with red:", rows.min() if len(rows) else None, rows.max() if len(rows) else None)

# 按行分段（两条独立水平线）
groups = []
cur = [rows[0]]
for r in rows[1:]:
    if r - cur[-1] <= 2:
        cur.append(r)
    else:
        groups.append(cur)
        cur = [r]
if rows.size:
    groups.append(cur)

spans = []
for g in groups:
    band = red[g[0]:g[-1] + 1]
    xs = np.nonzero(band.any(axis=0))[0]
    spans.append((int(xs.min()), int(xs.max()), int(xs.max() - xs.min() + 1), (int(g[0]), int(g[-1]))))
print("spans:", spans)

if len(spans) >= 2:
    cal, dat = spans[0][2], spans[1][2]
    got = dat / cal
    print("cal px=%d  data px=%d  -> n = %.4f  (true %.4f)  err=%.4f%%"
          % (cal, dat, got, TRUE_VAL, abs(got - TRUE_VAL) / TRUE_VAL * 100))
