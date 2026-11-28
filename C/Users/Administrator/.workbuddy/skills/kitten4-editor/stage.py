# -*- coding: utf-8 -*-
"""舞台像素通道（可靠版）。

为什么不用 __KITTEN_TEST__.get_canvas_screenshot：舞台是 WebGL 画布且未开
preserveDrawingBuffer，直接读出来是花屏 / 陈旧缓冲。改为 CDP 带 clip 的
Page.captureScreenshot —— 走合成器，拿到的是用户真正看到的舞台。
整个流程在本机完成，位图不进模型上下文。
"""
import base64
import io
import time

import numpy as np
from PIL import Image

from lib import K


class Stage:
    def __init__(self, k=None):
        self.k = k or K()
        self._rect = None

    def rect(self, refresh=False):
        if self._rect and not refresh:
            return self._rect
        r = self.k.ev(r"""
        (function(){
          var cs = document.querySelectorAll('canvas');
          for (var i = 0; i < cs.length; i++) {
            var b = cs[i].getBoundingClientRect();
            if (b.width > 50 && b.height > 50) {
              return JSON.stringify([Math.round(b.left), Math.round(b.top),
                                     Math.round(b.width), Math.round(b.height)]);
            }
          }
          return 'null';
        })()
        """)
        if not r or r == "null":
            raise RuntimeError("找不到舞台画布")
        self._rect = [int(v) for v in r.strip("[]").split(",")]
        return self._rect

    def png(self):
        """舞台区域 PNG（全页截图 + 本地裁剪，scale 自适应 DPR）。"""
        x, y, w, h = self.rect()
        r = self.k("kitten_screenshot")
        im = Image.open(io.BytesIO(base64.b64decode(r["base64"]))).convert("RGB")
        vw = float(self.k.ev("String(window.innerWidth)"))
        s = im.width / vw
        box = (int(round(x * s)), int(round(y * s)),
               int(round((x + w) * s)), int(round((y + h) * s)))
        buf = io.BytesIO()
        im.crop(box).save(buf, "PNG")
        return buf.getvalue()

    def arr(self):
        im = Image.open(io.BytesIO(self.png())).convert("RGB")
        return np.asarray(im).astype(np.int16)

    def save(self, path):
        with open(path, "wb") as f:
            f.write(self.png())
        return path

    @staticmethod
    def diff(a, b, thr=12):
        m = np.abs(a - b).max(axis=2) > thr
        if not m.any():
            return m, None
        ys, xs = np.nonzero(m)
        return m, (int(xs.min()), int(xs.max()), int(ys.min()), int(ys.max()))

    @staticmethod
    def ascii_map(a, cols=44, rows=34, thr=18):
        flat = a.reshape(-1, 3)
        colors, counts = np.unique(flat, axis=0, return_counts=True)
        bg = colors[counts.argmax()]
        mask = np.abs(a - bg).max(axis=2) > thr
        H, W = mask.shape
        bh, bw = max(1, H // rows), max(1, W // cols)
        out = []
        for gy in range(rows):
            line = ""
            for gx in range(cols):
                blk = mask[gy * bh:(gy + 1) * bh, gx * bw:(gx + 1) * bw]
                line += "X" if blk.mean() > 0.25 else ("x" if blk.any() else ".")
            out.append(line)
        return bg, out


if __name__ == "__main__":
    st = Stage()
    print("rect:", st.rect())
    a = st.arr()
    print("bitmap:", a.shape)
    time.sleep(0.4)
    b = st.arr()
    m, bb = st.diff(a, b)
    print("idle changed px:", int(m.sum()), "bbox:", bb)
    bg, lines = st.ascii_map(b)
    print("bg:", bg.tolist())
    for i, l in enumerate(lines):
        print("%2d %s" % (i, l))
