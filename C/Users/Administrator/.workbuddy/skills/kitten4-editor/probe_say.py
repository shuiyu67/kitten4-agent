# -*- coding: utf-8 -*-
"""验证 say 气泡是否也走 fillText；并验证监视器数值会更新。"""
import json
import time

from lib import K

k = K()

PATCH = r"""
(function(){
  if (!window.__K4_DRAWN__) {
    window.__K4_DRAWN__ = [];
    var P = CanvasRenderingContext2D.prototype;
    P.__ft = P.fillText;
    P.fillText = function(text, x, y){
      try {
        if (window.__K4_DRAWN__.length > 8000) window.__K4_DRAWN__.splice(0, 4000);
        window.__K4_DRAWN__.push({t: String(text), x: Math.round(x), y: Math.round(y),
                                  f: this.font, s: String(this.fillStyle || '')});
      } catch(e){}
      return this.__ft(text, x, y);
    };
    P.__st = P.strokeText;
  }
  window.__K4_DRAWN__.length = 0;
  return 'ok';
})()
"""

print("[patch]", k.ev(PATCH))

seq = [
    {"t": "variables_set", "f": {"VAR": "n"}, "in": {"VALUE": 12345}},
    {"t": "self_dialog", "in": {"TEXT": "RESULT_98765"}},
    {"t": "show_hide_variable", "f": {"FUNC": "show", "VAR": "n"}},
]
print("build:", json.dumps(k.build(seq, clear=True), ensure_ascii=False)[:200])
k.pretty()

print("[reset]", k.ev(PATCH))
print("run:", k.run().get("ok"))
time.sleep(0.9)

raw = k.ev("JSON.stringify(window.__K4_DRAWN__||[])")
arr = json.loads(raw) if raw and raw.startswith("[") else []
print("total draws:", len(arr))

# 去重保序
seen = []
for it in arr:
    if not seen or seen[-1]["t"] != it["t"]:
        seen.append(it)
print("collapsed (%d):" % len(seen))
for it in seen[:40]:
    print("   ", json.dumps(it, ensure_ascii=False))
