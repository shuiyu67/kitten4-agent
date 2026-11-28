# -*- coding: utf-8 -*-
"""探测 Kitten4 舞台渲染通道：是 2D canvas 还是 WebGL；能否 hook 到绘制文字。"""
import json

from lib import K

k = K()

info = k.ev(r"""
(function(){
  var cs = document.querySelectorAll('canvas');
  var out = [];
  for (var i = 0; i < cs.length; i++) {
    var c = cs[i];
    var r = c.getBoundingClientRect();
    var kin = 'none';
    // 已绑定 2d 上下文时再取 2d 会返回同一对象；已绑定 webgl 返回 null
    try {
      if (c.getContext('2d')) kin = '2d';
    } catch(e) { kin = 'err:' + e.message; }
    if (kin === 'none') { try { if (c.getContext('webgl') || c.getContext('webgl2') || c.getContext('experimental-webgl')) kin = 'webgl'; } catch(e){} }
    out.push({i:i, w:c.width, h:c.height, r:[Math.round(r.left),Math.round(r.top),Math.round(r.width),Math.round(r.height)], kind:kin});
  }
  return JSON.stringify({canvases: out, has2D: typeof CanvasRenderingContext2D});
})()
""")
print("[canvas]", info)

# 打补丁：记录所有 fillText / strokeText
patch = k.ev(r"""
(function(){
  if (window.__K4_DRAWN__) return 'already';
  window.__K4_DRAWN__ = [];
  var rec = function(tag){
    return function(text, x, y){
      try {
        window.__K4_DRAWN__.push({t: String(text), x: Math.round(x), y: Math.round(y),
                                  f: this.font, s: String(this.fillStyle||''), k: tag});
        if (window.__K4_DRAWN__.length > 4000) window.__K4_DRAWN__.splice(0, 2000);
      } catch(e){}
      return tag === 'fill' ? this.__fillText_orig(text, x, y) : this.__strokeText_orig(text, x, y);
    };
  };
  var P = CanvasRenderingContext2D.prototype;
  P.__fillText_orig = P.fillText;
  P.__strokeText_orig = P.strokeText;
  P.fillText = rec('fill');
  P.strokeText = rec('stroke');
  return 'patched';
})()
""")
print("[patch]", patch)

print("run:", k.run())
import time
time.sleep(1.2)

drawn = k.ev("JSON.stringify((window.__K4_DRAWN__||[]).slice(-60))")
print("[drawn]", drawn[:3000])
