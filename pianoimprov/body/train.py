"""シミュでの練習（PPO）：台本の弾き手の上の補正を、Amane の曲の断片で学ぶ。

  .venv/bin/python -m pianoimprov.body.train --iters 200 --out data/body/policies/v0.pt

- ここから直接動かすときの練習の曲は seed 100 以上（検査の 8 曲 seed 1..8 は使わない）。毎回、曲のどこか 8 秒を切り出す
- 10 本の指を、ネットワークを共有する別々の担い手として扱う（指ごとの報酬・指ごとの軌跡で利得を計算）
- 学び続ける夜の練習（practice.py）は `Trainer` に、その日の曲・外した部分・古い曲を混ぜた断片を渡す
"""
from __future__ import annotations

import argparse
import json
import math
import multiprocessing as mp
import os
import random
import time
from pathlib import Path

import numpy as np

SEG = 8.0
PREP = 1.0              # 断片の頭に空ける準備の時間
TEST_SEEDS = tuple(range(1, 9))
_W = {}


def _env():
    if "m" not in _W:
        from . import scene
        spec = scene.SIMPLE_HANDS
        m, info = scene.build(spec)
        _W.update(m=m, info=info, ix=scene.Index(m, spec), spec=spec)
    return _W


def window(ns: list, a0: float, seg: float = SEG) -> list:
    """音符列の [a0, a0+seg) を、頭に準備の時間を空けて切り出す。"""
    out = [(n[0] - a0 + PREP,) + tuple(n[1:]) for n in ns if a0 <= n[0] < a0 + seg]
    return out or [(PREP, 0.5, 60, 64, "mel")]


def random_window(ns: list, rng, seg: float = SEG) -> list:
    end = ns[-1][0] if ns else 0.0
    return window(ns, float(rng.uniform(0, max(0.0, end - seg))), seg)


def rollout(args):
    """1 つの断片を弾いて、指ごとの (観測, 行動, logp, 価値, 報酬) を返す。"""
    w, seg, seed, log_std = args
    import mujoco

    from . import plan, play
    from .policy import Features, mlp_forward
    env = _env()
    m, info, ix, spec = env["m"], env["info"], env["ix"], env["spec"]
    rng = np.random.default_rng(seed)
    if isinstance(seg, int):                 # seed だけ渡されたら、ここで作曲して切り出す
        from . import pieces
        seg = random_window(pieces.piece(seg), rng)
    p = plan.plan(seg, spec)
    ctl = play.Scripted(m, ix, spec, p, info["home"])
    f = Features(m, ix, spec)
    d = mujoco.MjData(m)
    for h, x in info["home"].items():
        d.qpos[ix.qadr[f"{h}_x"]] = x
    rec = play.Recorder(ix)
    n_sub = round(play.CTRL_DT / m.opt.timestep)
    std = np.exp(log_std)
    O, A, LP, V, R = [], [], [], [], []
    t = 0.0
    T_end = max(n[0] + n[1] for n in seg) + 0.5
    while t < T_end:
        base = ctl.step(t, d)
        o = f.obs(ctl, d, t)
        x = (o - w["_norm_mean"]) / w["_norm_std"]
        mu = np.tanh(mlp_forward(w, x, "pi"))
        v = mlp_forward(w, x, "v")[:, 0]
        a = mu + std * rng.standard_normal(mu.shape)
        lp = -0.5 * (((a - mu) / std) ** 2).sum(1) - np.log(std).sum() - 0.5 * a.shape[1] * math.log(2 * math.pi)
        d.ctrl[:] = f.apply(base, a)
        for _ in range(n_sub):
            mujoco.mj_step(m, d)
        t = d.time
        rec.update(d, t)
        r = f.reward(ctl, d, t, f.touching(d), rec)
        r -= 0.01 * (a ** 2).sum(1)
        O.append(o); A.append(a.astype(np.float32)); LP.append(lp.astype(np.float32)); V.append(v.astype(np.float32)); R.append(r)
    ev = rec.finish(t)
    score = play.score(seg, ev)
    return np.array(O), np.array(A), np.array(LP), np.array(V), np.array(R), score["f1"]


def perform(args):
    """1 曲を決定的に弾く（w が None なら台本どおり）。(score（外した音つき）, 打鍵, 弾かないと決めた音の数) を返す。"""
    w, ns = args
    from . import plan, play
    from .policy import Residual
    env = _env()
    m, info, ix, spec = env["m"], env["info"], env["ix"], env["spec"]
    p = plan.plan(ns, spec)
    ctl = play.Scripted(m, ix, spec, p, info["home"])
    if w is not None:
        ctl = Residual(ctl, w, m, ix)
    ev, _ = play.run(m, info, ix, ctl, max(n[0] + n[1] for n in ns) + 1.0)
    sc = play.score(ns, ev, detail=True)
    return sc, [(e.pitch, e.t_on, e.t_off, e.vel) for e in ev], len(p.dropped)


def test_piece(seed: int) -> list:
    from . import pieces
    return [(n[0] + PREP,) + tuple(n[1:]) for n in pieces.piece(seed)]


class Trainer:
    """PPO の本体。夜の練習からも、ここの main からも使う。"""

    def __init__(self, resume: str | None = None, workers: int | None = None, seed: int = 0):
        import torch
        import torch.nn as nn

        from .policy import ACT, OBS
        self.torch, self.nn = torch, nn
        torch.set_num_threads(4)

        def mlp(o):
            return nn.Sequential(nn.Linear(OBS, 64), nn.Tanh(), nn.Linear(64, 64), nn.Tanh(), nn.Linear(64, o))

        class Net(nn.Module):
            def __init__(self):
                super().__init__()
                self.pi, self.v = mlp(ACT), mlp(1)
                self.log_std = nn.Parameter(torch.full((ACT,), -1.2))

        self.net = Net()
        with torch.no_grad():                # 最初は補正ゼロ（台本どおり）から
            self.net.pi[4].weight.mul_(0.01); self.net.pi[4].bias.zero_()
        self.norm_mean, self.norm_std, self.norm_n = np.zeros(OBS, np.float32), np.ones(OBS, np.float32), 0
        self.it = 0
        if resume:
            sd = torch.load(resume, map_location="cpu", weights_only=False)
            self.net.load_state_dict(sd["model"] | {"log_std": sd["log_std"]})
            self.norm_mean, self.norm_std = sd["norm_mean"], sd["norm_std"]
            self.norm_n, self.it = sd.get("norm_n", 10 ** 6), sd.get("iter", 0)
        self.opt = torch.optim.Adam(self.net.parameters(), lr=3e-4)
        self.rng = random.Random(seed)
        self.pool = mp.get_context("fork").Pool(workers or max(1, (os.cpu_count() or 4) - 2))

    def weights(self) -> dict:
        w = {k: v.detach().numpy().copy() for k, v in self.net.state_dict().items() if k != "log_std"}
        return w | {"_norm_mean": self.norm_mean, "_norm_std": self.norm_std}

    def iterate(self, segs: list) -> dict:
        """断片（音符列、または作曲の seed）の並びを 1 回ずつ弾いて、1 回分更新する。"""
        torch, nn = self.torch, self.nn
        net, opt = self.net, self.opt
        t0 = time.time()
        w = self.weights()
        ls = net.log_std.detach().numpy()
        res = self.pool.map(rollout, [(w, s, self.rng.randrange(10 ** 9), ls) for s in segs])
        gamma, lam, clip = 0.98, 0.95, 0.2
        obs, act, lp, adv, ret = [], [], [], [], []
        f1s, rsum = [], []
        for O, A, LP, V, R, f1 in res:
            T, F = R.shape
            ad = np.zeros_like(R)
            last = np.zeros(F, np.float32)
            for t in range(T - 1, -1, -1):
                nv = V[t + 1] if t + 1 < T else np.zeros(F, np.float32)
                delta = R[t] + gamma * nv - V[t]
                last = delta + gamma * lam * last
                ad[t] = last
            obs.append(O.reshape(T * F, -1)); act.append(A.reshape(T * F, -1)); lp.append(LP.reshape(-1))
            adv.append(ad.reshape(-1)); ret.append((ad + V).reshape(-1))
            f1s.append(f1); rsum.append(R.sum(0).mean())
        obs = np.concatenate(obs); act = np.concatenate(act); lp = np.concatenate(lp)
        adv = np.concatenate(adv); ret = np.concatenate(ret)
        # 学習はロールアウト時の正規化で（行動はその観測で選ばれた）
        X = torch.tensor((obs - w["_norm_mean"]) / w["_norm_std"])
        Aa, LPo = torch.tensor(act), torch.tensor(lp)
        ADV = torch.tensor((adv - adv.mean()) / (adv.std() + 1e-8))
        RET = torch.tensor(ret)
        n = len(X)
        for _ in range(4):
            perm = torch.randperm(n)
            for s in range(0, n, 16384):
                idx = perm[s:s + 16384]
                mu = torch.tanh(net.pi(X[idx]))
                std = net.log_std.exp()
                lpn = (-0.5 * ((Aa[idx] - mu) / std) ** 2 - net.log_std - 0.5 * math.log(2 * math.pi)).sum(1)
                ratio = (lpn - LPo[idx]).exp()
                l1 = -torch.min(ratio * ADV[idx], ratio.clamp(1 - clip, 1 + clip) * ADV[idx]).mean()
                lv = ((net.v(X[idx])[:, 0] - RET[idx]) ** 2).mean()
                loss = l1 + 0.5 * lv - 0.001 * net.log_std.sum()
                opt.zero_grad(); loss.backward()
                nn.utils.clip_grad_norm_(net.parameters(), 0.5)
                opt.step()
        # 観測の正規化（今回の分を足す。次の回から効く）
        bm, bs, bn = obs.mean(0), obs.std(0) + 1e-3, len(obs)
        tot = self.norm_n + bn
        if self.norm_n:
            self.norm_mean = ((self.norm_mean * self.norm_n + bm * bn) / tot).astype(np.float32)
            self.norm_std = np.sqrt((self.norm_std ** 2 * self.norm_n + bs ** 2 * bn) / tot).astype(np.float32)
        else:
            self.norm_mean, self.norm_std = bm.astype(np.float32), bs.astype(np.float32)
        self.norm_n = min(tot, 10 ** 7)
        self.it += 1
        return {"iter": self.it, "f1": round(float(np.mean(f1s)), 4), "ret": round(float(np.mean(rsum)), 2),
                "std": [round(float(x), 3) for x in net.log_std.exp().detach()], "sec": round(time.time() - t0, 1), "n": n}

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        sd = {k: v for k, v in self.net.state_dict().items() if k != "log_std"}
        self.torch.save({"model": sd, "log_std": self.net.log_std.detach(), "norm_mean": self.norm_mean,
                         "norm_std": self.norm_std, "norm_n": self.norm_n, "iter": self.it}, path)

    def perform(self, w, pieces: list[list]) -> list:
        return self.pool.map(perform, [(w, ns) for ns in pieces])

    def close(self) -> None:
        self.pool.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--iters", type=int, default=200)
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 4) - 2))
    ap.add_argument("--eps-per-iter", type=int, default=28)
    ap.add_argument("--out", default="data/body/policies/v0.pt")
    ap.add_argument("--resume")
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    out = Path(a.out)
    tr = Trainer(a.resume, a.workers, a.seed)
    out.parent.mkdir(parents=True, exist_ok=True)
    log = out.with_suffix(".jsonl").open("a")
    rng = np.random.default_rng(a.seed)
    for _ in range(a.iters):
        segs = [int(rng.integers(100, 10 ** 6)) for _ in range(a.eps_per_iter)]
        row = tr.iterate(segs)
        tr.save(out)
        log.write(json.dumps(row) + "\n"); log.flush()
        print(json.dumps(row), flush=True)
    tr.close()


if __name__ == "__main__":
    main()
