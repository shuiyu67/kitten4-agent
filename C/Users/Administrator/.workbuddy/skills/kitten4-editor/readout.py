# -*- coding: utf-8 -*-
"""运行时数值读数通道。

结论（实测）：Kitten4 的舞台是 WebGL + 私有渲染器，没有可读文本出口：
  - self_dialog / stamp / ask 的问句都不落到 DOM，也不走 2D fillText
  - 变量监视器读的是编辑器侧快照，运行期不回写，恒为初始值
  - __KITTEN_TEST__.get_canvas_screenshot 未开 preserveDrawingBuffer，直接读是花屏

唯一可靠的出口是「角色的几何量」：set_position / move_to。做法是把数值编码成
	x = v * SCALE - BIAS
然后在运行态截图，和「x = 0 的参考帧」做有符号差分，两块区域的重心差就是位移。
整个解码在本机 numpy 完成，位图不进模型上下文。
"""
import time

import numpy as np

from lib import K
from stage import Stage

UNITS_PER_STAGE = 480.0   # 竖版舞台宽度（单位）


class Readout:
    def __init__(self, k=None, st=None):
        self.k = k or K()
        self.st = st or Stage(self.k)
        self.ref = None        # x=0 参考帧
        self.ref_y = None      # y=0 参考帧（可选）
        self._upp = None       # units per px，标定后填

    # ---------- 采集 ----------
    def frame(self, seq, hold=2.5, settle=0.75):
        """跑一段程序（末尾追加 wait 保持状态），运行中截图，再停止。"""
        self.k("kitten_run", action="stop")
        time.sleep(0.15)
        self.k.build(list(seq) + [{"t": "wait", "in": {"time": hold}}], clear=True)
        self.k.run()
        time.sleep(settle)
        try:
            img = self.st.arr()
        finally:
            self.k("kitten_run", action="stop")
            time.sleep(0.15)
        return img

    def make_ref(self):
        self.ref = self.frame([{"t": "self_move_to", "in": {"x": 0, "y": 0}}])
        return self.ref

    # ---------- 解码 ----------
    @staticmethod
    def _centroid(mask):
        ys, xs = np.nonzero(mask)
        if len(xs) == 0:
            return None
        return float(xs.mean()), float(ys.mean()), len(xs)

    def shift(self, img, ref=None, thr=24):
        """img 相对 ref 的角色位移 (dx, dy)，单位=像素。"""
        ref = self.ref if ref is None else ref
        d = (img.astype(np.int32) - ref.astype(np.int32)).sum(axis=2)
        new = d > thr          # 角色现在在这儿
        old = d < -thr         # 角色原来在这儿
        c_new, c_old = self._centroid(new), self._centroid(old)
        if not c_new or not c_old:
            return None
        return c_new[0] - c_old[0], c_new[1] - c_old[1], c_new[2], c_old[2]

    def calibrate(self, probe_units=100.0):
        """用 x=probe_units 的已知位移标定 units/px。"""
        if self.ref is None:
            self.make_ref()
        img = self.frame([{"t": "self_move_to", "in": {"x": probe_units, "y": 0}}])
        s = self.shift(img)
        if not s:
            raise RuntimeError("标定失败：找不到角色位移")
        self._upp = probe_units / abs(s[0])
        return self._upp, s

    # ---------- 对外接口 ----------
    def read_x(self, x_blocks, settle=0.75):
        """跑程序把角色 x 设成 x_blocks 表达式，读回像素位移换算成单位。"""
        if self._upp is None:
            self.calibrate()
        img = self.frame([{"t": "self_move_to", "in": {"x": x_blocks, "y": 0}}], settle=settle)
        s = self.shift(img)
        if not s:
            return None, None
        return s[0] * self._upp, s


def num(v):
    return {"t": "math_number", "f": {"NUM": v}}


def arith(op, a, b):
    return {"t": "math_arithmetic", "f": {"OP": op}, "in": {"A": a, "B": b}}


if __name__ == "__main__":
    ro = Readout()
    upp, s = ro.calibrate(100)
    print("units/px = %.4f  shift=%s" % (upp, s))
    for target in (50, -80, 200):
        got, raw = ro.read_x(num(target))
        print("set x=%-5s -> read %-8s (raw dx=%.1f) err=%.1f"
              % (target, None if got is None else round(got, 1),
                 raw[0] if raw else 0, abs((got or 0) - target)))
