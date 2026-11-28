# -*- coding: utf-8 -*-
"""监视器文本通道。

Kitten4 的变量/列表监视器是用 2D canvas 画文字、再当纹理贴到 WebGL 舞台上的。
所以只要 hook CanvasRenderingContext2D.prototype.fillText，就能拿到监视器上的
全部文本 —— 这是目前唯一稳定、精确、零截图的运行时读数出口。

用法：
    mon = Mon(k)
    mon.reset(); k.run(); time.sleep(0.8)
    mon.value()        # 单个监视器的当前值字符串
"""
import json

# 一次安装、多次替换 recorder：避免反复包装 fillText 造成重复记录
INSTALL = r"""
(function(){
  window.__K4_DRAWN__ = window.__K4_DRAWN__ || [];
  if (!window.__K4_CIDMAP__) { window.__K4_CIDMAP__ = new WeakMap(); window.__K4_CIDN__ = 0; }
  var P = CanvasRenderingContext2D.prototype;
  if (!P.__ft_orig) {
    P.__ft_orig = P.fillText;
    P.fillText = function(text, x, y){
      try {
        if (window.__K4_REC__) window.__K4_REC__(this, String(text), x, y);
      } catch(e) {}
      return P.__ft_orig.call(this, text, x, y);
    };
  }
  window.__K4_REC__ = function(ctx, text, x, y){
    var c = ctx.canvas;
    if (!window.__K4_CIDMAP__.has(c)) window.__K4_CIDMAP__.set(c, ++window.__K4_CIDN__);
    var buf = window.__K4_DRAWN__;
    if (buf.length > 6000) buf.splice(0, 3000);
    buf.push({t: text, cid: window.__K4_CIDMAP__.get(c),
              w: c.width, h: c.height,
              x: Math.round(x), y: Math.round(y), sz: ctx.font,
              col: String(ctx.fillStyle || '')});
  };
  return 'ok';
})()
"""


class Mon:
    def __init__(self, k):
        self.k = k
        self.k.ev(INSTALL)

    def reset(self):
        self.k.ev("(function(){window.__K4_DRAWN__.length = 0; return 'ok';})()")
        self.k.ev(INSTALL)

    def raw(self):
        s = self.k.ev("JSON.stringify(window.__K4_DRAWN__||[])")
        try:
            return json.loads(s)
        except Exception:
            return []

    def by_canvas(self, arr=None):
        """{cid: [(font, 文本), ...]}，保留绘制顺序。"""
        arr = self.raw() if arr is None else arr
        out = {}
        for it in arr:
            if "cid" not in it:
                continue      # 兼容早期探测脚本留下的旧 hook 记录
            out.setdefault(it["cid"], []).append((it["w"], it["h"], it["t"], it["col"]))
        return out

    @staticmethod
    def _dedupe(seq):
        out = []
        for s in seq:
            if not out or out[-1] != s:
                out.append(s)
        return out

    def value(self, arr=None):
        """单监视器场景：返回该监视器最近一次绘制的“值”文本（标签先画、值后画）。"""
        g = self.by_canvas(arr)
        if not g:
            return None
        best = None
        for cid, items in g.items():
            texts = self._dedupe([t for (_w, _h, t, _c) in items])
            if len(texts) >= 2:
                best = texts
        return best

    def summary(self, arr=None):
        g = self.by_canvas(arr)
        out = []
        for cid, items in g.items():
            w, h = items[0][0], items[0][1]
            texts = self._dedupe([t for (_w, _h, t, _c) in items])
            out.append({"cid": cid, "canvas": [w, h], "texts": texts[:10]})
        return out
