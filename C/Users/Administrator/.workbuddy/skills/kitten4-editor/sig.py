"""本地查积木签名：直接读 blocks.json，不碰编辑器、不耗 token。

    python sig.py                 # 全部类型名（按前缀分组）
    python sig.py lists           # 模糊搜类型名
    python sig.py lists_append    # 打印某类的输入名/字段名/可选值
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DB = json.load(open(os.path.join(HERE, "blocks.json"), encoding="utf-8"))


def show(t):
    v = DB.get(t)
    if not v:
        print("没有这个类型:", t)
        return
    if v.get("error"):
        print(t, "-> 不可用:", v["error"])
        return
    print("==", t, "| next=%s prev=%s output=%s" % (v.get("next"), v.get("prev"), v.get("output")))
    for i in v.get("in") or []:
        print("   in  %-12s check=%s" % (i["n"], i.get("check")))
    for s in v.get("st") or []:
        print("   st  %-12s" % s["n"])
    for f in v.get("f") or []:
        line = "   f   %-12s cls=%s" % (f["n"], f.get("cls"))
        if f.get("opt"):
            line += " opt=%s" % f["opt"]
        elif f.get("v") is not None:
            line += " default=%r" % f["v"]
        print(line)


def main():
    if len(sys.argv) < 2:
        from collections import defaultdict
        groups = defaultdict(list)
        for k in DB:
            groups[k.split("_")[0]].append(k)
        for g in sorted(groups):
            print("%-14s %s" % (g, " ".join(sorted(groups[g]))))
        print("\n共 %d 类；用法: python sig.py <类型或关键词>" % len(DB))
        return
    q = sys.argv[1]
    if q in DB:
        show(q)
        return
    hits = [k for k in DB if q in k]
    if not hits:
        print("没有匹配:", q)
        return
    if len(hits) == 1:
        show(hits[0])
        return
    print("匹配 %d 个:" % len(hits))
    for h in sorted(hits):
        print(" ", h)


if __name__ == "__main__":
    main()
