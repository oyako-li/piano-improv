"""計画どおりに体を動かす制御（台本の弾き手）と、シミュで 1 曲弾いて打鍵を記録すること。

台本の弾き手は、学習した方策の土台（方策はこの上に補正を足す）であり、比べる相手でもある。
打鍵の記録は MIDI と同じ形（音高・押した時刻・離した時刻・強さ）。実物の鍵盤をつないだら、同じ形で受ける。
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import mujoco
import numpy as np

from . import keyboard as K
from .plan import Plan
from .scene import FINGERS, BodySpec, Index

SCRIPT = "scripted-v3"  # 台本の弾き手の版。変えたら方策は v0 から学び直す（方策は台本への補正なので）
CTRL_DT = 0.01          # 制御の周期（100Hz）
HOVER = 0.28            # 待つときの指の持ち上げ [rad]
V_FRONT_REF = 0.6       # 手前の端の速さ [m/s] がこの値で強さ 127
RELIFT = 0.04           # 同じ指で押し直すときに、指を上げておく時間
ARRIVE = 0.5            # 指先が狙う鍵の中心から、鍵の幅のこの割合の内に来てから押し下げる
LATE = 0.04             # 押し始めがこれより遅れるなら、その音は押さない（遅れた打鍵は余計な音になる）
# 強さ → (押し下げの速さ [rad/s], 押し始めから鳴るまでの時間 [s])。白鍵 False・黒鍵 True。tools/body_calib.py で測る
# 表: (強さの並び, 速さの並び, 遅れの並び)。表の外の強さは端の値（黒鍵は強く鳴らせる上限が白鍵より低い）
PRESS = {False: ([23, 29, 39, 42, 49, 73, 88, 91, 98, 117], [2, 2.5, 3, 3.5, 4, 5, 6, 7, 8, 10],
                 [0.2525, 0.2025, 0.1725, 0.1525, 0.1325, 0.1125, 0.0925, 0.0825, 0.0825, 0.0625]),
         True: ([25, 32, 40, 54, 63, 74, 76, 89], [1.5, 2, 2.5, 3, 3.5, 4, 5, 6],
                [0.2825, 0.2125, 0.1725, 0.1525, 0.1325, 0.1225, 0.1025, 0.0925])}


@dataclass
class KeyEvent:
    pitch: int
    t_on: float
    t_off: float
    vel: int


class Scripted:
    """計画から、各時刻の関節の目標（アクチュエータの ctrl）を作る。"""

    def __init__(self, model: mujoco.MjModel, ix: Index, spec: BodySpec, plan: Plan, home: dict):
        self.m, self.ix, self.spec, self.plan = model, ix, spec, plan
        self.ctrl = np.zeros(model.nu)
        self.hx = dict(home)
        for h in spec.hands:
            self.ctrl[ix.act[f"{h}_x"]] = home[h]
            for k, n in enumerate(FINGERS):
                self.ctrl[ix.act[f"{h}_{n}_flex"]] = self._phi_contact(h, k, 0.0) - HOVER
        # 指ごとの音の並び
        self.fnotes: dict[tuple[str, int], list] = {}
        for tg in plan.targets:
            self.fnotes.setdefault((tg.hand, tg.finger), []).append(tg)
        self.fpos = {key: 0 for key in self.fnotes}
        # 同じ指で続けて押すとき：次の押し始めより前に、鍵が戻るだけ指を上げる時間を空けて離す
        for ns in self.fnotes.values():
            ns.sort(key=lambda g: g.t_on)
            for a_, b_ in zip(ns, ns[1:]):
                a_.t_off = max(a_.t_on + 0.03, min(a_.t_off, b_.t_on - self.lead(b_.vel, K.is_black(b_.pitch)) - RELIFT))
        self.cpos = {h: 0 for h in spec.hands}
        self.cur: dict[tuple[str, int], object] = {}      # 指ごとのいま狙っている音（方策の観測に使う）
        self.go: dict[tuple[str, int], object] = {}       # 指ごとの、押し下げを始めた音（着いてから押す）
        self.gow: dict[tuple[str, int], float] = {}       # その音の押し下げの速さ

    def lead(self, vel: int, black: bool = False) -> float:
        """押し始めてから鍵が鳴るまでの時間（表 PRESS を強さで引く）。"""
        vs, _, ls = PRESS[black]
        return float(np.interp(vel, vs, ls))

    def wrate(self, vel: int, black: bool = False) -> float:
        """その強さで鳴らす、押し下げの速さ（表 PRESS を強さで引く）。"""
        vs, ws, _ = PRESS[black]
        return float(np.interp(vel, vs, ws))

    def _L(self, k: int) -> float:
        return self.spec.finger_len * (0.8 if k == 0 else 0.9 if k == 4 else 1.0)

    def _phi_contact(self, hand: str, k: int, top: float, depth: float = 0.0) -> float:
        s = (self.spec.knuckle_z - (top - depth) - self.spec.tip_r) / self._L(k)
        return math.asin(max(-1.0, min(1.0, s)))

    def _slew(self, name: str, target: float, rate: float) -> None:
        i = self.ix.act[name]
        cur = self.ctrl[i]
        step = rate * CTRL_DT
        self.ctrl[i] = cur + max(-step, min(step, target - cur))

    def step(self, t: float, d=None) -> np.ndarray:
        sp = self.spec
        for h in sp.hands:
            chords = self.plan.chords.get(h, [])
            # 次の和音が動き始める時刻を過ぎたら、その和音の位置へ
            while self.cpos[h] + 1 < len(chords) and chords[self.cpos[h] + 1].move_start <= t:
                self.cpos[h] += 1
            if chords and chords[0].move_start <= t:
                self.hx[h] = chords[self.cpos[h]].hx
            elif chords:
                self.hx[h] = chords[0].hx
            self._slew(f"{h}_x", self.hx[h], sp.v_hand)
            for k, n in enumerate(FINGERS):
                ns = self.fnotes.get((h, k), [])
                p = self.fpos.get((h, k), 0)
                while p < len(ns) and ns[p].t_off <= t:
                    p += 1
                if ns:
                    self.fpos[(h, k)] = p
                nxt = ns[p] if p < len(ns) else None
                self.cur[(h, k)] = nxt
                if nxt is None:
                    self._slew(f"{h}_{n}_flex", self._phi_contact(h, k, 0.0) - HOVER, sp.w_flex)
                    self._slew(f"{h}_{n}_abd", 0.0, sp.v_finger)
                    continue
                key = K.KEYS[nxt.pitch]
                # 届く位置：手の目標位置に対する指の開きと伸び
                hx_for = self.plan.chords[h][nxt.chord].hx
                abd = key.x - sp.finger_offset(h, k) - hx_for
                phi_c = self._phi_contact(h, k, key.top)
                lever = (K.WHITE_L + K.PIVOT_BEHIND - key.play_y) / (K.WHITE_L + K.PIVOT_BEHIND - key.y0)
                phi_p = self._phi_contact(h, k, key.top, K.TRAVEL * lever + 0.004)
                ext = key.play_y - sp.knuckle_y - self._L(k) * math.cos(phi_p)
                w = self.wrate(nxt.vel, key.black)
                lead = self.lead(nxt.vel, key.black)
                pressing = nxt.t_on - lead <= t < nxt.t_off
                if pressing and self.go.get((h, k)) is not nxt:
                    # 指先が鍵の上に着くまでは押し下げない（着く前に下ろすと隣や別の鍵に当たる）。
                    # 着くのが遅れたら、間に合う速さで押す（少し強くなる）。最速でも LATE を越えて遅れるなら押さない
                    tip_x = d.site_xpos[self.ix.tip[(h, k)]][0] if d is not None else key.x
                    vs, ws, ls = PRESS[key.black]
                    if abs(tip_x - key.x) > ARRIVE * key.width or nxt.t_on - t < ls[-1] - LATE:
                        pressing = False
                    else:
                        self.go[(h, k)] = nxt
                        left = nxt.t_on - t
                        self.gow[(h, k)] = w if left >= lead else float(np.interp(left, ls[::-1], ws[::-1]))
                if pressing:
                    w = self.gow.get((h, k), w)
                self._slew(f"{h}_{n}_abd", abd, sp.v_finger)
                self._slew(f"{h}_{n}_ext", ext, sp.v_finger)
                if pressing:
                    self._slew(f"{h}_{n}_flex", phi_p, w)
                else:
                    self._slew(f"{h}_{n}_flex", phi_c - HOVER, sp.w_flex)
        return self.ctrl


class Recorder:
    """鍵の角度から打鍵を記録する（MIDI と同じ形）。"""

    def __init__(self, ix: Index):
        self.ix = ix
        self.down = np.zeros(len(ix.key_q), bool)
        self.t_on = np.zeros(len(ix.key_q))
        self.vel = np.zeros(len(ix.key_q), int)
        self.vmax = np.zeros(len(ix.key_q))
        self.events: list[KeyEvent] = []
        lf = np.array([K.WHITE_L + K.PIVOT_BEHIND - K.KEYS[p].y0 for p in range(K.LOW, K.HIGH + 1)])
        self.lf = lf

    def update(self, d: mujoco.MjData, t: float) -> None:
        frac = d.qpos[self.ix.key_q] / self.ix.key_travel
        qv = d.qvel[self.ix.key_v]
        going = (~self.down) & (frac > 0.05)
        self.vmax = np.where(going, np.maximum(self.vmax, qv), 0.0)
        on = (~self.down) & (frac > K.ON_FRAC)
        off = self.down & (frac < K.OFF_FRAC)
        for i in np.flatnonzero(on):
            self.down[i] = True
            self.t_on[i] = t
            v = self.vmax[i] * self.lf[i]
            self.vel[i] = int(max(1, min(127, round(127 * v / V_FRONT_REF))))
        for i in np.flatnonzero(off):
            self.down[i] = False
            self.events.append(KeyEvent(K.LOW + i, self.t_on[i], t, int(self.vel[i])))

    def finish(self, t: float) -> list[KeyEvent]:
        for i in np.flatnonzero(self.down):
            self.events.append(KeyEvent(K.LOW + i, self.t_on[i], t, int(self.vel[i])))
            self.down[i] = False
        self.events.sort(key=lambda e: e.t_on)
        return self.events


def run(model, info, ix: Index, controller, t_end: float, frames=None, cam="front", fps=30):
    """シミュで t_end 秒弾く。controller.step(t, d) が ctrl を返す。frames に list を渡すと映像も撮る。"""
    d = mujoco.MjData(model)
    for h, x in info["home"].items():
        d.qpos[ix.qadr[f"{h}_x"]] = x
    rec = Recorder(ix)
    n_sub = round(CTRL_DT / model.opt.timestep)
    renderer = mujoco.Renderer(model, 720, 1280) if frames is not None else None
    next_frame = 0.0
    t = 0.0
    while t < t_end:
        d.ctrl[:] = controller.step(t, d)
        for _ in range(n_sub):
            mujoco.mj_step(model, d)
        t = d.time
        rec.update(d, t)
        if renderer is not None and t >= next_frame:
            renderer.update_scene(d, camera=cam)
            frames.append(renderer.render())
            next_frame += 1.0 / fps
    return rec.finish(t), d


def score(plan_notes: list, events: list[KeyEvent], tol: float = 0.05, detail: bool = False) -> dict:
    """弾くべき音（plan_notes：(t, dur, pitch, vel, part)）と打鍵の記録の一致。F1 は押し始めの時刻で ±tol。"""
    want = sorted((n[0], n[2], n[3]) for n in plan_notes if K.LOW <= n[2] <= K.HIGH)
    got = sorted((e.t_on, e.pitch, e.vel, i) for i, e in enumerate(events))
    used = set()
    hits, errs, verr, missed = 0, [], [], []
    by_pitch: dict[int, list] = {}
    for g in got:
        by_pitch.setdefault(g[1], []).append(g)
    for t, p, v in want:
        best = None
        for g in by_pitch.get(p, []):
            if g[3] in used:
                continue
            dt = g[0] - t
            if abs(dt) <= tol and (best is None or abs(dt) < abs(best[0] - t)):
                best = g
        if best is not None:
            used.add(best[3])
            hits += 1
            errs.append(best[0] - t)
            verr.append(best[2] - v)
        else:
            missed.append((t, p))
    prec = hits / max(1, len(got))
    rec = hits / max(1, len(want))
    f1 = 2 * prec * rec / max(1e-9, prec + rec)
    out = {"f1": f1, "precision": prec, "recall": rec, "n_want": len(want), "n_got": len(got),
            "timing_ms": 1000 * float(np.mean(errs)) if errs else None,
            "timing_abs_ms": 1000 * float(np.mean(np.abs(errs))) if errs else None,
            "vel_err": float(np.mean(np.abs(verr))) if verr else None}
    if detail:
        out["missed"] = missed
        out["extra"] = [(e.t_on, e.pitch) for i, e in enumerate(events) if i not in used]
    return out
