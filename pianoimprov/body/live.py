"""演奏中の体：engine が先読みで作った音符を、シミュの体（いま採用の版）で弾き続け、キャラの画面に動きを渡す
（docs/design/body.md 2.1「舞台」）。

- engine の秒（/api/notes と同じ時計）でシミュを進める。音符は先読みの分（約 6 秒）しか分からないので、
  分かっている所の 1 秒手前までを弾く（次のセクションの頭に手が間に合うように）
- セクションが足されるたびと、計画した先が 5 秒を切ったときに、その少し前から計画を立て直し、台本の弾き手を作り直す（関節の目標・押し下げ中の音は引き継ぐ）
- スキップや一時停止でまだ先の音符が消えたら、その前の控え（0.5 秒ごと）まで巻き戻して弾き直す
- 画面に渡すのは 30 コマ/秒の「手の位置・指ごとの押し込み・沈んでいる鍵」。誰も見ていない（30 秒取りに来ない）間は止まる
- 耳コピの曲（part "cover"）は左右を plan.split_hands で分ける

音は今までどおり engine が鳴らす（外した音も鳴る。体の音に替えるかは B-08）。
"""
from __future__ import annotations

import threading
import time
from collections import deque

import mujoco
import numpy as np

from . import keyboard as K
from . import plan as P
from . import play, scene

FPS = 30
AHEAD = 1.0          # 分かっている音符の終わりより、これだけ手前まで弾く
LEAD = 8.0           # いま（聞こえている所）より先は、これだけしか弾かない（耳コピの曲は 1 つのセクションが長い）
BACK = 3.0           # 計画を立て直すとき、いまよりこれだけ前の音符から入れる（押さえている音のため）
PLAN_AHEAD = 15.0    # 計画に入れる先の秒数。残りが 5 秒を切ったら立て直す（長いセクションのため）
KEEP = 20.0          # コマを残す秒数
SNAP = 0.5           # 巻き戻し用の控えの間隔
IDLE = 30.0          # 取りに来なくなってから止まるまで


class LiveBody:
    def __init__(self, eng, data, on_key=None):
        from .store import Store
        self.eng = eng
        self.spec = scene.SIMPLE_HANDS
        self.m, self.info = scene.build(self.spec)
        self.ix = scene.Index(self.m, self.spec)
        self.n_sub = round(play.CTRL_DT / self.m.opt.timestep)
        from .policy import Features
        self.feat = Features(self.m, self.ix, self.spec)     # 指先が触れている鍵を調べるため
        self.body = f"{self.spec.name}+{play.SCRIPT}"
        cur = Store(data).current(self.body)
        self.version = cur["version"] if cur else "v0"
        self.w = None
        if cur and cur["version"] != "v0":
            try:
                from .policy import load
                self.w = load(cur["path"])
            except Exception:            # 方策が読めなければ台本どおりに
                self.version = "v0"
        self.lock = threading.Lock()
        self.frames: deque = deque()
        self.snaps: deque = deque()
        self.d = None
        self.ctl = None
        self.planned_to = 0.0
        # 鍵が沈んだ・戻ったときに呼ぶ（pitch, エンジンの秒, 強さ / 戻ったら None）。あるときは、誰も見ていなくても止まらない
        self.on_key = on_key
        self.rec = None
        self.sig: tuple = ()
        self.last_req = time.time()
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    # ---------------------------------------------------------------- 外から
    def frames_between(self, a: float, b: float) -> dict:
        self.last_req = time.time()
        with self.lock:
            fr = [f for f in self.frames if a <= f[0] < b]
        return {"fps": FPS, "body": self.body, "version": self.version, "frames": fr}

    # ---------------------------------------------------------------- 中
    def _entries(self) -> list:
        with self.eng.lock:
            return list(self.eng.timeline)

    def _notes(self, entries, a: float, b: float) -> list:
        from ..audio import SR
        out = []
        for s, e, sec in entries:
            base, end = s / SR, e / SR
            if end <= a or base >= b:
                continue
            for n in sec.notes:
                t0 = base + n.t
                if t0 >= end or t0 + n.dur < a or t0 >= b:
                    continue
                out.append((t0, n.dur, n.pitch, n.vel, "auto" if sec.part == "cover" else n.part))
        return out

    def _reset(self, t: float) -> None:
        d = mujoco.MjData(self.m)
        for h, x in self.info["home"].items():
            d.qpos[self.ix.qadr[f"{h}_x"]] = x
        mujoco.mj_forward(self.m, d)
        d.time = t
        self.d, self.ctl, self.sig = d, None, ()
        self.rec = self._recorder()
        self.frames.clear(); self.snaps.clear()

    def _replan(self, entries, upto: float) -> None:
        t = self.d.time
        ns = self._notes(entries, t - BACK, t + PLAN_AHEAD)
        self.planned_to = t + PLAN_AHEAD
        ctl = play.Scripted(self.m, self.ix, self.spec, P.plan(ns, self.spec), self.info["home"])
        old = self.ctl.ctl if self.ctl is not None and hasattr(self.ctl, "ctl") else self.ctl
        if old is not None:
            ctl.ctrl[:] = old.ctrl
            ctl.hx = dict(old.hx)
            # 押し下げを始めていた音は、新しい計画でも同じ音を続けて押す
            by = {(tg.hand, tg.pitch, round(tg.t_on, 3)): tg for tg in ctl.plan.targets}
            for key, tg in old.go.items():
                nt = by.get((tg.hand, tg.pitch, round(tg.t_on, 3)))
                if nt is not None:
                    ctl.go[(nt.hand, nt.finger)] = nt
                    ctl.gow[(nt.hand, nt.finger)] = old.gow.get(key, ctl.wrate(nt.vel, K.is_black(nt.pitch)))
        if self.w is not None:
            from .policy import Residual
            ctl = Residual(ctl, self.w, self.m, self.ix)
        self.ctl = ctl

    def _rewind(self, x: float) -> None:
        """x より前の控えまで戻す。控えが無ければ x から新しく始める。"""
        while self.snaps and self.snaps[-1][0] > x:
            self.snaps.pop()
        if self.snaps:
            t, dd, ctrl = self.snaps[-1]
            mujoco.mj_copyData(self.d, self.m, dd)
            base = self.ctl.ctl if hasattr(self.ctl, "ctl") else self.ctl
            if base is not None:
                base.ctrl[:] = ctrl
                base.go.clear(); base.gow.clear()
        else:
            self._reset(x)
            return
        self.rec = self._recorder()
        with self.lock:
            while self.frames and self.frames[-1][0] >= self.d.time:
                self.frames.pop()

    def _recorder(self):
        """いま沈んでいる鍵は、沈んだものとして始める（巻き戻しのあとに、同じ打鍵をもう一度鳴らさないため）。"""
        rec = play.Recorder(self.ix)
        if self.d is not None:
            rec.down[:] = self.d.qpos[self.ix.key_q] / self.ix.key_travel > K.ON_FRAC
        return rec

    def _keys(self) -> None:
        """この刻みで沈んだ・戻った鍵を on_key に渡す。"""
        rec, t = self.rec, self.d.time
        was = rec.down.copy()
        n_ev = len(rec.events)
        rec.update(self.d, t)
        for i in np.flatnonzero(rec.down & ~was):
            self.on_key(K.LOW + int(i), t, int(rec.vel[i]))
        for e in rec.events[n_ev:]:
            self.on_key(e.pitch, t, None)
        rec.events.clear()

    def _frame(self) -> list:
        d, ix, sp = self.d, self.ix, self.spec
        frac = d.qpos[ix.key_q] / ix.key_travel
        x60 = K.KEYS[60].x
        hands = [round((d.qpos[ix.qadr[f"{h}_x"]] - x60) / K.WHITE_W, 3) for h in ("lh", "rh")]
        press = []
        touch = self.feat.touching(d)
        for i, (h, k) in enumerate(self.feat.fingers):
            ss = [p for p in touch[i] if frac[p - K.LOW] > 0.05]
            if ss:                                   # 鍵を押し下げている：深さで 0.3〜1
                e = 0.3 + 0.7 * min(1.0, max(frac[p - K.LOW] for p in ss))
            elif touch[i]:                           # 鍵に触れているだけ
                e = 0.15
            else:                                    # 浮いている：白鍵の上面からの高さで 0〜-0.7
                z = d.site_xpos[ix.tip[(h, k)]][2] - sp.tip_r
                e = -0.7 * min(1.0, max(0.0, z) / 0.02)
            press.append(round(float(e), 2))
        keys = [[K.LOW + int(i), round(float(frac[i]), 2)] for i in np.flatnonzero(frac > 0.05)]
        return [round(d.time, 3), hands, press, keys]

    def _loop(self) -> None:
        import traceback
        while self.eng.running:
            time.sleep(0.05)
            try:
                self._tick()
            except Exception:                    # 1 回の失敗で体を止めない（耳コピの音が鳴らなくなるので）。最初からやり直す
                traceback.print_exc()
                self.d = None
                time.sleep(1.0)

    def _tick(self) -> None:
        from ..audio import SR
        if self.on_key is None and time.time() - self.last_req > IDLE:
            self.d = None
            return
        entries = self._entries()
        now = self.eng.out.now / SR
        upto = min(self.eng.until / SR - AHEAD, now + LEAD)
        if self.d is None:
            # 音を出すときは、もう作った音の少し先から（過去の打鍵は鳴らせない）。見せるだけなら少し前から
            self._reset(self.eng.piano.sample / SR + 0.2 if self.on_key else max(0.0, now - 1.0))
        t = self.d.time
        sig = tuple((s, e, id(sec)) for s, e, sec in entries)
        if sig != self.sig:
            # 足された・消えた・短くなったセクションの、いちばん早い時刻から弾き直す
            # （残しているコマより前に終わっているセクションの変化は、弾き直す意味が無いので見ない）
            old = {(s, i): e for s, e, i in self.sig}
            new = {(s, i): e for s, e, i in sig}
            lo = (t - KEEP) * SR
            xs = [k[0] / SR for k, e in new.items() if k not in old and e > lo]
            xs += [k[0] / SR for k, e in old.items() if k not in new and e > lo]
            xs += [min(old[k], new[k]) / SR for k in new if k in old and old[k] != new[k] and old[k] > lo]
            x = min(xs) if xs and self.ctl is not None else t
            if x < t:
                self._rewind(x)
            self.sig = sig
            self._replan(entries, upto)
        if self.ctl is None or self.d.time > self.planned_to - 5.0:
            self._replan(entries, upto)
        # 弾く
        next_frame = (np.floor(self.d.time * FPS) + 1) / FPS
        next_snap = (self.snaps[-1][0] + SNAP) if self.snaps else self.d.time
        n = 0
        while self.d.time < upto and n < 300:          # 1 回にシミュの 3 秒まで（ほかのスレッドを待たせない）
            self.d.ctrl[:] = self.ctl.step(self.d.time, self.d)
            for _ in range(self.n_sub):
                mujoco.mj_step(self.m, self.d)
            n += 1
            if self.on_key is not None:
                self._keys()
            if self.d.time >= next_frame:
                f = self._frame()
                with self.lock:
                    self.frames.append(f)
                next_frame += 1 / FPS
            if self.d.time >= next_snap:
                dd = mujoco.MjData(self.m)
                mujoco.mj_copyData(dd, self.m, self.d)
                base = self.ctl.ctl if hasattr(self.ctl, "ctl") else self.ctl
                self.snaps.append((self.d.time, dd, base.ctrl.copy()))
                next_snap = self.d.time + SNAP
        with self.lock:
            while self.frames and self.frames[0][0] < self.d.time - KEEP:
                self.frames.popleft()
        while self.snaps and self.snaps[0][0] < self.d.time - KEEP:
            self.snaps.popleft()
