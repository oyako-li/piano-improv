"""台本の弾き手の「押し下げの速さ → 出る強さ・押し始めから鳴るまでの時間」を、白鍵と黒鍵で測る（体の版を変えたら測り直す）。

  .venv/bin/python tools/body_calib.py

押し下げの速さ（指の目標角の変化の速さ rad/s）を細かく振って、出た強さが上がっていく範囲だけを残し、
play.PRESS に貼る表（強さ → 速さ・遅れ）を出す。速すぎると、指が鍵の底で跳ねて強さが下がるので、その手前まで。
"""
import numpy as np

from pianoimprov.body import plan, play, scene

spec = scene.SIMPLE_HANDS
m, info = scene.build(spec)
ix = scene.Index(m, spec)
WS = [1.2, 1.5, 2, 2.5, 3, 3.5, 4, 5, 6, 7, 8, 10, 12]
table = {}
for black, pitches in ((False, ((60, "mel"), (48, "lh"), (72, "mel"))), (True, ((61, "mel"), (49, "lh"), (70, "mel")))):
    rows = []
    for w in WS:
        play.PRESS = {black: ([1, 127], [w, w], [0.0, 0.0])} | {not black: ([1, 127], [w, w], [0.0, 0.0])}
        vs, ls = [], []
        for pitch, part in pitches:
            ns = [(0.5 + i * 0.7, 0.3, pitch, 64, part) for i in range(4)]
            p = plan.plan(ns, spec)
            ev, _ = play.run(m, info, ix, play.Scripted(m, ix, spec, p, info["home"]), 3.6)
            on = [e for e in ev if e.pitch == pitch]
            if len(on) == 4:
                vs += [e.vel for e in on]
                ls += [e.t_on - n[0] for e, n in zip(on, ns)]
        if vs:
            rows.append((w, float(np.mean(vs)), float(np.mean(ls))))
            print("black" if black else "white", w, round(rows[-1][1]), round(rows[-1][2], 4))
    # 強さが上がっていく所まで
    keep = [rows[0]]
    for r in rows[1:]:
        if r[1] > keep[-1][1] + 1:
            keep.append(r)
        else:
            break
    table[black] = ([round(r[1]) for r in keep], [r[0] for r in keep], [round(r[2], 4) for r in keep])
print("PRESS = {")
for b in (False, True):
    print(f"    {b}: {table[b]},")
print("}")
