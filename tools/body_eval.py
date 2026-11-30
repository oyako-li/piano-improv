"""体で Amane の曲を弾いて、当たり（F1）・時刻のずれ・強さのずれを数える（docs/design/body.md）。

  .venv/bin/python tools/body_eval.py                 # 台本の弾き手、検査の 8 曲（seed 1..8）
  .venv/bin/python tools/body_eval.py --policy P.pt   # 学習した方策（補正）を足す
  .venv/bin/python tools/body_eval.py --video out.mp4 --seed 1 --sec 30
"""
import argparse
import json
import time

import numpy as np

from pianoimprov.body import pieces, plan, play, scene

ap = argparse.ArgumentParser()
ap.add_argument("--seeds", default="1-8")
ap.add_argument("--seed", type=int)
ap.add_argument("--sec", type=float, default=0)
ap.add_argument("--policy")
ap.add_argument("--video")
a = ap.parse_args()
lo, hi = map(int, a.seeds.split("-"))
seeds = [a.seed] if a.seed else list(range(lo, hi + 1))
spec = scene.SIMPLE_HANDS
m, info = scene.build(spec)
ix = scene.Index(m, spec)
rows = []
for s in seeds:
    ns = [(n[0] + 1.0,) + tuple(n[1:]) for n in pieces.piece(s)]      # 頭に 1 秒の準備
    if a.sec:
        ns = [n for n in ns if n[0] < a.sec + 1.0]
    p = plan.plan(ns, spec)
    ctl = play.Scripted(m, ix, spec, p, info["home"])
    if a.policy:
        from pianoimprov.body import policy as P
        ctl = P.Residual(ctl, P.load(a.policy), m, ix)
    frames = [] if a.video else None
    t0 = time.time()
    ev, _ = play.run(m, info, ix, ctl, ns[-1][0] + ns[-1][1] + 1.0, frames=frames, cam="close" if a.video else "front")
    r = play.score(ns, ev)
    r.update(seed=s, dropped=len(p.dropped), wall=round(time.time() - t0, 1), sec=round(ns[-1][0]))
    rows.append(r)
    print(json.dumps({k: (round(v, 3) if isinstance(v, float) else v) for k, v in r.items()}))
    if frames:
        import imageio.v2 as imageio
        silent = a.video + ".silent.mp4"
        imageio.mimsave(silent, frames, fps=30, macro_block_size=8)
        # 音は、体が実際に押した鍵の記録から鳴らす（押せなかった音は鳴らない）
        import subprocess
        from pathlib import Path

        from pianoimprov.audio import SR, Piano, write_wav
        from pianoimprov.engine import DEFAULT_SF2
        piano = Piano(DEFAULT_SF2)
        for e in ev:
            piano.schedule(int(e.t_on * SR), e.pitch, max(1, e.vel), int(max(0.05, e.t_off - e.t_on) * SR))
        total = int((len(frames) / 30 + 1.0) * SR)
        audio = np.concatenate([piano.render(min(SR, total - i)) for i in range(0, total, SR)])
        wav = a.video + ".wav"
        write_wav(Path(wav), audio)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", silent, "-i", wav, "-c:v", "copy", "-c:a", "aac",
                        "-shortest", a.video], check=True)
        Path(silent).unlink(); Path(wav).unlink()
print("mean f1", round(float(np.mean([r["f1"] for r in rows])), 3),
      "timing_abs_ms", round(float(np.mean([r["timing_abs_ms"] for r in rows])), 1),
      "vel_err", round(float(np.mean([r["vel_err"] for r in rows])), 1))
