"""体の方策：台本の弾き手の上に、指ごとの補正（開き・伸び・押し下げ）を足す。

10 本の指が 1 つの小さなネットワークを共有する（指ごとの観測 → 指ごとの補正）。曲に依らない形にしてあるので、
Amane が新しく作った曲にもそのまま使える。重さは numpy で計算する（学習の側だけ torch）。
"""
from __future__ import annotations

import math

import mujoco
import numpy as np

from . import keyboard as K
from .scene import FINGERS

OBS = 21
ACT = 3
SCALE = np.array([0.010, 0.020, 0.30])     # 補正の大きさ（開き m・伸び m・押し下げ rad）
# 報酬の重み。打鍵 1 回の採点（時刻と強さ）が、押さえ続ける間の毎刻の分より重くなるように（B-11）
ONSET = 10.0                               # 狙った鍵を鳴らした 1 回：ONSET × (1 − |時刻のずれ|/TOL − 2|強さのずれ|/127)
TOL = 0.05                                 # 時刻のずれの許し（これより外れたら当たりにしない。採点の ±50ms と同じ）
WRONG = 5.0                                # 余計な打鍵 1 つの罰
HOLD = 0.1                                 # 音の間、狙った鍵を押さえている 1 刻み（100Hz）
LATE_STEP = 0.3                            # 音の頭から 30ms たっても押せていない 1 刻み


class Features:
    """指ごとの観測と報酬を、シミュの状態から作る。"""

    def __init__(self, model: mujoco.MjModel, ix, spec):
        self.m, self.ix, self.spec = model, ix, spec
        self.fingers = [(h, k) for h in spec.hands for k in range(5)]
        self.tip_geom = {model.geom(f"{h}_{FINGERS[k]}_tip").id: i for i, (h, k) in enumerate(self.fingers)}
        self.key_of_body = {model.body(f"key{p}").id: p for p in range(K.LOW, K.HIGH + 1)}
        self.flex_q = [ix.qadr[f"{h}_{FINGERS[k]}_flex"] for h, k in self.fingers]
        self.flex_v = [model.joint(f"{h}_{FINGERS[k]}_flex").dofadr[0] for h, k in self.fingers]
        self.acts = np.array([[ix.act[f"{h}_{FINGERS[k]}_{j}"] for j in ("abd", "ext", "flex")] for h, k in self.fingers])
        self.last_touch = [dict() for _ in self.fingers]     # 指ごとの、鍵 → 最後に触れた時刻
        self.lo = model.actuator_ctrlrange[:, 0].copy()
        self.hi = model.actuator_ctrlrange[:, 1].copy()

    def touching(self, d: mujoco.MjData) -> list[set]:
        out = [set() for _ in self.fingers]
        for i in range(d.ncon):
            c = d.contact[i]
            for g, o in ((c.geom1, c.geom2), (c.geom2, c.geom1)):
                f = self.tip_geom.get(g)
                if f is not None:
                    p = self.key_of_body.get(self.m.geom_bodyid[o])
                    if p is not None:
                        out[f].add(p)
        return out

    def obs(self, ctl, d: mujoco.MjData, t: float) -> np.ndarray:
        o = np.zeros((len(self.fingers), OBS), np.float32)
        frac = d.qpos[self.ix.key_q] / self.ix.key_travel
        for i, (h, k) in enumerate(self.fingers):
            sid = self.ix.tip[(h, k)]
            tip = d.site_xpos[sid]
            nxt = ctl.cur.get((h, k))
            row = o[i]
            row[11 + k] = 1.0
            row[16] = 1.0 if h == "rh" else -1.0
            row[9] = d.qpos[self.flex_q[i]]
            row[10] = d.qvel[self.flex_v[i]] / 20.0
            if nxt is None:
                continue
            key = K.KEYS[nxt.pitch]
            row[0:3] = (np.array([key.x, key.play_y, key.top]) - tip) * 50.0
            # 指先の速さは数値微分の代わりに関節の速さで足りるので、ここは手の横の速さ
            row[3] = d.qvel[self.m.joint(f"{h}_x").dofadr[0]]
            row[4] = max(-1.0, min(1.0, nxt.t_on - t))
            row[5] = max(-1.0, min(1.0, nxt.t_off - t))
            row[6] = 1.0 if nxt.t_on <= t < nxt.t_off else 0.0
            row[7] = 1.0 if key.black else 0.0
            row[8] = nxt.vel / 127.0
            row[17] = frac[nxt.pitch - K.LOW]
            row[18] = 1.0
            row[19] = frac[max(0, nxt.pitch - K.LOW - 1)]
            row[20] = frac[min(len(frac) - 1, nxt.pitch - K.LOW + 1)]
        return o

    def reward(self, ctl, d: mujoco.MjData, t: float, touch: list[set], rec) -> np.ndarray:
        r = np.zeros(len(self.fingers), np.float32)
        frac = d.qpos[self.ix.key_q] / self.ix.key_travel
        for i, ss in enumerate(touch):
            for p in ss:
                self.last_touch[i][p] = t
        # この刻みで鳴った鍵（打鍵）。狙いの音のちょうどの時刻でなければ、余計な音。触れていた指に罰
        for j in np.flatnonzero(rec.down & (rec.t_on == t)):
            p = K.LOW + j
            who = [i for i in range(len(self.fingers)) if t - self.last_touch[i].get(p, -9.0) <= 0.05]
            for i in who:
                nxt = ctl.cur.get(self.fingers[i])
                if nxt is not None and nxt.pitch == p and abs(t - nxt.t_on) <= TOL:
                    # 当たり。時刻と強さが合うほど良い（ずれが大きければ負にもなる）
                    r[i] += ONSET * (1.0 - abs(t - nxt.t_on) / TOL - 2.0 * abs(rec.vel[j] - nxt.vel) / 127.0)
                else:
                    r[i] -= WRONG / len(who)
        for i, (h, k) in enumerate(self.fingers):
            nxt = ctl.cur.get((h, k))
            target = nxt.pitch if nxt is not None else None
            for p in touch[i]:
                if p != target and frac[p - K.LOW] > 0.3:
                    r[i] -= 1.0                                  # 違う鍵を押している
            if nxt is None:
                continue
            down = frac[nxt.pitch - K.LOW] > K.ON_FRAC
            if nxt.t_on <= t < nxt.t_off:
                r[i] += HOLD if down else (-LATE_STEP if t > nxt.t_on + 0.03 else 0.0)
            elif t < nxt.t_on - 0.03 and down:
                r[i] -= 1.0                                      # 早すぎる
        return r

    def apply(self, ctrl: np.ndarray, a: np.ndarray) -> np.ndarray:
        out = ctrl.copy()
        a = np.clip(a, -1.0, 1.0) * SCALE
        idx = self.acts.reshape(-1)
        out[idx] = np.clip(out[idx] + a.reshape(-1), self.lo[idx], self.hi[idx])
        return out


def mlp_forward(w: dict, x: np.ndarray, prefix: str) -> np.ndarray:
    h = np.tanh(x @ w[f"{prefix}.0.weight"].T + w[f"{prefix}.0.bias"])
    h = np.tanh(h @ w[f"{prefix}.2.weight"].T + w[f"{prefix}.2.bias"])
    return h @ w[f"{prefix}.4.weight"].T + w[f"{prefix}.4.bias"]


def load(path: str) -> dict:
    import torch
    sd = torch.load(path, map_location="cpu", weights_only=False)
    return {k: v.numpy() for k, v in sd["model"].items()} | {"_norm_mean": sd["norm_mean"], "_norm_std": sd["norm_std"]}


class Residual:
    """台本の弾き手 + 方策の補正（決定的：平均の行動）。"""

    def __init__(self, ctl, w: dict, model, ix):
        self.ctl, self.w = ctl, w
        self.f = Features(model, ix, ctl.spec)

    def step(self, t: float, d=None) -> np.ndarray:
        base = self.ctl.step(t, d)
        o = self.f.obs(self.ctl, d, t)
        x = (o - self.w["_norm_mean"]) / self.w["_norm_std"]
        a = np.tanh(mlp_forward(self.w, x, "pi"))
        return self.f.apply(base, a)
