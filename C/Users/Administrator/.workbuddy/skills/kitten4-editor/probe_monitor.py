# -*- coding: utf-8 -*-
"""验证 Kitten4 变量监视器是否是 DOM，并能否作为运行时读数通道。"""
import json
import time

from lib import K

k = K()
print("cid", k.cid)

# 1) 清空 + 建变量
print("clear:", k.clear().get("ok"))
try:
    print("var n:", k.var("n"))
except Exception as e:
    print("var n err:", e)

# 2) 搭 n=12345 ; 显示 n
seq = [
    {"t": "variables_set", "f": {"VAR": "n"}, "in": {"VALUE": 12345}},
    {"t": "show_hide_variable", "f": {"FUNC": "show", "VAR": "n"}},
]
r = k.build(seq, clear=True)
print("build:", json.dumps(r, ensure_ascii=False)[:400])

print("tree:")
k.pretty()

# 3) 运行前先看 DOM 里有没有 12345
def scan(tag):
    code = """
    (function(){
      var out = {tag: %s};
      var all = document.querySelectorAll('body *');
      var hits = [];
      for (var i = 0; i < all.length; i++) {
        var el = all[i];
        if (el.children.length) continue;            // 只看叶子
        var t = (el.textContent || '').trim();
        if (t === '12345') {
          var r = el.getBoundingClientRect();
          hits.push({cls: el.className && el.className.baseVal !== undefined ? el.className.baseVal : String(el.className),
                     tag: el.tagName, r: [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)]});
        }
      }
      out.hits = hits;
      out.monitors = [];
      var m = document.querySelectorAll('[class*="monitor"],[class*="Monitor"],[class*="variable"]');
      for (var j = 0; j < m.length && j < 20; j++) {
        var rr = m[j].getBoundingClientRect();
        out.monitors.push({cls: String(m[j].className), tag: m[j].tagName,
                           txt: (m[j].textContent||'').slice(0,40),
                           r: [Math.round(rr.left), Math.round(rr.top), Math.round(rr.width), Math.round(rr.height)]});
      }
      return JSON.stringify(out);
    })()
    """ % json.dumps(tag)
    return k.ev(code)

print("\n[before run]", scan("before"))

print("run:", k.run())
time.sleep(0.6)
print("[after run]", scan("after"))

time.sleep(1.0)
print("[after 1.6s]", scan("after2"))
